"""Shared controls for one provider run. No prices or account limits are assumed."""

from __future__ import annotations

import asyncio
import math
import time
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from decimal import Decimal

from synthicu.runner.config import DEFAULT_URLS, SPEND_EXPECTED_RATIO
from synthicu.runner.bedrock import haiku_55

_UNDECLARED_WEIGHT = object()


class RunLimit(Exception):
    pass


# The shared stop for uncertain outcomes: the arm stops at 30 uncertain
# outcomes in a row, in any episodes, or, from 200 uncertain outcomes in one
# invocation, when they are more than 20% of that invocation's outcomes
# (replies plus uncertain outcomes). A reply resets the run in a row. Each
# sent attempt with an uncertain outcome counts once, also when a retry of it
# later gets a reply, and that reply counts as one more outcome.
# These thresholds stop repeated uncertain outcomes; reservations and budget
# controls govern spending.
# Every uncertain outcome keeps its full reservation.
# Change these shared thresholds here only.
UNCERTAIN_STOP = "uncertain_errors"
UNCERTAIN_IN_A_ROW = 30
UNCERTAIN_TOTAL = 200
UNCERTAIN_SHARE_PERCENT = 20
# A reply whose true cost passes its reservation
# breaks the premise of the hard bound. The arm stops at the first such reply.
RESERVATION_EXCEEDED = "reservation_exceeded"


def smoke_expected_ratio(highest_share, default=SPEND_EXPECTED_RATIO):
    """The expected-ledger ratio for a route with no probe data, after its smoke call.

    It stays at the default unless the smoke call's highest true-cost share of
    its reservation, times 1.25, is above it. It is never above 1.0.
    """
    if type(highest_share) not in (int, float) or not 0 <= highest_share <= 1:
        raise ValueError("a smoke call's highest share must be between 0 and 1")
    return min(1.0, max(default, 1.25 * highest_share))


class RunStopped(RunLimit):
    """The run stopped dispatching, for the reason in its text (spend_limit or service_tier_mismatch)."""


def _price_multiplier(config, incoming):
    """Haiku 5.5's whole-request tier, verified 21 October 2026 in docs/RUNNER.md.

    Incoming includes cache reads and writes. Supplied rates are the base tier;
    custom direct endpoints and other model IDs retain their supplied rates.
    """
    direct = (config.provider == "anthropic" and config.base_url == DEFAULT_URLS["anthropic"]
              and config.model == "claude-haiku-5-5")
    # Bedrock model and geographic/global profile names, including ARN resources.
    bedrock = config.provider == "anthropic-bedrock" and haiku_55(config.model)
    # Validated explicit long rates already contain their tier adjustment.
    if config.long_context_tokens is not None:
        return 1
    if (direct or bedrock) and incoming > 100_000:
        return 5
    return 1


def rates(config, incoming):
    """Input, cache read, cache write and output rates for a request with this much input.

    Above long_context_tokens, every token of the request has its long rate.
    """
    if config.long_context_tokens is not None and incoming > config.long_context_tokens:
        return (config.long_input_price, config.long_cache_read_price, config.long_cache_write_price,
                config.long_output_price)
    return config.input_price, config.cache_read_price, config.cache_write_price, config.output_price


def usage_cost(config, reply, incoming, outgoing):
    """Cache reads/writes are disjoint input counts; reasoning is part of output."""
    input_price, read_price, write_price, output_price = rates(config, incoming)
    reads, writes = reply.cache_read_tokens, reply.cache_write_tokens
    # A missing optional count is not evidence of no cache writes. Only equal
    # supplied rates make the split irrelevant to the resulting input cost.
    if writes is None and input_price is not None and write_price == input_price:
        writes = 0
    if reads is None or writes is None or reads + writes > incoming:
        return None
    parts = ((incoming - reads - writes, input_price), (reads, read_price), (writes, write_price),
             (outgoing, output_price))
    if input_price is None or any(count and rate is None for count, rate in parts):
        return None
    return sum(count * (rate or 0) for count, rate in parts) * _price_multiplier(config, incoming) / 1_000_000


