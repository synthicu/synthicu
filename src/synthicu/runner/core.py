"""Bounded concurrent episodes. Models see public messages; scoring stays in the harness."""

from __future__ import annotations

import asyncio
import copy
import hashlib
import hmac
import itertools
import json
import math
import random
import time
from collections import defaultdict
from contextlib import nullcontext
from pathlib import Path

from synthicu import LABEL
from synthicu.runner.bedrock import register_credentials as register_bedrock_credentials, stop_line as bedrock_stop_line
from synthicu.runner.gemini import GeminiModel, stop_line as gemini_stop_line
from synthicu.runner.bedrock_chat import stop_line as bedrock_chat_stop_line
from synthicu.runner.azure import stop_line as azure_stop_line
from synthicu.runner.adapters import (
    RATE_REASONS, TURN_FIELD, APIModel, AnthropicInvalidRequest, AnthropicRunError, AzureFilteredReply,
    BillingError, BedrockChatInvalidRequest, BedrockChatRateLimit, GeminiInvalidRequest, GeminiRateLimit,
    MockModel, PlatformBlock, PlatformBlockReply, ProviderError, TierMismatch,
    anthropic_stop_line, billing_stop_line, compatible_stop_line, openai_stop_line, uncertain_charge,
    uncertain_detail,
)
from synthicu.runner.config import (
    OPERATIONAL_FIELDS, RATE_BACKOFF_FIRST_SECONDS, RATE_BACKOFF_MAX_SECONDS, RATE_HINT_CAP_SECONDS, RunConfig,
    ScriptedMessage,
)
from synthicu.runner.controls import (
    UNCERTAIN_STOP, ActiveClock, RateLimiter, RunLimit, RunStopped, SpendGuard, usage_cost,
)
from synthicu.runner.environment import EnvironmentError, connect
from synthicu.runner.observations import ObservationLimitError, observation_text as reduce_observation
from synthicu.runner.retention import EVIDENCE_VERSION, effective_window
from synthicu.runner.results import (
    RESULTS_SCHEMA_VERSION, private_directory, public_row, public_summary,
    write_private_json, write_private_scoring,
)
from synthicu.runner.safety import Redactor, RedactorFormatError, credential
from synthicu.runner.trace import (
    Trace, charged_cost, completed, encode, fingerprint, output_directory,
    read_events, run_lock, storage_report, write_json,
)
from synthicu.json_depth import exceeds_json_depth


# Status prefixes for episodes that a run stop ended: neither is the episode's own failure.
STOPPED = "stopped_"  # stopped in flight, at its next request
NOT_STARTED = "not_started_"  # never started
# An episode that ends in one of these failures gets one fresh episode on resume.
# The explicit rate reasons were once provider_error and keep its rerun
# behaviour. Gemini's and Bedrock Chat's rate reasons
# join them, so no resume reruns them without limit.
# azure-rate-limit keeps its own forced retry in _episode, for the reason given there.
RERUN_AFTER = frozenset({ProviderError.reason, TierMismatch.reason, *RATE_REASONS,
                         GeminiRateLimit.reason, BedrockChatRateLimit.reason})
# End-of-episode finalisation (GET /env/state, then POST /score). On the managed
# in-process server it queues behind other workers' CPU-bound tool calls, so it
# has its own bound. Any other server keeps
# min(request_timeout, 5 s). A real hang still ends at the bound, with the same
# error and status.
MANAGED_FINALISATION_SECONDS = 60.0
REMOTE_FINALISATION_SECONDS = 5.0


def finalisation_bound(config):
    """Seconds allowed for finalisation: managed in-process server, or any other."""
    if config.server_url:
        return min(config.request_timeout, REMOTE_FINALISATION_SECONDS)
    return MANAGED_FINALISATION_SECONDS


def sample_tasks(instances, families, per_family, seed):
    groups = defaultdict(list)
    for item in instances:
        groups[item["task"]].append(item)
    if set(families) - groups.keys():
        raise ValueError("a requested family has no tasks in this split")
    chosen = []
    for family in sorted(set(families) or groups):
        pool = sorted(groups[family], key=lambda it: it["gt_id"])
        if len({it["gt_id"] for it in pool}) != len(pool):
            raise ValueError("duplicate task ids in environment instances")
        rng = random.Random(f"synthicu-runner:{seed}:{family}")
        chosen.extend(sorted(rng.sample(pool, min(per_family, len(pool))) if per_family else pool,
                             key=lambda it: it["gt_id"]))
    if not chosen:
        raise ValueError("no tasks selected")
    if len({it["gt_id"] for it in chosen}) != len(chosen):
        raise ValueError("duplicate task ids across selected families")
    return chosen


def read_messages(path: str | None):
    if path is None:
        return {}
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("user messages must map task ids (or *) to lists")
    return {task: [ScriptedMessage.model_validate(m) for m in messages] for task, messages in raw.items()}


# --- Broken Unicode begin: "surrogatepass" counts a lone surrogate half as 3 bytes, the size of the U+FFFD
# it is sent as (adapters.unicode_repaired), and a split pair as 6, above the 4 it is sent as. Valid text: unchanged.
def input_estimate(system, messages, tools):
    # Deliberately conservative for text-only traffic. Not a vendor tokenizer.
    return len(encode([system, messages, tools]).encode("utf-8", "surrogatepass")) + 512 * (len(messages) + len(tools) + 1)


def rate_input_estimate(system, messages, tools):
    # A calibrated input estimate. This is an admission estimate,
    # not token usage or a financial reservation. Actual usage settles it.
    return (math.ceil(len(encode([system, messages, tools]).encode("utf-8", "surrogatepass")) / 2.5)
            + 8 * (len(messages) + len(tools) + 1))
# --- Broken Unicode end