class RateLimiter:
    """Shared rolling window with independent input, output and combined budgets."""

    def __init__(self, requests=None, tokens=None, *, inputs=None, outputs=None,
                 provider="mock", exclude_cache_reads=None, output_burndown=_UNDECLARED_WEIGHT, clock=None, sleep=None):
        self.requests, self.tokens = requests, tokens
        self.inputs, self.outputs, self.provider = inputs, outputs, provider
        if provider == "bedrock-chat-completions":
            if type(output_burndown) is not int or output_burndown < 1 or type(exclude_cache_reads) is not bool:
                raise ValueError("Bedrock Chat quota weight and cache-read rule must be declared.")
            self.output_burndown = output_burndown
        else:
            weight = 1 if output_burndown is _UNDECLARED_WEIGHT else output_burndown
            self.output_burndown = weight if provider == "anthropic-bedrock" else 1
        self.exclude_cache_reads = provider in ("anthropic", "anthropic-bedrock") if exclude_cache_reads is None else exclude_cache_reads
        self.clock, self.sleep = clock or time.monotonic, sleep or asyncio.sleep
        self.entries = deque()
        self.lock = asyncio.Lock()
        self._released = asyncio.Event()

    @classmethod
    def from_config(cls, config):
        if config.provider == "bedrock-chat-completions":
            return cls(config.requests_per_minute, config.tokens_per_minute,
                       provider=config.provider, output_burndown=config.bedrock_output_burndown,
                       exclude_cache_reads=config.bedrock_cache_reads_excluded)
        return cls(config.requests_per_minute, config.tokens_per_minute,
                   inputs=config.input_tokens_per_minute, outputs=config.output_tokens_per_minute,
                   provider=config.provider,
                   output_burndown=config.bedrock_output_burndown or 1,
                   exclude_cache_reads=(config.provider == "anthropic-bedrock" or
                       (config.provider == "anthropic" and not config.model.startswith("claude-haiku-3-5"))))

    def restore(self, events, *, wall_time=None):
        """Keep recent reservations when a run resumes in another process."""
        wall = time.time() if wall_time is None else wall_time
        now = self.clock()
        entries = {}
        for event in events:
            if event["event"] == "request_start":
                age = max(0.0, wall - event.get("started_at_unix", wall))
                if age < 60:
                    entries[event.get("request_id", len(entries))] = {
                        "at": now - age,
                        "input": event.get("rate_input_tokens", event["input_reservation"]),
                        "output": event.get("rate_output_tokens", event["output_cap"]),
                        "tokens": event.get("rate_tokens", event["input_reservation"] + event["output_cap"]),
                    }
        for event in events:
            ticket = entries.get(event.get("request_id"))
            if ticket is not None:
                for field in ("input", "output"):
                    if "rate_" + field + "_tokens" in event:
                        ticket[field] = event["rate_" + field + "_tokens"]
                if "rate_tokens" in event:
                    ticket["tokens"] = event["rate_tokens"]
        self.entries = deque(sorted(entries.values(), key=lambda e: e["at"]))

    async def acquire(self, incoming, outgoing=0, *, combined=None):
        # Bedrock reserves input plus the output cap unweighted; the weight applies at settle.
        ticket = {"input": incoming, "output": outgoing,
                  "tokens": incoming + outgoing if combined is None else combined}
        limits = {"input": self.inputs, "output": self.outputs, "tokens": self.tokens}
        oversized = any(limit is not None and ticket[k] > limit for k, limit in limits.items())
        if oversized and self.provider in ("anthropic-bedrock", "bedrock-chat-completions"):
            raise RunLimit("rate_reservation_exceeds_limit")
        # An estimate can exceed an entire budget. Wait a full window, then
        # admit it alone instead of assigning a model failure. Real provider
        # rejection still follows the bounded retry policy.
        ready = self.clock() + (60 if oversized else 0)
        while True:
            async with self.lock:
                now = self.clock()
                while self.entries and self.entries[0]["at"] <= now - 60:
                    self.entries.popleft()
                fits = ((self.requests is None or len(self.entries) < self.requests)
                        and all(limit is None or sum(e[k] for e in self.entries) + ticket[k] <= limit
                                for k, limit in limits.items()))
                if (fits and not oversized) or (oversized and not self.entries and now >= ready):
                    ticket["at"] = now
                    self.entries.append(ticket)
                    return ticket
                wake = self.entries[0]["at"] + 60 if self.entries else ready
                delay = max(0.001, wake - now)
                released = self._released
            sleeper = asyncio.create_task(self.sleep(delay))
            changed = asyncio.create_task(released.wait())
            try:
                done, _ = await asyncio.wait((sleeper, changed), return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    task.result()
            finally:
                for task in (sleeper, changed):
                    if not task.done():
                        task.cancel()
                await asyncio.gather(sleeper, changed, return_exceptions=True)

    def discard(self, ticket):
        """A request stopped before dispatch consumes no rate capacity."""
        previous = len(self.entries)
        self.entries = deque(e for e in self.entries if e is not ticket)
        if len(self.entries) != previous:
            # Wake acquisitions against this generation even if their old
            # rolling-window expiry is still far away.
            self._released.set()
            self._released = asyncio.Event()

    def current(self, ticket):
        """A spend wait may outlast this rolling rate reservation."""
        return ticket["at"] > self.clock() - 60 and any(entry is ticket for entry in self.entries)

    def settle(self, ticket, incoming, outgoing, *, cache_read_tokens=0):
        if self.exclude_cache_reads:
            incoming = max(0, incoming - (cache_read_tokens or 0))
        ticket.update(input=incoming, output=outgoing)
        # OpenAI's documented TPM admission uses max(output cap, input estimate),
        # not actual completion usage. The Azure route keeps this same scaffold.
        if self.provider not in ("openai", "azure-openai"):
            ticket["tokens"] = incoming + self.output_burndown * outgoing


class ActiveClock:
    """Pause the task deadline while the harness waits for rate or spend capacity."""

    def __init__(self):
        self.started, self.wait_seconds, self.deadline = time.monotonic(), 0.0, None
        self.phase = "environment"

    @property
    def active_seconds(self):
        return time.monotonic() - self.started - self.wait_seconds

    @contextmanager
    def admission(self):
        """Spend admission is harness waiting, not model or environment time."""
        when = self.deadline.when() if self.deadline else None
        if self.deadline:
            self.deadline.reschedule(None)
        start = time.monotonic()
        self.phase = "spend_wait"
        try:
            yield
        finally:
            elapsed = time.monotonic() - start
            self.wait_seconds += elapsed
            if self.deadline and when is not None:
                self.deadline.reschedule(when + elapsed)

    async def wait(self, awaitable, timeout, guard):
        """Wait for the awaitable; the run guard's stop ends the wait with its reason."""
        when = self.deadline.when() if self.deadline else None
        if self.deadline:
            self.deadline.reschedule(None)
        start = time.monotonic()
        request = asyncio.create_task(awaitable)
        stopped = asyncio.create_task(guard.stopped.wait())
        try:
            done, _ = await asyncio.wait((request, stopped), timeout=timeout,
                                        return_when=asyncio.FIRST_COMPLETED)
            if request in done:
                return request.result()
            if stopped in done:
                raise RunStopped(guard.reason)
            raise RunLimit("rate_wait_timeout")
        finally:
            for task in (request, stopped):
                if not task.done():
                    task.cancel()
            await asyncio.gather(request, stopped, return_exceptions=True)
            elapsed = time.monotonic() - start
            self.wait_seconds += elapsed
            if self.deadline and when is not None:
                self.deadline.reschedule(when + elapsed)


def _reservation_ceiling(cap, overshoot):
    """The float at or below the exact cap + X, as a round sets its guard's ceiling.

    At or below by exact value and by text.
    """
    exact = Decimal(str(cap)) + Decimal(str(overshoot))
    value = float(exact)
    if Decimal(value) > exact or Decimal(str(value)) > exact:
        value = math.nextafter(value, -math.inf)
    return value


class SpendGuard:
    """Reserve before dispatch with two ledgers. Uncertain requests keep their full reservation.

    Each request reserves F, a true upper bound on what it can cost (a
    conservative text size estimate at the highest input rate, plus the whole
    output cap; not a vendor tokenizer). charged is the hard ledger: settled true
    cost plus F for every request in flight or held uncertain. The expected
    ledger counts those at r x F instead. A request is dispatched only if, with
    its own F, the expected ledger stays at or under the cap and the hard ledger
    at or under the cap plus the overshoot allowance X. So the true bill can never
    pass the cap by more than X. Provider account limits remain necessary. The
    trace ledger survives resume; a resumed base counts in full in both ledgers.
    """

    def __init__(self, config, charged=0.0, *, hard_ceiling_usd=None):
        self.config, self.charged = config, charged
        # RunConfig always declares both (defaults 0.30 and $5). A settings object
        # that declares neither gets the single full-reservation ledger (r 1, X 0).
        self.ratio = getattr(config, "spend_expected_ratio", 1.0)
        self._overshoot = getattr(config, "spend_overshoot_usd", 0.0)
        # A round's remaining allowance: the hard ledger never passes it.
        self._hard_ceiling = hard_ceiling_usd
        self.held = 0.0  # uncertain_held_usd: full reservations of uncertain outcomes, never released in-run
        self.reservation_excess = 0.0  # reservation_excess_usd: true cost above F, summed over replies
        self._uncertain_in_row = 0
        self._uncertain_total = 0
        self._outcomes = 0  # replies plus uncertain outcomes in this invocation
        self.lock = asyncio.Lock()
        self.condition = asyncio.Condition(self.lock)
        self.stopped = asyncio.Event()
        self.reason, self.detail = "spend_limit", {}  # why the run stopped, once it has
        self._anthropic_invalid_requests = 0
        self._bedrock_chat_invalid_episodes = 0
        self._gemini_invalid_episodes = 0
        self._outstanding = []
        self._episodes = []
        self._waiters = []
        self._pending = []
        self._episode = ContextVar("spend_episode", default=None)
        self._trace = ContextVar("spend_wait_trace", default=None)
        self._rate_admission = ContextVar("spend_rate_admission", default=None)
        self._notifier = None
        self.maximum_reservation = 0.0

    @property
    def outstanding(self):
        return len(self._outstanding)

    @property
    def overshoot_allowance(self):
        """X, the most the true bill may pass the cap; None without a cap."""
        cap = self.config.max_cost_usd
        if cap is None:
            return None
        if self._hard_ceiling is None or self._hard_ceiling >= _reservation_ceiling(cap, self._overshoot):
            # A round reserves cap + X per invocation, so X
            # is whole; no float subtraction may shave it. The round's ceiling is the
            # float at or below the exact cap + X, which can sit one step below the
            # float sum; that ceiling still covers X whole. _fits keeps its own
            # ceiling check, so the hard ledger never passes the exact reservation.
            return self._overshoot
        return max(0.0, min(self._overshoot, self._hard_ceiling - cap))

    @property
    def in_flight_usd(self):
        return sum(entry["amount"] or 0 for entry in self._outstanding)

    @property
    def uncertain_held_usd(self):
        return self.held

    @property
    def settled_usd(self):
        return self.charged - self.in_flight_usd - self.held

    @property
    def expected_ledger(self):
        return self.settled_usd + self.ratio * (self.in_flight_usd + self.held)

    def _fits(self, amount):
        """Both ledgers, with this request's own reservation added."""
        cap = self.config.max_cost_usd
        if cap is None:
            return True
        amount = amount or 0
        fits = (self.expected_ledger + self.ratio * amount <= cap
                and self.charged + amount <= cap + self.overshoot_allowance)
        if self._hard_ceiling is not None:
            # A round's reservation bounds the hard ledger even below the cap.
            fits = fits and self.charged + amount <= self._hard_ceiling
        return fits

    def _quiet(self):
        """Nothing in flight and no started episode between two requests.

        Every started episode is then waiting for spend, so no settlement can
        make room: only then may a misfit stop the arm.
        """
        if self._outstanding:
            return False
        blocked = [waiter["episode"] for waiter in self._waiters if waiter["episode"] is not None]
        return all(any(state is waiting for waiting in blocked) for state in self._episodes)

    def spend_record(self):
        """This invocation's spend, for the private summary and the round record."""
        return {"settled_usd": self.settled_usd, "uncertain_held_usd": self.held,
                "cap_usd": self.config.max_cost_usd, "overshoot_allowance_usd": self.overshoot_allowance,
                "expected_ratio": self.ratio, "reservation_excess_usd": self.reservation_excess}

    def uncertain_outcome(self, **detail):
        """Count an uncertain outcome across the arm; stop at UNCERTAIN_IN_A_ROW in a row, or from
        UNCERTAIN_TOTAL in total when uncertain outcomes are above UNCERTAIN_SHARE_PERCENT of all outcomes."""
        self._uncertain_in_row += 1
        self._uncertain_total += 1
        self._outcomes += 1
        if self._uncertain_in_row >= UNCERTAIN_IN_A_ROW or (
                self._uncertain_total >= UNCERTAIN_TOTAL
                and self._uncertain_total * 100 > UNCERTAIN_SHARE_PERCENT * self._outcomes):
            self.stop(UNCERTAIN_STOP, in_a_row=self._uncertain_in_row, total=self._uncertain_total, **detail)
            return True
        return False

    def reply_received(self):
        """A reply settles: the run of uncertain outcomes in a row ends."""
        self._uncertain_in_row = 0
        self._outcomes += 1

    @property
    def episode_admitted(self):
        state = self._episode.get()
        return state is not None and state["started"]

    @staticmethod
    def _task():
        try:
            return asyncio.current_task()
        except RuntimeError:  # synchronous settlement after asyncio.run is supported
            return None

    def _notify(self):
        """Schedule notification under the same lock; settlement itself never awaits.

        A lock holder only yields in Condition.wait, which releases that lock.
        Thus synchronous accounting cannot interleave with an admission update.
        """
        if not self._waiters:
            return
        if self._notifier is None or self._notifier.done():
            self._notifier = asyncio.get_running_loop().create_task(self._wake())

    async def _wake(self):
        async with self.condition:
            self.condition.notify_all()

    @contextmanager
    def tracing(self, trace):
        token = self._trace.set(trace)
        try:
            yield
        finally:
            self._trace.reset(token)

    @contextmanager
    def episode(self):
        """One scheduled episode, including every checkpoint of a rolling stay.

        Nested core.episode calls retain the worker's identity. A direct episode
        call gets the same lifecycle without requiring the worker dispatcher.
        """
        if self._episode.get() is not None:
            yield
            return
        state = {"started": False}
        token = self._episode.set(state)
        try:
            yield
        except asyncio.CancelledError:
            self.stop("cancelled")
            raise
        finally:
            # An exception after a reply but before durable settlement has an
            # uncertain bill. Retire the request, preserving its full charge.
            self.held += sum(entry["amount"] or 0 for entry in self._outstanding if entry["episode"] is state)
            self._outstanding[:] = [entry for entry in self._outstanding if entry["episode"] is not state]
            self._episodes[:] = [entry for entry in self._episodes if entry is not state]
            self._episode.reset(token)
            self._notify()

    @contextmanager
    def pending_request(self, *, ready, on_wait):
        """Keep continuation priority while either admission is pending.

        This marker owns neither spend nor rate capacity. A first request is
        still unadmitted until reserve grants it with a current rate ticket.
        """
        pending = {"episode": self._episode.get()}
        self._pending.append(pending)
        token = self._rate_admission.set((ready, on_wait))
        try:
            yield
        finally:
            self._rate_admission.reset(token)
            self._pending[:] = [entry for entry in self._pending if entry is not pending]
            self._notify()

    def _first_can_start(self, state, amount, waiter):
        """Observed-max headroom sets priority, not a future completion guarantee.

        A new episode's first request also needs expected-ledger room for one
        more request of every active episode: E + r x F + r x M x active <= cap.
        M is the largest reservation ever granted by this guard, including
        retries and finished episodes. The expected ledger already counts
        outstanding reservations at r, so they are not added twice. At cap 10
        and r 0.3, A's grant 4 settling at 1 permits B's first 4 (1+1.2+1.2).
        No whole-episode bound is assumed.
        """
        if state is None or state["started"]:
            return True
        cap = self.config.max_cost_usd
        if cap is None:
            # No spend cap: nothing to share, so no priority wait.
            return True
        # Give pending continuations priority even when only a new episode's
        # first request would fit the current allowance.
        if any(entry is not waiter and entry["episode"] is not None
               and entry["episode"]["started"] for entry in (*self._waiters, *self._pending)):
            return False
        headroom = self.ratio * self.maximum_reservation * len(self._episodes)
        return self.expected_ledger + self.ratio * (amount or 0) + headroom <= cap

    def anthropic_request_completed(self, invalid_request):
        """Count consecutive Anthropic outcomes across episodes, without an await."""
        self._anthropic_invalid_requests = self._anthropic_invalid_requests + 1 if invalid_request else 0
        return self._anthropic_invalid_requests >= 3

    def gemini_episode_completed(self, invalid_argument):
        """Count final episode outcomes, not individual turns or retries."""
        self._gemini_invalid_episodes = self._gemini_invalid_episodes + 1 if invalid_argument else 0
        if self._gemini_invalid_episodes >= 3:
            self.stop("gemini-invalid-argument-repeat", status=400)

    def bedrock_chat_episode_completed(self, invalid_request):
        """Count final episode outcomes, not individual turns or retries."""
        self._bedrock_chat_invalid_episodes = self._bedrock_chat_invalid_episodes + 1 if invalid_request else 0
        if self._bedrock_chat_invalid_episodes >= 3:
            self.stop("bedrock-chat-validation-repeat", status=400)

    def stop(self, reason, **detail):
        """Stop the run: no new request or episode is dispatched. The first stop's reason stands."""
        if not self.stopped.is_set():
            self.reason, self.detail = reason, detail
            self.stopped.set()
        self._notify()

    def estimate(self, incoming, outgoing):
        # The byte estimate is at least the token count, so a request near the
        # long-context step is reserved at the long rates.
        *inputs, output_price = rates(self.config, incoming)
        if any(rate is None for rate in inputs) or output_price is None:
            return None
        return ((incoming * max(inputs) + outgoing * output_price)
                * _price_multiplier(self.config, incoming) / 1_000_000)

    async def reserve(self, amount):
        """Grant only with the caller's other admission current, when supplied.

        A blocked request returns its unsent rate ticket through on_wait. When
        spend becomes available, False asks it to reacquire rate and recheck
        spend, without taking a provisional charge or admitting the episode.
        """
        state, trace = self._episode.get(), self._trace.get()
        ready, on_wait = self._rate_admission.get() or (None, None)
        waiter = {"episode": state}
        waiting = False
        async with self.condition:
            self._waiters.append(waiter)
            try:
                while True:
                    if self.stopped.is_set():
                        raise RunStopped(self.reason)
                    cap = self.config.max_cost_usd
                    if cap is not None and amount is None:
                        self.stop("spend_limit")
                        raise RunStopped(self.reason)
                    fits = self._fits(amount)
                    if fits and self._first_can_start(state, amount, waiter):
                        if ready is not None and not ready():
                            return False
                        was_waiting, waiting = waiting, False
                        if was_waiting and trace is not None:
                            # Finish the wait's durable record before taking an
                            # unsent reservation, so a write failure cannot bill it.
                            trace.write("spend_wait_end", amount=amount, outstanding=self.outstanding)
                        self.charged += amount or 0
                        self.maximum_reservation = max(self.maximum_reservation, amount or 0)
                        self._outstanding.append({"episode": state, "task": self._task(), "amount": amount})
                        if state is not None:
                            if not state["started"]:
                                state["started"] = True
                                self._episodes.append(state)
                        return True if ready is not None else None
                    if not fits and self._quiet():
                        self.stop("spend_limit")
                        raise RunStopped(self.reason)
                    if not waiting:
                        waiting = True
                        if trace is not None:
                            trace.write("spend_wait_start", amount=amount, outstanding=self.outstanding)
                        if not self._outstanding:
                            # Another waiter may now be the last to see the arm quiet.
                            self._notify()
                    if on_wait is not None:
                        on_wait()
                    try:
                        await self.condition.wait()
                    except asyncio.CancelledError:
                        self.stop("cancelled")
                        raise RunStopped(self.reason) from None
            finally:
                self._waiters[:] = [entry for entry in self._waiters if entry is not waiter]
                try:
                    if waiting and trace is not None:
                        trace.write("spend_wait_end", amount=amount, outstanding=self.outstanding)
                finally:
                    self._notify()

    def settle(self, reserved, actual, *, estimated=False):
        """Settle a request at its true cost, or hold it uncertain when actual is None.

        A held request stays at F in the hard ledger and r x F in the expected
        ledger. It is never released in a run. No await between the durable
        response event and this update.

        A known true cost above F stops the arm (reservation_exceeded) and adds
        the excess to reservation_excess_usd. A reply whose usage was estimated
        is skipped: it settles at max(F, estimate) on purpose.
        """
        if actual is not None:
            self.charged += actual - (reserved or 0)
            if not estimated and reserved is not None and actual > reserved + 1e-9:
                self.reservation_excess += actual - reserved
                self.stop(RESERVATION_EXCEEDED, reserved_usd=reserved, actual_usd=actual)
        else:
            self.held += reserved or 0
        state, task = self._episode.get(), self._task()
        matching = [entry for entry in self._outstanding if entry["amount"] == reserved]
        own = next((entry for entry in matching if entry["task"] is task
                    and entry["episode"] is state), None)
        # Preserve reserve(amount)/settle(amount,actual) callers that settle a
        # finished task from their parent. Equal reservations are fungible there.
        entry = own if own is not None else next(iter(matching), None)
        if entry is not None:
            self._outstanding[:] = [candidate for candidate in self._outstanding if candidate is not entry]
        self._notify()