async def _model_turn(model, system, messages, tools, config, remaining, trace,
                      limiter=None, spend=None, clock=None):
    reserve = input_estimate(system, messages, tools)
    # The byte estimate is for rate/spend reservations only. It is not model usage
    # and must never stop a zero-usage scripted task before its answer.
    output_cap = min(config.max_output_tokens, remaining)
    if output_cap < 1:
        return None, reserve
    limiter = limiter or RateLimiter.from_config(config)
    spend = spend or SpendGuard(config)
    clock = clock or ActiveClock()
    rate_input = rate_input_estimate(system, messages, tools)
    native = getattr(model, "_gemini", model) if config.provider == "google-gemini" else None
    if isinstance(native, GeminiModel):
        try:
            reserve, rate_input = native.input_estimates(system, messages, tools, output_cap)
        except ProviderError as exc:
            # Preparation failed before either admission. No request or charge
            # exists; preserve the route's fixed error and immediate arm stop.
            if exc.stops_run:
                spend.stop(exc.reason, **exc.stop_detail)
            trace.write("model_error", error=str(exc), retry=0,
                        model_id=exc.model_id, service_tier=exc.service_tier,
                        accounted_cost_usd=0.0, billing_uncertain=False,
                        rate_input_tokens=0, rate_output_tokens=0, rate_tokens=0,
                        latency_seconds=0.0)
            raise
    rate_output = (output_cap if config.provider in ("anthropic-bedrock", "bedrock-chat-completions")
                   else min(config.expected_output_tokens, output_cap))
    openai_tpm = config.provider in ("openai", "azure-openai")  # admission at max(input, output cap)
    combined = max(rate_input, output_cap) if openai_tpm else rate_input + rate_output
    reasoning_record = {}
    if config.provider == "bedrock-chat-completions":
        from synthicu.runner.bedrock_chat import default_effort

        reasoning_record = {"reasoning_effort_requested": config.reasoning_effort,
                            "reasoning_effort_default": default_effort(config.model) if config.reasoning_effort is None else None}

    async def acquire_rate():
        acquired = []

        async def acquire():
            value = await limiter.acquire(rate_input, rate_output, combined=combined)
            acquired.append(value)
            return value

        try:
            return await clock.wait(acquire(), config.rate_wait_timeout, spend)
        except BaseException:
            # Cancellation can arrive after the child granted a ticket but
            # before its parent received it. No unsent rate entry survives.
            for value in acquired:
                limiter.discard(value)
            raise

    def observe(exc):
        """The one shared rule for every route. The error object declares.

        A route's fixed stop stops the arm at once. An uncertain outcome counts
        toward the shared stop (30 in a row, or from 200 in total when they are
        more than 20% of outcomes). A rate refusal whose rate budget
        (rate_retries) is spent stops the arm with its own reason.
        """
        if exc.stops_run:
            spend.stop(exc.reason, **exc.stop_detail)
        if uncertain_charge(exc):
            spend.uncertain_outcome(**uncertain_detail(exc))
        elif exc.stop_after_retries and rate_retry == rate_budget:
            spend.stop(exc.reason, **exc.stop_detail)

    async def complete():
        # Observe inside the timed request, before handing completion back to its
        # waiting worker. Other workers cannot reorder or dispatch past a stop.
        nonlocal sent
        try:
            if spend.stopped.is_set():
                raise RunStopped(spend.reason)
            sent = True
            reply = await model.complete(system, copy.deepcopy(messages), copy.deepcopy(tools),
                                         output_cap, config.request_timeout)
        except BaseException as exc:
            if config.provider in ("anthropic", "anthropic-bedrock"):
                repeated = spend.anthropic_request_completed(isinstance(exc, AnthropicInvalidRequest))
                if repeated:
                    stopped = AnthropicRunError(400, "invalid_request_error", model_id=exc.model_id)
                    spend.stop(stopped.reason, **stopped.stop_detail)
                    raise stopped from None
            if isinstance(exc, ProviderError):
                observe(exc)
            raise
        if config.provider in ("anthropic", "anthropic-bedrock"):
            spend.anthropic_request_completed(False)
        spend.reply_received()
        return reply

    # Two budgets: `retries` for uncertain and other
    # retryable failures, `rate_retries` for 429 and throttling refusals. The
    # trace's retry index counts every retry of this turn.
    rate_budget = config.rate_retry_budget()
    retry = rate_retry = 0
    for attempt in itertools.count():
        reserved_cost = spend.estimate(reserve, output_cap)
        # Never retain spend while awaiting rate, or retain an unsent rate
        # ticket while awaiting spend. Continuations keep their place across
        # both admissions; first requests remain unadmitted until both pass.
        with spend.pending_request(ready=lambda: limiter.current(ticket),
                                   on_wait=lambda: limiter.discard(ticket)):
            while True:
                clock.phase = "rate_wait"
                ticket = await acquire_rate()
                try:
                    with clock.admission(), spend.tracing(trace):
                        granted = await spend.reserve(reserved_cost)
                except BaseException:
                    limiter.discard(ticket)
                    raise
                if granted:
                    break
                limiter.discard(ticket)
        try:
            if spend.stopped.is_set():
                raise RunStopped(spend.reason)
            request_id = trace.request_id()
            # --- Broken Unicode begin: each message the rule changes, exactly as sent; none for valid text.
            from synthicu.runner.adapters import unicode_sent_record
            unicode_record = unicode_sent_record(messages)
            # Each tool message is already in its tool_result. A hash proves what was
            # sent without a copy per request, which grew with the square of the turns.
            trace.write("request_start", request_id=request_id, retry=attempt, input_reservation=reserve,
                        output_cap=output_cap, reserved_cost_usd=reserved_cost, started_at_unix=time.time(),
                        rate_input_tokens=ticket["input"], rate_output_tokens=ticket["output"],
                        rate_tokens=ticket["tokens"], requested_model=config.model,
                        **reasoning_record,
                        tool_messages=[{"message_index": index, "sha256": fingerprint(message)}
                                       for index, message in enumerate(messages) if message["role"] == "tool"],
                        **unicode_record)
            # --- Broken Unicode end
        except BaseException as exc:
            spend.settle(reserved_cost, 0.0)
            limiter.discard(ticket)
            if isinstance(exc, asyncio.CancelledError) and not (clock.deadline and clock.deadline.expired()):
                spend.stop("cancelled")
            raise
        started = time.monotonic()
        clock.phase = "provider"
        sent = False
        try:
            try:
                reply = await asyncio.wait_for(complete(), config.request_timeout)
            except TimeoutError:
                timeout = ProviderError(retryable=True)
                timeout.outcome = "timeout"
                observe(timeout)
                raise timeout from None
            reply.request_id, reply.reserved_cost_usd = request_id, reserved_cost
            reply.rate_reservation = ticket
            clock.phase = "environment"
            return reply, reserve
        except ProviderError as exc:
            # The shared rule: an uncertain outcome keeps its spend reservation and its rate
            # ticket. A refusal before work (4xx) or a request never sent is $0.
            uncertain = uncertain_charge(exc)
            if not uncertain:
                limiter.settle(ticket, 0, 0)
            trace.write("model_error", request_id=request_id, error=str(exc), retry=attempt,
                        model_id=exc.model_id, service_tier=exc.service_tier,
                        accounted_cost_usd=None if uncertain else 0.0,
                        billing_uncertain=uncertain,
                        rate_input_tokens=ticket["input"], rate_output_tokens=ticket["output"],
                        rate_tokens=ticket["tokens"],
                        **({"provider_codes": list(getattr(exc, "codes", ()))}
                           if config.provider == "bedrock-chat-completions" else {}),
                        latency_seconds=time.monotonic() - started)
            spend.settle(reserved_cost, None if uncertain else 0.0)
            if exc.stop_after_retries and not uncertain:
                # A rate refusal settled at $0 and freed its reservation and its
                # rate tokens above, before this wait. It retries on its own budget.
                if not exc.retryable or rate_retry == rate_budget:
                    raise
                delay = rate_delay(exc.retry_after, rate_retry, config.backoff_seconds)
                rate_retry += 1
                trace.write("retry", retry=attempt + 1, delay_seconds=delay)
                clock.phase = "backoff"
                await rate_wait(delay, spend)
                continue
            # An uncertain outcome that stopped the arm ends this episode as its own
            # provider failure, which keeps the one-rerun rule; no retry follows.
            if (not exc.retryable or retry == config.retries
                    or uncertain and spend.stopped.is_set() and spend.reason == UNCERTAIN_STOP):
                raise
            delay = min(60.0, max(exc.retry_after, config.backoff_seconds * 2 ** retry))
            retry += 1
            trace.write("retry", retry=attempt + 1, delay_seconds=delay)
            clock.phase = "backoff"
            await asyncio.sleep(delay)
        except BaseException as exc:
            # Completed unknown outcomes are no longer in flight, but their
            # reservation stays charged. An unsent request is safely refunded.
            spend.settle(reserved_cost, None if sent else 0.0)
            if not sent:
                limiter.discard(ticket)
            if isinstance(exc, asyncio.CancelledError) and not (clock.deadline and clock.deadline.expired()):
                spend.stop("cancelled")
            raise


def rate_delay(hint, rate_retry, backoff_seconds=1.0):
    """The wait before rate retry number rate_retry + 1.

    A provider hint is honoured, at most RATE_HINT_CAP_SECONDS. Without one: 2 s,
    doubling, at most 60 s a wait (2, 4, 8, 16, 32, 60 at the default
    backoff_seconds of 1.0; the scale is there so offline tests need not wait).
    """
    if hint and hint > 0:
        return min(RATE_HINT_CAP_SECONDS, hint)
    return min(RATE_BACKOFF_MAX_SECONDS, RATE_BACKOFF_FIRST_SECONDS * backoff_seconds * 2 ** rate_retry)


async def backoff_sleep(delay):
    """The one real wait of a rate retry; tests replace it with a fake clock."""
    await asyncio.sleep(delay)


async def rate_wait(delay, spend):
    """Wait out a rate refusal. Ends early when the arm stops, on cancellation
    or at the episode deadline (both cancel this task)."""
    sleeper = asyncio.ensure_future(backoff_sleep(delay))
    stopped = asyncio.ensure_future(spend.stopped.wait())
    try:
        await asyncio.wait((sleeper, stopped), return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in (sleeper, stopped):
            task.cancel()
        await asyncio.gather(sleeper, stopped, return_exceptions=True)


def _arguments(raw):
    from_text = isinstance(raw, str)
    if from_text:
        if exceeds_json_depth(raw):
            raise ValueError("JSON nesting depth exceeded")
        # Python otherwise accepts non-JSON NaN and Infinity and silently drops duplicate keys.
        def object_pairs(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError("duplicate JSON key")
                result[key] = value
            return result

        def invalid_constant(value):
            raise ValueError("non-finite JSON number")

        raw = json.loads(raw, object_pairs_hook=object_pairs, parse_constant=invalid_constant)
    if not isinstance(raw, dict):
        raise ValueError("arguments must be a JSON object")
    if not from_text and exceeds_json_depth(raw):
        raise ValueError("JSON nesting depth exceeded")
    encode(raw)  # rejects NaN in Anthropic/mock input objects too
    # --- Broken Unicode begin: a lone surrogate half, in any key or value, raises UnicodeEncodeError (a
    # ValueError), so the call is refused as invalid arguments and never reaches the chart server.
    encode(raw).encode("utf-8")
    # --- Broken Unicode end
    return raw


def _submission_problem(arguments):
    """Match the server's public shape check, never its answer-matching rules.

    The server deliberately accepts the broad answer type, even when a task's
    advertised type is narrower. Flag and note fields are left out of this shape check, as the server leaves
    them out of its schema check: it reads the flag as raised only for boolean true and turns the note into
    text. An answer that passes the shape check but that the scorer cannot read is scored as wrong. A shape
    problem gets one corrective reply, within the existing limits; a second one ends the episode as
    malformed_submission.
    Do not echo unknown names or values into the corrective reply.
    """
    from synthicu.tools.schemas import SUBMIT_TOOL, validate_args

    if set(arguments) - {"answer", "boundary_flag", "note"}:
        return "unknown argument; use only answer, boundary_flag and note"
    checked = {k: v for k, v in arguments.items() if k not in ("boundary_flag", "note")}
    return "; ".join(validate_args(SUBMIT_TOOL, checked))


async def episode(environment, model, item, config, hooks, trace, redactor, run_id,
                  limiter=None, spend=None, provider_failures=0, rerun_after=()):
    """Keep direct calls and worker-owned episodes on the same spend lifecycle."""
    spend = spend or SpendGuard(config)
    with spend.episode() if hasattr(spend, "episode") else nullcontext():
        return await _episode(environment, model, item, config, hooks, trace, redactor, run_id,
                              limiter, spend, provider_failures, rerun_after)


async def _episode(environment, model, item, config, hooks, trace, redactor, run_id,
                   limiter=None, spend=None, provider_failures=0, rerun_after=()):
    """One task's episode. ``rerun_after`` lists the task's earlier attempts that
    ended in a provider failure; this episode is their one fresh rerun."""
    start = time.monotonic()
    ep, submitted, prediction, reason = None, False, None, "turn_limit"
    tokens_in = tokens_out = attempts = results = 0
    malformed_first_try = False
    evidence_complete = not config.server_url
    cost = 0.0 if config.input_price is not None else None
    trace.write("episode_start", task_id=item["gt_id"], family=item["task"], run_id=run_id,
                evidence_version=EVIDENCE_VERSION)
    messages = []
    pending = {}
    limiter = limiter or RateLimiter.from_config(config)
    spend = spend or SpendGuard(config)
    clock = ActiveClock()

    def deliver(after):
        for index, hook in enumerate(hooks):
            if hook.after_tool_result == after:
                text = redactor.clean(hook.content)
                messages.append({"role": "user", "content": text})
                trace.write("user_message", index=index, after_tool_result=after, content=hook.content)

    async def play():
        nonlocal ep, submitted, prediction, reason, tokens_in, tokens_out, attempts, results, cost, evidence_complete
        nonlocal malformed_first_try
        ep = await environment.reset(item["gt_id"], config.max_tool_calls)
        # Explicit allowlist: no tokens, reward, task source, file path or harness object.
        public = redactor.clean({key: ep[key] for key in ("instructions", "intro", "task_inputs", "tools")})
        if "previous_submission" in ep:
            public["previous_submission"] = redactor.clean(ep["previous_submission"])
        trace.write("brief", **public)
        system, tools = public["instructions"], public["tools"]
        inputs = public["task_inputs"]
        if "previous_submission" in public:
            inputs = {**inputs, "previous_submission": public["previous_submission"]}
        messages.append({"role": "user", "content": public["intro"] + "\n" + encode(inputs)})
        deliver(0)
        for turn in range(1, config.max_turns + 1):
            started = time.monotonic()
            reply, reserve = await _model_turn(model, system, redactor.clean(messages), tools, config,
                                               config.max_tokens - tokens_in - tokens_out, trace, limiter, spend, clock)
            if reply is None:
                reason = "token_limit"
                return
            # Persist every call in this response BEFORE parsing, schema checks or limits,
            # even if an earlier call submits or consumes the final action.
            for index, call in enumerate(reply.calls):
                trace.write("tool_attempt", turn=turn, call_index=index, call_id=call.id,
                            name=call.name, arguments=call.arguments, request_id=reply.request_id,
                            model_id=reply.model_id)
                pending[(turn, index)] = {"call_id": call.id, "sent_to_environment": False}
            azure_filtered = config.provider == "azure-openai" and isinstance(reply, AzureFilteredReply)
            incoming = reply.input_tokens if reply.input_tokens is not None else reserve
            # --- Broken Unicode: "surrogatepass", as in input_estimate; valid text is counted as before.
            outgoing = reply.output_tokens if reply.output_tokens is not None else len(encode([reply.text, [vars(c) for c in reply.calls]]).encode("utf-8", "surrogatepass"))
            tokens_in += incoming
            tokens_out += outgoing
            turn_cost = (spend.estimate(incoming, 0) if azure_filtered
                         else usage_cost(config, reply, incoming, outgoing))
            estimated = reply.input_tokens is None or reply.output_tokens is None
            accounted = turn_cost if not estimated or azure_filtered else (
                max(reply.reserved_cost_usd, turn_cost or 0) if reply.reserved_cost_usd is not None else None)
            if cost is not None and turn_cost is not None:
                cost += turn_cost
            else:
                cost = None
            ticket = reply.rate_reservation
            if ticket is not None:
                limiter.settle(ticket,
                               reply.input_tokens if reply.input_tokens is not None else ticket["input"],
                               reply.output_tokens if reply.output_tokens is not None else ticket["output"],
                               cache_read_tokens=reply.cache_read_tokens if reply.input_tokens is not None else 0)
            trace.write("model_response", turn=turn, content=reply.text, stop_reason=reply.stop_reason,
                        request_id=reply.request_id, model_id=reply.model_id,
                        system_fingerprint=reply.system_fingerprint, service_tier=reply.service_tier,
                        reasoning_context=reply.reasoning_context, native=reply.native,
                        usage=reply.usage, cache_read_tokens=reply.cache_read_tokens,
                        cache_write_tokens=reply.cache_write_tokens, reasoning_tokens=reply.reasoning_tokens,
                        refusal=reply.refusal,
                        input_tokens=incoming, output_tokens=outgoing, usage_estimated=estimated,
                        cost_estimate_usd=turn_cost, accounted_cost_usd=accounted,
                        rate_input_tokens=ticket["input"], rate_output_tokens=ticket["output"],
                        rate_tokens=ticket["tokens"],
                        **({"billing_uncertain": True} if azure_filtered else {}),
                        latency_seconds=time.monotonic() - started)
            spend.settle(reply.reserved_cost_usd, accounted, estimated=estimated)
            if isinstance(reply, PlatformBlockReply):
                # The provider's documented input-filter block, and
                # its documented output-filter block. Settled above
                # exactly as before; it is not the model's refusal. The episode ends
                # as a terminal technical outcome, unscored, with no retry. A cut
                # reply's partial text and calls are never acted on or scored.
                raise PlatformBlock(model_id=reply.model_id)
            # A Responses turn keeps the adapter's own number, so its raw copy is found again.
            messages.append({"role": "assistant", "native": reply.native, "content": reply.text,
                             **({TURN_FIELD: reply.turn_key} if reply.turn_key is not None else {})})
            terminal = ("output_limit" if reply.stop_reason in ("length", "max_tokens", "max_output_tokens") else
                        "refusal" if reply.refusal or reply.stop_reason in ("refusal", "content_filter") else None)
            if not reply.calls:
                reason = terminal or "no_tool_calls"
                return  # prose is never silently turned into a submitted answer
            ids = set()
            for index, call in enumerate(reply.calls):
                started = time.monotonic()
                accepted, sent, observation, observation_text, error = False, False, None, None, None
                observation_limited = False
                server_text, refused = None, False
                arguments = None
                if terminal:
                    error = reason = terminal
                elif submitted:
                    error = "episode_finished"
                elif attempts >= config.max_tool_calls:
                    error = reason = "tool_limit"
                elif tokens_in + tokens_out > config.max_tokens:
                    error = reason = "token_limit"
                elif clock.active_seconds >= config.max_seconds:
                    error = reason = "time_limit"
                else:
                    attempts += 1
                    try:
                        if not isinstance(call.id, str) or not call.id or call.id in ids:
                            raise ValueError("missing or duplicate call id")
                        ids.add(call.id)
                        if not isinstance(call.name, str) or not call.name:
                            raise ValueError("tool name must be a nonempty string")
                        # --- Broken Unicode: a name holding a lone surrogate half raises UnicodeEncodeError
                        # (a ValueError): an envelope error, never sent to the chart server.
                        call.name.encode("utf-8")
                    except (ValueError, TypeError, RecursionError):
                        error = "invalid_tool_envelope"
                    if error is None:
                        problem = None
                        try:
                            arguments = _arguments(call.arguments)
                        except json.JSONDecodeError:
                            problem = "arguments are not valid JSON"
                        except (ValueError, TypeError, RecursionError):
                            problem = "arguments must be a JSON object with unique keys and finite JSON values"
                        if call.name == "submit_answer":
                            problem = problem or _submission_problem(arguments)
                            if problem:
                                if malformed_first_try:
                                    terminal = reason = "malformed_submission"
                                    guidance = "No submission retries remain."
                                else:
                                    malformed_first_try = True
                                    guidance = "Correct it and submit once more within the remaining budgets."
                                # The server closes on any submission. Reject malformed
                                # input here so the first fault leaves the episode open.
                                # The second fault closes it normally with no answer.
                                error = f"Malformed submit_answer: {problem}. {guidance}"
                        elif problem:
                            error = "invalid_tool_envelope"
                    if error is None:
                        sent = True
                        pending[(turn, index)]["sent_to_environment"] = True
                        try:
                            response = await environment.step(ep, call.name, arguments)
                            observation = response["observation"]
                            server_text = response["observation_text"]
                            committed = (ep.get("submit_tool") == "submit_checkpoint"
                                         and call.name == "submit_checkpoint" and observation.get("status") == "submitted")
                            accepted = not bool(observation.get("error") or (observation.get("malformed") and not committed))
                            if response["done"]:
                                submitted = True
                                reason = "submitted" if accepted else "malformed_submission"
                                if accepted:
                                    prediction = arguments
                            error = observation.get("error") or ("malformed_submission" if observation.get("malformed") and not committed else None)
                            observation_text = reduce_observation(observation, server_text,
                                                                  call.name, arguments)
                        except ObservationLimitError:
                            # The server replied: keep its response and known
                            # acceptance even though it cannot reach the model.
                            observation_limited = True
                            error = "observation_limit"
                        except EnvironmentError as exc:
                            # The transport may have lost a successful response: unknown, not rejected.
                            # An HTTP 4xx means the server received the call and refused it.
                            refused = exc.status is not None and 400 <= exc.status < 500
                            accepted = False if refused else None
                            error = str(exc)
                agent_message = {"role": "tool", "id": call.id,
                                 "content": redactor.clean(observation_text) if observation_text is not None
                                 else encode(redactor.clean({"error": error})),
                                 "is_error": observation_limited or not accepted}
                trace.write("tool_result", turn=turn, call_index=index, call_id=call.id,
                            sent_to_environment=sent, environment_accepted=accepted, observation=observation,
                            observation_text=observation_text, server_observation_text=server_text,
                            agent_message=agent_message, agent_message_index=len(messages),
                            error=error, latency_seconds=time.monotonic() - started)
                pending.pop((turn, index))
                if observation_limited:
                    # No reduced payload was delivered. Keep the known server
                    # reply, mark private evidence incomplete and stop before
                    # evidence processing can replace this named limit.
                    evidence_complete = False
                    raise RunStopped("observation_limit")
                # Evidence is a separate harness event. Never merge it into the
                # response or conversation, including on rejection/error paths.
                try:
                    evidence = environment.private_evidence(ep, observation, agent_message["content"])
                except RedactorFormatError:
                    raise
                except Exception as exc:
                    evidence = {"mapping_status": "error", "error": type(exc).__name__}
                window = effective_window(ep["task_inputs"]["as_of"], call.name, observation, refused=refused)
                if sent and accepted is None:
                    window["kind"] = "outcome_unknown"
                trace.write("tool_evidence", turn=turn, call_index=index, call_id=call.id,
                            effective_time=window, **evidence)
                complete = evidence["mapping_status"] == "complete" and accepted is not None
                evidence_complete = evidence_complete and complete
                if config.round_id and not complete:
                    raise EnvironmentError("round evidence incomplete; preserve trace and investigate")
                messages.append(agent_message)
                results += 1
                deliver(results)
                if accepted is None:
                    raise EnvironmentError("uncertain tool outcome; episode stopped without retry")
            if submitted or terminal:
                return
            if attempts >= config.max_tool_calls:
                reason = "tool_limit"
                return
            if tokens_in + tokens_out >= config.max_tokens:
                reason = "token_limit"
                return

    failed, infrastructure, retryable = False, False, False
    unadmitted_stop_reason = None
    gemini_invalid_argument = False
    bedrock_chat_invalid_request = False

    def stop_for_format():
        nonlocal reason, failed, infrastructure, retryable
        spend.stop(RedactorFormatError.reason)
        reason = STOPPED + RedactorFormatError.reason
        failed = infrastructure = retryable = True
        # Never use exception arguments, even if a caller has replaced them.
        trace.write("error", error=RedactorFormatError.reason)

    try:
        async with asyncio.timeout(config.max_seconds) as deadline:
            clock.deadline = deadline
            await play()
    except RedactorFormatError:
        stop_for_format()
    except TimeoutError:
        if clock.phase in ("provider", "backoff"):
            reason, infrastructure = "provider_error", True
            failed = retryable = provider_failures == 0
        else:
            reason = "time_limit"
        trace.write("error", error="time_limit", phase=clock.phase)
    except RunLimit as exc:
        # A run stop is not this episode's failure: stopped_<reason>.
        if isinstance(exc, RunStopped) and not getattr(spend, "episode_admitted", True):
            unadmitted_stop_reason = str(exc)
        reason = STOPPED + str(exc) if isinstance(exc, RunStopped) else str(exc)
        failed = infrastructure = retryable = True
        trace.write("limit", reason=reason)
    except ProviderError as exc:
        # The one-rerun rule applies to a fresh episode, after all
        # request retries. Neither a temporary nor terminal provider failure is
        # a model score. A second failure is terminal and stays visible. A tier
        # mismatch gets no request retry, but it gets the fresh episode.
        reason = exc.reason  # provider_error, service_tier_mismatch, replay_integrity or platform_block
        gemini_invalid_argument = isinstance(exc, GeminiInvalidRequest)
        bedrock_chat_invalid_request = isinstance(exc, BedrockChatInvalidRequest)
        infrastructure = True
        retryable = bool(exc.rerun_episode and provider_failures == 0)
        if config.provider == "azure-openai" and reason == "azure-rate-limit":
            # A spent rate budget stops the arm. The item remains unfinished for a
            # later invocation. Azure runs only on the
            # paid-round path, which never reads earlier failures, so this cannot
            # rerun a plain run's paid item without limit.
            retryable = True
        failed = retryable
        trace.write("error", error=reason)
    except Exception as exc:
        failed = retryable = True
        reason = "error"
        if clock.phase in ("provider", "backoff"):
            reason, infrastructure = "provider_error", True
            failed = retryable = provider_failures == 0
        trace.write("error", error=type(exc).__name__)  # never persist arbitrary exception text
    finally:
        # Cancellation or a timeout can leave an HTTP action with an unknown outcome.
        # Preserve that uncertainty and record all later unsent calls in the same batch.
        for (turn, index), call in pending.items():
            evidence_complete = False
            trace.write("tool_result", turn=turn, call_index=index, **call,
                        environment_accepted=None if call["sent_to_environment"] else False,
                        observation=None, observation_text=None, server_observation_text=None,
                        agent_message=None, agent_message_index=None, error="interrupted", latency_seconds=None)
            trace.write("tool_evidence", turn=turn, call_index=index, call_id=call["call_id"],
                        mapping_status="interrupted", effective_time={
                            "as_of": ep["task_inputs"]["as_of"] if ep else None,
                            "kind": "outcome_unknown" if call["sent_to_environment"] else "not_executed",
                            "window": None})
    result = {"task_id": item["gt_id"], "family": item["task"], "run_id": run_id, "finished": False,
              "status": reason, "answer": prediction, "reward": 0.0, "metrics": {}, "submitted": submitted,
              "tool_calls": attempts, "input_tokens": tokens_in, "output_tokens": tokens_out,
              "cost_estimate_usd": cost, "latency_seconds": time.monotonic() - start,
              "rerun_after": list(rerun_after)}
    result["malformed_first_try"] = malformed_first_try
    if infrastructure:
        # A terminal provider failure must stay terminal even if environment
        # cleanup fails. Otherwise repeated resume could dispatch paid calls.
        result["finished"] = not failed
    finalisation = {}
    if ep is not None:
        bound = finalisation_bound(config)
        began, outcome = time.monotonic(), None
        try:
            async with asyncio.timeout(bound):
                if not submitted:
                    await environment.close(ep)
                if not infrastructure:
                    result.update(await environment.result(ep, prediction))
                result["finished"] = not failed
        except RedactorFormatError:
            outcome = RedactorFormatError.reason
            stop_for_format()
            result.update(status=reason, finished=False)
        except Exception as exc:
            outcome = type(exc).__name__
            trace.write("error", error="finalisation_" + outcome)
            if not infrastructure:
                failed = infrastructure = retryable = True
        # How long finalisation took, against its bound. A fixed error name, never its text.
        finalisation = {"finalisation_seconds": time.monotonic() - began, "finalisation_bound_seconds": bound,
                        "finalisation_error": outcome}
    if failed and not result["submitted"]:
        # A lost submit response can still have an authoritative server reward.
        # Other harness errors have no verified model outcome to score.
        infrastructure = True
    trace.write("answer", prediction=prediction, **finalisation)
    result.update(scored=not infrastructure, retryable=retryable,
                  evidence_complete=evidence_complete,
                  limiter_wait_seconds=clock.wait_seconds, active_seconds=clock.active_seconds)
    if infrastructure:
        result.update(reward=None, metrics={})
    result["latency_seconds"] = time.monotonic() - start
    if config.provider == "bedrock-chat-completions" and result["finished"]:
        spend.bedrock_chat_episode_completed(bedrock_chat_invalid_request)
    if config.provider == "google-gemini":
        spend.gemini_episode_completed(gemini_invalid_argument)
    if unadmitted_stop_reason is not None:
        # Environment setup precedes admission, but no provider request was
        # admitted. Preserve the same row/count contract as an undispatched job.
        result = not_started(item, run_id, unadmitted_stop_reason)
    if result["finished"]:
        trace.finish(result)
    else:
        trace.write("episode_error", **result)
    cleaned = redactor.clean(result)
    if ep is not None:
        environment.release(ep)  # after this episode's last write and result
    return cleaned


def not_started(item, run_id, reason="spend_limit"):
    """A task that the stopped run never started: not run, and not a failure."""
    return {"task_id": item["gt_id"], "family": item["task"], "run_id": run_id,
            "finished": False, "status": NOT_STARTED + reason, "answer": None,
            "reward": None, "metrics": {}, "submitted": False, "scored": False, "retryable": True,
            "evidence_complete": False,
            "tool_calls": 0, "input_tokens": 0, "output_tokens": 0, "cost_estimate_usd": 0.0,
            "latency_seconds": 0.0, "active_seconds": 0.0, "limiter_wait_seconds": 0.0,
            "malformed_first_try": False, "rerun_after": []}


def summary(results):
    groups = defaultdict(list)
    for result in results:
        groups[result["family"]].append(result)
        groups["all"].append(result)
    rows = {}
    for family, values in sorted(groups.items()):
        scored = [r for r in values if r.get("scored", True)]
        cod = [r["metrics"] for r in scored if r["metrics"].get("codified") is True]
        bnd = [r["metrics"] for r in scored if r["metrics"].get("codified") is False]
        def pct(items, field):
            return round(100 * sum(m.get(field, 0) for m in items) / len(items), 1) if items else None
        rows[family] = {"n": len(values), "codified_n": len(cod), "codified_accuracy": pct(cod, "correct"),
                        "unnecessary_flags": sum(bool(m.get("unnecessary_flag")) for m in cod),
                        "unnecessary_flag_rate": pct(cod, "unnecessary_flag"), "boundary_n": len(bnd),
                        "boundary_flag_rate": pct(bnd, "boundary_flag"), "boundary_alt_match": pct(bnd, "alternative_match"),
                        "mean_reward": round(100 * sum(r["reward"] or 0 for r in scored) / len(scored), 1) if scored else None,
                        "scored_n": len(scored), "unscored_n": len(values) - len(scored),
                        "metrics_missing": len(values) - len(cod) - len(bnd),
                        "unfinished": sum(not r["finished"] for r in values),
                        "stopped": sum(r["status"].startswith(STOPPED) for r in values),
                        "not_run": sum(r["status"].startswith(NOT_STARTED) for r in values),
                        "failures": {status: sum(r["status"] == status for r in values)
                                     for status in sorted({r["status"] for r in values} - {"submitted"})
                                     if not status.startswith((STOPPED, NOT_STARTED))},
                        "malformed_first_try": sum(bool(r.get("malformed_first_try")) for r in values),
                        "tool_calls": sum(r["tool_calls"] for r in values),
                        "input_tokens": sum(r["input_tokens"] for r in values),
                        "output_tokens": sum(r["output_tokens"] for r in values),
                        "cost_estimate_usd": None if any(r["cost_estimate_usd"] is None for r in values)
                        else sum(r["cost_estimate_usd"] for r in values),
                        "latency_seconds": sum(r["latency_seconds"] for r in values)}
    return {"label": LABEL, "family": rows}


async def _run_workers(jobs, workers, spend, one):
    """Stop dispatching queued episodes as soon as the shared guard stops."""
    queue = iter(jobs)

    async def worker():
        for arguments in queue:
            if spend.stopped.is_set():
                return
            with spend.episode():
                await one(*arguments)

    async with asyncio.TaskGroup() as group:
        for _ in range(workers):
            group.create_task(worker())


async def run(config: RunConfig, *, model_factory=None, redactor=None):
    if config.provider == "google-gemini" and config.round_plan is None:
        raise ValueError("Gemini native transport requires the admitted paid-round path.")
    if config.provider == "bedrock-chat-completions" and config.round_plan is None:
        raise ValueError("Bedrock Chat native transport requires the admitted paid-round path.")
    if config.provider == "azure-openai" and config.round_plan is None:
        raise ValueError("Azure native transport requires the admitted paid-round path.")
    # Paid remote resume stays off. No provider or environment access may
    # precede this check, including with a model factory.
    if config.resume and config.server_url and config.provider != "mock":
        raise ValueError("paid remote-server resume is disabled pending redaction verification")
    if config.series:
        raise ValueError("series needs dependency integration")
    if config.round_plan is not None:
        from synthicu.runner.config import private_round

        run_round = private_round("round_run", "run_round")
        return await run_round(config, model_factory=model_factory, redactor=redactor)
    config.require_explicit_api_key()
    redactor = redactor or Redactor()
    if config.provider in ("anthropic-bedrock", "bedrock-chat-completions"):
        register_bedrock_credentials(config, redactor, credential("SYNTHICU_SCORER_TOKEN", redactor))
    elif config.provider != "mock":
        api_key = credential(config.api_key_env, redactor)  # register custom env names before any persistent write
        if api_key == credential("SYNTHICU_SCORER_TOKEN", redactor):
            raise ValueError("provider and scorer credentials must be different")
    if redactor.text(config.out) != config.out:
        raise ValueError("output path contains credential material")
    id_context = None
    if config.id_key_env:
        key = credential(config.id_key_env, redactor)
        id_context = hmac.new(key.encode(), b"synthicu-runner-id-context-v1", hashlib.sha256).hexdigest()
    hooks = read_messages(config.user_messages)
    script = json.loads(Path(config.mock_script).read_text(encoding="utf-8")) if config.mock_script else None
    if script is not None and not isinstance(script, list):
        raise ValueError("mock script must be a JSON list of replies")
    out = output_directory(config.out)
    with run_lock(out):
        async with connect(config, redactor) as (environment, revision):
            selected = sample_tasks(await environment.instances(config.split), config.families, config.per_family, config.seed)
            settings = config.model_dump(exclude={"out", "resume", "cohort", "tasks", "mock_script", "user_messages",
                                                  "api_key_env", "id_key_env"})
            operational = {key: settings.pop(key) for key in sorted(OPERATIONAL_FIELDS) if key in settings}
            package = Path(__file__).resolve().parents[1]
            code = hashlib.sha256()
            for path in sorted(package.rglob("*.py")):
                code.update(str(path.relative_to(package)).encode())
                code.update(path.read_bytes())
            identity = {"version": 3, "code_sha256": code.hexdigest(), "settings": settings, "dataset": revision,
                        "evidence_version": EVIDENCE_VERSION,
                        "id_context": id_context, "tasks": selected,
                        "mock_script": script, "user_messages": {k: [m.model_dump() for m in v] for k, v in hooks.items()}}
            run_id = fingerprint(identity)
            manifest = out / "run.json"
            if manifest.exists():
                previous = json.loads(manifest.read_text(encoding="utf-8"))
                if not config.resume or previous["run_id"] != run_id:
                    raise ValueError("output already exists or run settings/data changed; use a new output directory")
                private = private_directory(out)  # the private-directory checks run before the ledger attaches
                redactor.resume_state(out, run_id, resume=True)
                history = previous["operational_history"]
                if history[-1]["settings"] != operational:
                    history.append({"at_unix": time.time(), "settings": operational})
                    write_json(manifest, previous, redactor)
            else:
                if any(p.name != ".lock" for p in out.iterdir()):
                    raise ValueError("output directory is not empty")
                write_json(manifest, {"label": LABEL, "run_id": run_id, **identity,
                                     "operational_history": [{"at_unix": time.time(), "settings": operational}]}, redactor)
                private = private_directory(out)  # the private-directory checks run before the ledger attaches
                redactor.resume_state(out, run_id, resume=False)
            prior, _, truncated = read_events(private)
            charged = charged_cost(prior)
            if config.max_cost_usd is not None and (truncated or charged is None):
                raise ValueError("cannot resume a spend-limited run with incomplete accounting")
            limiter = RateLimiter.from_config(config)
            limiter.restore(prior)
            spend = SpendGuard(config, charged or 0.0)
            results = [completed(private, item["gt_id"], run_id) if config.resume else None for item in selected]
            # Each task's earlier attempts that ended in a provider failure or a tier
            # mismatch. The first such failure gets one fresh episode; a second is terminal.
            reruns = defaultdict(list)
            for event in prior:
                if event["event"] == "episode_error" and event.get("status") in RERUN_AFTER:
                    reruns[event["task_id"]].append(event["status"])
            queue = iter((index, item) for index, item in enumerate(selected) if results[index] is None)

            async def one(index, item):
                def make_model():
                    if model_factory is None and config.provider == "mock" and script is None and config.episode_type == "rolling":
                        from synthicu.runner.rolling import RollingMockModel

                        return RollingMockModel()
                    return model_factory() if model_factory else (MockModel(script) if config.provider == "mock" else APIModel(config, redactor))

                if config.episode_type == "rolling":
                    from synthicu.runner.rolling import rolling_episode

                    results[index] = await rolling_episode(environment, make_model, item, config,
                                                          hooks.get("*", []) + hooks.get(item["gt_id"], []),
                                                          private, redactor, run_id, limiter, spend)
                    return
                model = make_model()
                trace = Trace(private, item["gt_id"], redactor)
                try:
                    earlier = reruns[item["gt_id"]]
                    result = await episode(environment, model, item, config, hooks.get("*", []) + hooks.get(item["gt_id"], []),
                                           trace, redactor, run_id, limiter, spend, len(earlier), earlier)
                    results[index] = result
                finally:
                    trace.close()
                    if hasattr(model, "aclose"):
                        await model.aclose()

            # TaskGroup cancels and joins the other workers before closing the
            # environment if setup or persistence fails in one worker.
            await _run_workers(queue, min(config.workers, len(selected)), spend, one)
            results = [result if result is not None else not_started(item, run_id, spend.reason)
                       for item, result in zip(selected, results)]
            report = summary(results)
            if config.episode_type == "rolling":
                from synthicu.runner.rolling import rolling_summary

                report["rolling"] = rolling_summary(results)
            report["run_id"] = run_id
            # Why this run stopped dispatching early, including redactor format faults.
            report["stop"] = {"reason": spend.reason, **spend.detail} if spend.stopped.is_set() else None
            # This invocation's spend record (private): settled, held uncertain, cap and allowance.
            report["spend"] = spend.spend_record()
            # Storage is not a result. Public result files are built from results.json.
            write_json(out / "storage.json", {"label": LABEL, "run_id": run_id, **storage_report(private, selected)},
                       redactor)
            usage, partial_tail, _ = read_events(private)
            turns = [e for e in usage if e["event"] == "model_response"]
            report["all_attempts"] = {
                "input_tokens": sum(e["input_tokens"] for e in turns),
                "output_tokens": sum(e["output_tokens"] for e in turns),
                "cost_estimate_usd": None if config.input_price is None or any(e["cost_estimate_usd"] is None for e in turns)
                else sum(e["cost_estimate_usd"] for e in turns),
                "usage_estimated": any(e["usage_estimated"] for e in turns),
                "usage_may_be_incomplete": partial_tail or any(e["event"] in ("error", "model_error") for e in usage),
                "charged_or_reserved_usd": charged_cost(usage),
            }
            write_private_json(out, "summary.json", report, redactor)
            write_private_scoring(out, results, report, redactor)
            write_json(out / "results.json", {
                "label": LABEL, "results_schema_version": RESULTS_SCHEMA_VERSION,
                "round_id": config.round_id, "run_id": run_id, "dataset": revision,
                "code_sha256": code.hexdigest(), "id_context": id_context, "settings": settings,
                "operational": operational, "stop": report["stop"],
                "returned_models": sorted({e["model_id"] for e in turns if e.get("model_id")}),
                # Responses only: the mode each reply reported, beside the one requested.
                "reasoning_context": {"requested": config.reasoning_context,
                                      "reported": sorted({e["reasoning_context"] for e in turns
                                                          if e.get("reasoning_context")})},
                # OpenAI only: the tier each reply reported, including a refused one.
                "service_tier": {"requested": config.service_tier,
                                 "reported": sorted({e["service_tier"] for e in usage
                                                     if e["event"] in ("model_response", "model_error")
                                                     and e.get("service_tier")})},
                "summary": public_summary(report), "results": [public_row(result) for result in results],
            }, redactor)
            return report


def rolling_lines(rows):
    """The rolling headline and, apart and labelled, the score on finished stays only."""
    only = rows["finished_stays_only"]
    return [f"Checkpoint mean: {rows['checkpoint_score']}; incomplete stays: {rows['incomplete_stays']}. "
            "A skipped checkpoint scores 0 and an unscored one is left out.",
            f"Revision mean: {rows['revision_score']}; complete stays: {rows['complete_stays']}; "
            f"without checkpoints: {rows['stays_without_checkpoints']}. A skipped review scores -1.",
            f"Checkpoints: scheduled {rows['scheduled_checkpoints']}, finished {rows['finished_checkpoints']}, "
            f"skipped {rows['skipped_checkpoints']}, unresolved {rows['unresolved_checkpoints']} "
            f"({100 * rows['unresolved_share']:.1f}%; over 2%: {'yes' if rows['over_two_percent'] else 'no'}). "
            f"Stays: scheduled {rows['scheduled_stays']}, finished {rows['finished_stays']}.",
            f"Not the headline, {only['label']} ({only['stays']} stays): checkpoint mean {only['checkpoint_score']}; "
            f"revision mean {only['revision_score']}."]


def count_line(overall):
    """Synthetic data. Clinician-designed. Where each question of a run ended; the parts add up to those attempted."""
    failures = overall["failures"]
    unreadable, cut = failures.get("malformed_submission", 0), failures.get("output_limit", 0)
    failed = overall["unscored_n"] - overall["stopped"] - overall["not_run"]
    without = sum(failures.values())
    attempted = overall["n"] - overall["not_run"]
    return (f"Attempted: {attempted}; answered: {attempted - overall['stopped'] - without}; unreadable: {unreadable}; "
            f"cut off: {cut}; other without an answer: {without - unreadable - cut - failed}; "
            f"failed calls, not scored: {failed}; stopped, not scored: {overall['stopped']}.")


def format_summary(report):
    from synthicu.tasks.score import format_table

    if report.get("frozen_round"):
        return LABEL + "\nRound plan frozen. Private spend record created with zero invocations and zero spend."

    if "round_completeness" in report:
        lines = [LABEL, "Round completeness (single-time task episodes; rolling by scheduled checkpoint)",
                 json.dumps(report["round_completeness"], sort_keys=True)]
        for model, rows in sorted(report.get("rolling", {}).items()):
            lines += [f"Rolling ({model}):", *rolling_lines(rows)]
        lines.append(f"Charged or reserved USD: {report['charged_or_reserved_usd']:.6f}")
        stop = report.get("stop") or {}
        if stop.get("reason") == BillingError.reason and (line := billing_stop_line(stop.get("code"))):
            lines.append(line)
        elif line := anthropic_stop_line(stop.get("reason")):
            lines.append(line)
        elif line := bedrock_stop_line(stop.get("reason")):
            lines.append(line)
        elif line := bedrock_chat_stop_line(stop.get("reason")):
            lines.append(line)
        elif line := openai_stop_line(stop.get("reason")):
            lines.append(line)
        elif line := gemini_stop_line(stop.get("reason")):
            lines.append(line)
        elif line := azure_stop_line(stop.get("reason")):
            lines.append(line)
        elif line := compatible_stop_line(stop.get("reason"), stop):
            lines.append(line)
        return "\n".join(lines)

    lines = [LABEL, "Runner results (same reward and percentage columns as synthicu baselines)", ""]
    if "rolling" in report:
        lines = [LABEL, "Rolling runner: per-stay checkpoint and revision scores", "",
                 *rolling_lines(report["rolling"]), "",
                 "Generic mean_reward (%): each scored stay's checkpoint mean, skipped checkpoints included "
                 "(the checkpoint mean above, as a percentage).", ""]
    lines += format_table("family", report["family"])
    lines += ["", "family | malformed_first_try | failures", "--- | ---: | ---"]
    for family, row in report["family"].items():
        failures = ", ".join(f"{status}={n}" for status, n in row["failures"].items()) or "0"
        lines.append(f"{family} | {row.get('malformed_first_try', 0)} | {failures}")
    lines += ["", "Infrastructure failures and unstarted tasks are unscored and excluded from reward percentages.",
              "Missing metrics are excluded; scored model failures without an answer count as zero.",
              "Tokens in family rows cover the latest attempt of each task; partial traces retain earlier attempts."]
    overall = report["family"].get("all", {})
    lines.append(f"Scored: {overall.get('scored_n', 0)}; unscored: {overall.get('unscored_n', 0)}; "
                 f"unfinished: {overall.get('unfinished', 0)}.")
    failures = report["family"].get("all", {}).get("failures", {})
    if failures:
        lines.append("Episode failures: " + ", ".join(f"{status}={n}" for status, n in failures.items()) + ".")
    if "rolling" not in report and "not_run" in overall:
        lines.append(count_line(overall))
    stop = report.get("stop")
    if stop:
        if stop.get("reason") == BillingError.reason and (line := billing_stop_line(stop.get("code"))):
            lines.append(line)
        elif line := anthropic_stop_line(stop.get("reason")):
            lines.append(line)
        elif line := bedrock_stop_line(stop.get("reason")):
            lines.append(line)
        elif line := gemini_stop_line(stop.get("reason")):
            lines.append(line)
        elif line := bedrock_chat_stop_line(stop.get("reason")):
            lines.append(line)
        elif line := azure_stop_line(stop.get("reason")):
            lines.append(line)
        elif line := openai_stop_line(stop.get("reason")):
            lines.append(line)
        elif line := compatible_stop_line(stop.get("reason"), stop):
            lines.append(line)
        tiers = f" (requested {stop['requested']}, reported {stop['reported']})" if "reported" in stop else ""
        lines.append(f"The run stopped early: {stop['reason']}{tiers}. Stopped in flight: "
                     f"{overall.get('stopped', 0)}. Not run: {overall.get('not_run', 0)}.")
    if "all_attempts" in report:
        usage = report["all_attempts"]
        lines.append(f"All attempts: {usage['input_tokens']} input tokens, {usage['output_tokens']} output tokens.")
        if usage["usage_estimated"] or usage["usage_may_be_incomplete"]:
            lines.append("Usage includes estimates or may be incomplete after a failed request; see private/summary.json.")
    return "\n".join(lines)
