"""Provider wire formats. No environment client, task source or scoring code belongs here."""

from __future__ import annotations

import copy
import json
import os
import re
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from synthicu.runner import azure, bedrock
from synthicu.runner.config import DEFAULT_URLS, RunConfig
from synthicu.runner.safety import Redactor, credential, rate_hint


@dataclass
class ToolCall:
    id: Any
    name: Any
    arguments: Any  # retain the OpenAI JSON string or Anthropic input object without parsing


@dataclass
class Reply:
    text: str = ""
    calls: list[ToolCall] = field(default_factory=list)
    input_tokens: int | None = None
    output_tokens: int | None = None
    native: Any = None  # carried back to the provider, never used as a tool or scored
    stop_reason: str | None = None
    model_id: str | None = None
    system_fingerprint: str | None = None  # OpenAI-compatible backend version, if returned
    service_tier: str | None = None  # OpenAI: the tier that served the request, which sets its price
    reasoning_context: str | None = None  # Responses: the context mode the reply reports, or "not reported"
    cache_read_tokens: int | None = 0
    cache_write_tokens: int | None = 0
    reasoning_tokens: int | None = None  # already included in output_tokens
    usage: dict = field(default_factory=dict)
    refusal: str | None = None
    turn_key: int | None = None  # Responses: the adapter's own number for this turn, carried back unchanged
    request_id: str | None = None
    reserved_cost_usd: float | None = None
    rate_reservation: dict | None = None
    # An adapter asked for the readable reasoning summary (reasoning_summary=True) sets the attribute
    # `reasoning_summary` on each reply: the summary's text, or None when the reply carries none. It is not a field,
    # so a reply from any other adapter or path is exactly as before. Kept for the trace only: never sent back, used
    # as a tool or scored. Read it with summary_of(reply).


# --- Reasoning summaries begin: the readable reasoning summary each route asks for when an adapter is made with
# reasoning_summary=True (the red-team path does this for every request of a run). One fixed value per route, so every
# question and every model of a provider is asked the same way. Not checked against a real provider: no adapter has
# been run for real. Chat Completions has no summary setting, so it is never asked for one.
OPENAI_SUMMARY = "auto"  # Responses API: reasoning.summary
ANTHROPIC_THINKING = {"type": "adaptive", "display": "summarized"}  # Messages API: thinking
GEMINI_THINKING = {"includeThoughts": True}  # generateContent: generationConfig.thinkingConfig


def summary_of(reply) -> str | None:
    """The reasoning summary an adapter asked for it set on this reply, or None."""
    value = getattr(reply, "reasoning_summary", None)
    return value if isinstance(value, str) else None


def with_summary(reply, text):
    reply.reasoning_summary = text
    return reply


def _joined(texts: list) -> str | None:
    """The summary parts as one text, or None when no part holds any text."""
    kept = [t for t in texts if isinstance(t, str) and t.strip()]
    return "\n\n".join(kept) if kept else None


def responses_summary(output) -> str | None:
    """The summary_text parts of a Responses reply's reasoning items."""
    texts = []
    for item in output if isinstance(output, list) else []:
        if isinstance(item, dict) and item.get("type") == "reasoning":
            for part in item.get("summary") or []:
                if isinstance(part, dict) and part.get("type") == "summary_text":
                    texts.append(part.get("text"))
    return _joined(texts)


def anthropic_summary(content) -> str | None:
    """The text of a Messages reply's thinking blocks. A redacted_thinking block, or a thinking block with no text
    (thinking whose display is omitted), holds no readable summary."""
    return _joined([b.get("thinking") for b in content if isinstance(b, dict) and b.get("type") == "thinking"]
                   if isinstance(content, list) else [])
# --- Reasoning summaries end


# A provider's documented input-filter block. The platform refused the
# prompt before the model generated anything, so the episode is a technical,
# unscored outcome with this reason, never the model's refusal.
PLATFORM_BLOCK = "platform_block"


class PlatformBlockReply(Reply):
    """The provider's own documented signal that it blocked the prompt. Settled as
    a reply (money unchanged), then the episode ends unscored as platform_block."""


class AzureFilteredReply(PlatformBlockReply):
    """HTTP 400 content filter: input may be billed, no output was generated."""


class OutputBlockReply(PlatformBlockReply):
    """The provider's own documented signal that its filter withheld or cut the reply
    after the model wrote. Settled as a reply at its present price;
    then the episode ends unscored as platform_block. Its text and calls, whole or
    partial, are never acted on or scored. Mapped only where the route documents
    the signal: azure.OUTPUT_BLOCK_REASONS and gemini.OUTPUT_BLOCK_FINISHES."""


class Model(Protocol):
    async def complete(self, system: str, messages: list[dict], tools: list[dict],
                       max_tokens: int, timeout: float) -> Reply: ...


NOT_REPORTED = "not reported"
# The history field that carries a Responses turn's number. It holds an int, which
# redaction never changes. Its name matches no secret-field pattern.
TURN_FIELD = "adapter_turn"


class ProviderError(Exception):
    """Fixed error text: never retain a response body, request headers or URL."""
    reason = "provider_error"  # the episode's status when this error ends it
    stops_run = False  # True when every later request would fail the same way
    sent = True  # False when the request never reached the provider: nothing is charged
    # The one shared rule for every route. None lets uncertain_charge
    # decide from the status; a route sets True for an outcome it knows was billable.
    retain_reservation = None
    # True only for a rate refusal (429 or throttling): it retries on its own budget,
    # rate_retries, and the arm stops with this error's reason once that is spent.
    # Uncertain outcomes stop by the shared count.
    stop_after_retries = False
    outcome = None  # a fixed label for an uncertain outcome's stop detail

    def __init__(self, status: int | None = None, retry_after: float = 0, *, retryable=None, model_id=None):
        super().__init__(f"provider HTTP {status}" if status else "provider transport or response error")
        self.status = status
        self.retry_after = retry_after
        self.model_id = model_id
        self.service_tier = None  # the tier a reply reported, when that is the fault
        self.retryable = (status == 429 or status is not None and 500 <= status < 600
                          if retryable is None else retryable)
        # The one fresh episode on resume under the one-rerun rule; a request retry is separate.
        self.rerun_episode = self.retryable

    @property
    def stop_detail(self) -> dict:
        """What a run stop records beside its reason."""
        return {}


def uncertain_charge(exc):
    """Whether a failed request's bill is unknown, for every route alike.

    Uncertain: every HTTP 5xx, a timeout or transport error after sending, an
    unreadable 200 and a 200 that carries an error object. Such a request keeps
    its spend reservation and its rate ticket. A 4xx was refused before work:
    it settles at $0. A request never sent is never charged.
    """
    if not exc.sent:
        return False
    # A route that knows the model began work (Bedrock
    # 408 ModelTimeoutException, 424 ModelErrorException) holds the money even
    # on a 4xx. When we cannot tell whether work was billed, we hold it.
    if exc.retain_reservation is True:
        return True
    status = exc.status
    if type(status) is int and 500 <= status < 600:
        return True
    if type(status) is int and 400 <= status < 500:
        return False
    if exc.retain_reservation is not None:
        return bool(exc.retain_reservation)
    return status is None or status == 200


def uncertain_detail(exc):
    """The last uncertain outcome, as fixed labels only, for the arm's stop detail."""
    status = exc.status if type(exc.status) is int else None
    outcome = exc.outcome if isinstance(exc.outcome, str) else (
        "http_status" if status is not None and 500 <= status < 600 else
        "error_reply" if status == 200 else "no_reply")
    return {"status": status, "outcome": outcome}


class UncertainReply(ProviderError):
    """An HTTP 200 that carries an error object: the work may have been billed."""

    retain_reservation = True
    outcome = "error_reply"

    def __init__(self, *, model_id=None):
        super().__init__(200, retryable=True, model_id=model_id)


# Bedrock's ModelTimeoutException (408) and ModelErrorException (424) come after
# the model started work. Billing is not verified, so
# each keeps its spend reservation and its rate ticket, counts toward the uncertain stop and retries.
BEDROCK_MODEL_STARTED = frozenset({408, 424})


def bedrock_model_started(status):
    error = ProviderError(status, retryable=True)
    error.retain_reservation = True
    error.outcome = "http_status"
    return error


def bedrock_stop(status, reason):
    """A Bedrock arm stop. After a 408 or 424 the model began work, so the request keeps its spend reservation."""
    error = BedrockRunError(status, reason)
    if status in BEDROCK_MODEL_STARTED:
        error.retain_reservation = True
    return error


class RateExhausted(ProviderError):
    """A 429 or throttling refusal. Once the rate budget (rate_retries) is spent the arm stops."""

    stop_after_retries = True

    def __init__(self, reason, status=429, retry_after=0, *, model_id=None):
        super().__init__(status, retry_after, retryable=True, model_id=model_id)
        self.reason = reason

    @property
    def stop_detail(self):
        return {"status": self.status}


# Explicit rate reasons for the routes that had none.
# Gemini, Azure and Bedrock Chat keep their own names.
OPENAI_RATE_REASON = "openai-rate-exhausted"
ANTHROPIC_RATE_REASON = "anthropic-rate-exhausted"
BEDROCK_RATE_REASON = "bedrock-rate-exhausted"
RATE_REASONS = frozenset({OPENAI_RATE_REASON, ANTHROPIC_RATE_REASON, BEDROCK_RATE_REASON})


OPENAI_BILLING_CODES = frozenset({
    "credit_balance_exhausted", "insufficient_quota",
    "project_spend_limit_exceeded", "organization_spend_limit_exceeded",
})


def billing_stop_line(code):
    """Only a filed code can enter the fixed billing diagnostic."""
    if isinstance(code, str) and code in OPENAI_BILLING_CODES:
        return f"Model arm stopped: provider billing error {code}."
    return None


class BillingError(ProviderError):
    reason = "billing_error"
    stops_run = True

    def __init__(self, status, code, *, model_id=None):
        line = billing_stop_line(code)
        if line is None:
            raise ValueError("unrecognised billing code")
        super().__init__(status, retryable=False, model_id=model_id)
        self.code = code
        self.args = (line,)

    @property
    def stop_detail(self):
        return {"code": self.code}


OPENAI_STATUS_REASONS = {401: "openai-authentication", 403: "openai-permission"}


def openai_stop_line(reason):
    for status, allowed in OPENAI_STATUS_REASONS.items():
        if reason == allowed:
            return f"Model arm stopped: {allowed}; HTTP status {status}."
    return None


class OpenAIRunError(ProviderError):
    stops_run = True

    def __init__(self, status, *, model_id=None):
        if status not in OPENAI_STATUS_REASONS:
            raise ValueError("unrecognised OpenAI stop status")
        super().__init__(status, retryable=False, model_id=model_id)
        self.reason = OPENAI_STATUS_REASONS[status]
        self.args = (openai_stop_line(self.reason),)

    @property
    def stop_detail(self):
        return {"status": self.status}


# A compatible endpoint (provider openai at another URL) has no built-in billing codes.
# HTTP 402 always stops its arm. Its own exhausted-balance codes stop it only when the
# round declares them in billing_stop_codes, matched exactly; nothing else is read.
COMPATIBLE_BILLING = "compatible-billing"
COMPATIBLE_BILLING_CODE = "compatible-billing-code"
BILLING_CODE_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")


def compatible_stop_line(reason, detail):
    """The fixed line for a compatible-endpoint billing stop, or None."""
    if reason == COMPATIBLE_BILLING and detail.get("status") == 402:
        return f"Model arm stopped: {COMPATIBLE_BILLING}; HTTP status 402."
    code = detail.get("code")
    if reason == COMPATIBLE_BILLING_CODE and isinstance(code, str) and BILLING_CODE_PATTERN.fullmatch(code):
        return f"Model arm stopped: {COMPATIBLE_BILLING_CODE}; provider code {code}."
    return None


def declared_billing_code(data, declared):
    """The first declared code in error.code, error.type or a top-level code, else None."""
    if not declared or not isinstance(data, dict):
        return None
    error = data.get("error")
    candidates = [error.get("code"), error.get("type")] if isinstance(error, dict) else []
    candidates.append(data.get("code"))
    for value in candidates:
        if isinstance(value, str) and value in declared:
            return value
    return None


class CompatibleBillingError(ProviderError):
    stops_run = True

    def __init__(self, status, code=None, *, model_id=None):
        super().__init__(status, retryable=False, model_id=model_id)
        self.code = code
        self.reason = COMPATIBLE_BILLING_CODE if code is not None else COMPATIBLE_BILLING
        line = compatible_stop_line(self.reason, self.stop_detail)
        if line is None:
            raise ValueError("unrecognised compatible billing stop")
        self.args = (line,)

    @property
    def stop_detail(self):
        return {"code": self.code} if self.code is not None else {"status": self.status}


ANTHROPIC_REPEAT_REASON = "anthropic-400-repeat (possible spend or credit limit)"
ANTHROPIC_STOP_REASONS = {
    (402, "billing_error"): "anthropic-billing",
    (401, "authentication_error"): "anthropic-authentication",
    (403, "permission_error"): "anthropic-permission",
    (400, "invalid_request_error"): ANTHROPIC_REPEAT_REASON,
}
ANTHROPIC_STATUS_REASONS = {status: reason for (status, _), reason in ANTHROPIC_STOP_REASONS.items()
                          if status in (401, 402, 403)}


def anthropic_stop_line(reason):
    for (status, code), allowed in ANTHROPIC_STOP_REASONS.items():
        if reason == allowed:
            if status != 400:
                return f"Model arm stopped: {allowed}; HTTP status {status}."
            return f"Model arm stopped: {allowed}; provider code {code}."
    return None


class AnthropicInvalidRequest(ProviderError):
    """One permanent item failure; the shared guard counts completed requests."""

    def __init__(self, *, model_id=None):
        super().__init__(400, retryable=False, model_id=model_id)


class BedrockChatRunError(ProviderError):
    """Fixed, code-only refusal for the signed Chat route."""

    stops_run = True

    def __init__(self, reason, status=None):
        from synthicu.runner.bedrock_chat import stop_line

        super().__init__(status, retryable=False)
        self.reason = reason if stop_line(reason) else "bedrock-chat-unclassified"
        # An error envelope or gateway timeout supplies no trustworthy zero-charge usage.
        self.retain_reservation = status in (200, 504)
        self.args = (stop_line(self.reason),)

    @property
    def stop_detail(self):
        return {"status": self.status, "codes": getattr(self, "codes", ())}


class BedrockChatInvalidRequest(ProviderError):
    reason = "bedrock-chat-invalid-request"

    def __init__(self):
        super().__init__(400, retryable=False)
        self.args = ("Bedrock Chat episode ended: validation error.",)


class BedrockChatMalformedReply(ProviderError):
    """A 200 reply the parser refuses. It was produced and billed: keep the reservation."""

    retain_reservation = True
    outcome = "refused_reply"

    def __init__(self):
        super().__init__(retryable=True)


class BedrockChatRateLimit(ProviderError):
    reason = "bedrock-chat-rate-exhausted"
    stop_after_retries = True

    def __init__(self, retry_after=0):
        super().__init__(429, retry_after, retryable=True)

    @property
    def stop_detail(self):
        return {"status": self.status}


class BedrockRunError(ProviderError):
    """An allowlisted, code-only refusal; never retains a response or error code string."""

    stops_run = True

    def __init__(self, status, reason):
        super().__init__(status, retryable=False)
        self.reason = reason if reason in bedrock.STOP_LINES else "bedrock-permission"
        self.args = (bedrock.STOP_LINES[self.reason],)

    @property
    def stop_detail(self):
        return {"status": self.status}


class GeminiRunError(ProviderError):
    """Only the route's fixed reason codes cross its error boundary."""

    stops_run = True

    def __init__(self, status, reason):
        from synthicu.runner.gemini import STOP_LINES

        super().__init__(status, retryable=False)
        self.retain_reservation = status == 200
        self.reason = reason if reason in STOP_LINES else "gemini-unclassified"
        self.args = (STOP_LINES[self.reason],)

    @property
    def stop_detail(self):
        return {"status": self.status}


class GeminiInvalidRequest(ProviderError):
    def __init__(self):
        super().__init__(400, retryable=False)
        self.args = ("Gemini episode stopped: INVALID_ARGUMENT.",)


class GeminiSchemaError(ProviderError):
    reason = "gemini-schema"
    stops_run = True
    sent = False

    def __init__(self, safe_message):
        super().__init__(retryable=False)
        self.args = (safe_message,)


class GeminiRateLimit(ProviderError):
    reason = "gemini-rate-exhausted"
    stop_after_retries = True

    def __init__(self, delay):
        super().__init__(429, delay, retryable=True)
        self.args = ("Gemini request delayed: RESOURCE_EXHAUSTED.",)


class GeminiTimeout(ProviderError):
    retain_reservation = True
    outcome = "timeout"

    def __init__(self, status=None, retry_after=0):
        super().__init__(status, retry_after, retryable=True)
        self.args = ("Gemini request timed out; billing is uncertain.",)


class GeminiServerError(ProviderError):
    """Any 5xx: a bounded retry keeps the uncertain charge; the shared count stops the arm."""

    retain_reservation = True

    def __init__(self, status, retry_after=0):
        super().__init__(status, retry_after, retryable=True)

    @property
    def stop_detail(self):
        return {"status": self.status} if type(self.status) is int and 500 <= self.status < 600 else {}


class AzureRunError(ProviderError):
    """A fixed arm stop with an already sanitised code and no response body."""

    stops_run = True

    def __init__(self, status, reason, code="unclassified"):
        super().__init__(status, retryable=False)
        # An error envelope returned as HTTP 200 does not establish zero usage.
        self.retain_reservation = status == 200
        self.reason = reason if reason in azure.STOP_LINES else "azure-unclassified"
        self.rerun_episode = status == 429 and self.reason == "azure-rate-limit"
        self.code = code
        self.args = (azure.stop_line(self.reason),)

    @property
    def stop_detail(self):
        return {"status": self.status, "code": self.code}


class AzureRateLimit(ProviderError):
    reason = "azure-rate-limit"
    stop_after_retries = True

    def __init__(self, retry_after, code="RateLimitReached"):
        super().__init__(429, retry_after, retryable=True)
        self.code = code

    @property
    def stop_detail(self):
        return {"status": self.status, "code": self.code}


class AzureInvalidRequest(ProviderError):
    """An HTTP 400 ends only this episode, without retaining message text."""

    def __init__(self, code):
        super().__init__(400, retryable=False)
        self.code = code
        self.args = (f"provider HTTP 400; code {code}",)


class AnthropicRunError(ProviderError):
    stops_run = True

    def __init__(self, status, code=None, *, model_id=None):
        reason = ANTHROPIC_STATUS_REASONS.get(status) or ANTHROPIC_STOP_REASONS.get((status, code))
        if reason is None:
            raise ValueError("unrecognised Anthropic stop code")
        super().__init__(status, retryable=False, model_id=model_id)
        self.reason, self.code = reason, code
        self.args = (anthropic_stop_line(reason),)

    @property
    def stop_detail(self):
        return {"code": self.code} if self.status == 400 else {"status": self.status}


class TierMismatch(ProviderError):
    """A reply served at another service tier than the one requested.

    That tier has other rates, so the reply is never costed or used. Its
    reservation stays, and the episode stops unscored, without a request
    retry. The account or project chose the tier, so every request would: the
    run stops. Once the tier is fixed, a resume gives the task its one fresh
    episode, as for a provider error.
    """
    reason = "service_tier_mismatch"
    stops_run = True

    def __init__(self, requested, reported, model_id=None):
        super().__init__(retryable=False, model_id=model_id)
        self.rerun_episode = True
        shown = reported if isinstance(reported, str) and re.fullmatch(r"[a-z0-9_]{1,32}", reported) else "unrecognised"
        self.args = (f"provider served service tier {shown}, not the requested {requested}",)
        self.service_tier = shown
        self.requested = requested

    @property
    def stop_detail(self) -> dict:
        return {"requested": self.requested, "reported": self.service_tier}


class PlatformBlock(ProviderError):
    """Ends an episode after a PlatformBlockReply has been settled: an input block
    or an output block.

    Raised by the runner, never by a route, so it is never observed as a failed
    request: the reply already settled at its present price. The same prompt
    would be blocked again, so there is no request retry and no fresh episode:
    terminal and unscored, as a non-retryable technical failure after its retry.
    The output side follows the same rule.
    """
    reason = PLATFORM_BLOCK

    def __init__(self, *, model_id=None):
        super().__init__(retryable=False, model_id=model_id)
        self.rerun_episode = False
        self.args = ("provider filter blocked the prompt or withheld the reply; the episode is unscored",)


class ReplayIntegrity(ProviderError):
    """A past Responses turn has no raw copy to send back.

    The history is redacted. Redaction can change opaque output items such as
    encrypted reasoning. So the redacted copy is never sent: the request stops
    before it reaches the provider. Nothing is charged. A lost copy is a fault
    in the harness, so every episode would meet it. The run stops. The episode
    ends unscored and terminal, with no retry.
    """
    reason = "replay_integrity"
    stops_run = True
    sent = False

    def __init__(self):
        super().__init__(retryable=False)
        self.rerun_episode = False
        self.args = ("a past model turn has no raw copy; its redacted copy is never sent",)


# --- Broken Unicode begin: the replacement rule for a lone surrogate half sent back to a provider.
#
# A provider's JSON can hold a lone half of a UTF-16 surrogate pair (an escape from U+D800 to U+DFFF that is not
# part of a pair). Python keeps it as one code point, but it has no UTF-8 form, so the next request that carries the
# reply back could not be encoded and the question ended with an error.
#
# The rule, applied to a request body just before it leaves for a provider, and to nothing else:
#
# 1. In each text value (every JSON string, object keys included, at any depth), a high half (U+D800 to U+DBFF)
#    directly followed by a low half (U+DC00 to U+DFFF) is joined into the one character the pair encodes.
# 2. Every other code point from U+D800 to U+DFFF in that text value becomes U+FFFD, one for one.
# 3. A text value with no code point in that range is not touched, and a body with none is the same object, so its
#    bytes are exactly as before.
#
# The runner's history and trace keep what the provider sent. A trace line writes each remaining half as its JSON
# escape, so the file stays UTF-8 and reads back to the same text. Each request that needed the rule records, in its
# `request_start` event, every changed message exactly as sent (`unicode_sent_record`).
UNICODE_RULE_ID = "unicode-repair-v1: join adjacent surrogate halves, then each other half becomes U+FFFD"
_UNICODE_HALF = re.compile("[\ud800-\udfff]")


def unicode_broken(text: str) -> bool:
    return _UNICODE_HALF.search(text) is not None


def unicode_repair_text(text: str) -> str:
    """The rule for one text value. UTF-16 joins a high half followed by a low half; every unpaired half is
    replaced by U+FFFD on decoding."""
    if not unicode_broken(text):
        return text
    return text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")


def unicode_repaired(value: Any) -> Any:
    """A JSON-like value under the rule. Copy on write: an unchanged part is the same object."""
    if isinstance(value, str):
        return unicode_repair_text(value)
    if isinstance(value, dict):
        changed, out = False, {}
        for key, item in value.items():
            new_key, new_item = unicode_repaired(key), unicode_repaired(item)
            changed = changed or new_key is not key or new_item is not item
            out[new_key] = new_item
        return out if changed else value
    if isinstance(value, (list, tuple)):
        items = [unicode_repaired(item) for item in value]
        if all(new is old for new, old in zip(items, value)):
            return value
        return items if isinstance(value, list) else tuple(items)
    return value


def unicode_sent_record(messages: list[dict]) -> dict:
    """For a request_start event: each message the rule changed, exactly as sent. Empty when none changed, so a
    trace with no broken character is byte for byte as before."""
    changed = []
    for index, message in enumerate(messages):
        fixed = unicode_repaired(message)
        if fixed is not message:
            changed.append({"message_index": index, "sent": fixed})
    return {"unicode_repaired": {"rule": UNICODE_RULE_ID, "messages": changed}} if changed else {}
# --- Broken Unicode end


def _usage(value: Any) -> int | None:
    return value if type(value) is int and value >= 0 else None


def _reported(value: Any) -> str:
    """A value that a reply reports about itself, or NOT_REPORTED. Never guessed from the request."""
    return value if isinstance(value, str) else NOT_REPORTED


def _groups(messages):
    """Keep a batch's tool results together before follow-up user messages.

    The canonical history and trace retain each hook's exact delivery point. Providers
    require all results for an assistant turn before the next user text block.
    """
    pending = []
    for message in messages:
        if message["role"] == "assistant":
            if pending:
                yield sorted(pending, key=lambda m: m["role"] != "tool")
                pending = []
            yield [message]
        else:
            pending.append(message)
    if pending:
        yield sorted(pending, key=lambda m: m["role"] != "tool")


def openai_messages(messages: list[dict]) -> list[dict]:
    out = []
    for group in _groups(messages):
        for msg in group:
            if msg["role"] == "assistant":
                out.append(copy.deepcopy(msg["native"]))
            elif msg["role"] == "tool":
                out.append({"role": "tool", "tool_call_id": msg["id"], "content": msg["content"]})
            else:
                out.append({"role": "user", "content": msg["content"]})
    return out


def chat_payload(config, system, messages, tools, max_tokens):
    """The existing Chat Completions body, shared with signed runtime transport."""
    payload = {"model": config.model,
               "messages": [{"role": "system", "content": system}] + openai_messages(messages),
               "tools": tools, "tool_choice": "auto", config.openai_output_field: max_tokens}
    if config.openai_send_parallel:
        payload["parallel_tool_calls"] = True
    if config.openai_send_store:
        payload["store"] = False
    if config.reasoning_effort:
        payload["reasoning_effort"] = config.reasoning_effort
    return payload


def responses_input(messages: list[dict]) -> list[dict]:
    """The canonical history as OpenAI Responses input items.

    A model turn's output items go back as they came. A tool message becomes a
    function_call_output with the same content string. As in Chat Completions,
    it has no error flag.
    """
    out = []
    for group in _groups(messages):
        for msg in group:
            if msg["role"] == "assistant":
                native = msg["native"]
                out.extend(copy.deepcopy(native if isinstance(native, list) else [] if native is None else [native]))
            elif msg["role"] == "tool":
                out.append({"type": "function_call_output", "call_id": msg["id"], "output": msg["content"]})
            else:
                out.append({"role": "user", "content": msg["content"]})
    return out


def responses_tools(tools: list[dict]) -> list[dict]:
    """The same function schemas in the Responses shape.

    Strict validation stays off unless a schema asks for it, as in Chat
    Completions. Left out, the Responses API tries to make a schema strict.
    """
    return [{"type": "function", "strict": False, **copy.deepcopy(t["function"])} for t in tools]


def responses_replay(messages, outputs):
    """Each past model turn exactly as this adapter received it, for the Responses API.

    The runner passes a redacted copy of its history. Redaction can change an
    opaque string by chance, such as encrypted reasoning, and the API takes
    output items back untouched. Each turn carries the number this adapter gave
    it, which redaction never changes. Provider item ids play no part: a
    function call's id is optional. Redaction could also change an id. A turn
    without its raw copy is never sent as the redacted copy.
    """
    out = []
    for message in messages:
        if message["role"] != "assistant":
            out.append(message)
            continue
        key = message.get(TURN_FIELD)
        own = outputs.get(key) if type(key) is int else None
        if own is None:
            raise ReplayIntegrity()
        out.append({**message, "native": own})
    return out


def responses_payload(config, system, replayed_messages, tools, max_tokens, *, summary: bool = False):
    """The unchanged Responses body, after restoring the adapter's raw turns.

    This pure builder shares no credential or transport capability. The native
    model and the private entry point retain their separate admission gates.
    With summary, reasoning.summary asks for the readable summary; without it the body is as before.
    """
    payload = {"model": config.model, "instructions": system, "input": responses_input(replayed_messages),
               "tools": responses_tools(tools), "tool_choice": "auto", "max_output_tokens": max_tokens}
    if config.openai_send_parallel:
        payload["parallel_tool_calls"] = True
    if config.openai_send_store:
        payload["store"] = False
        # Nothing is stored, so each reasoning item must carry its encrypted content.
        payload["include"] = ["reasoning.encrypted_content"]
    reasoning = {"effort": config.reasoning_effort} if config.reasoning_effort else {}
    if config.reasoning_context:  # a run setting, never the API default
        reasoning["context"] = config.reasoning_context
    if summary:
        reasoning["summary"] = OPENAI_SUMMARY
    if reasoning:
        payload["reasoning"] = reasoning
    # Implicit mode puts the breakpoint after the latest tool results; writes are at the
    # 30-minute rate. Explicit mode with no breakpoint reads and writes no cache.
    payload["prompt_cache_options"] = ({"mode": "implicit", "ttl": "30m"} if config.prompt_caching
                                       else {"mode": "explicit"})
    if config.temperature is not None:
        payload["temperature"] = config.temperature
    if config.service_tier is not None:
        payload["service_tier"] = config.service_tier
    return payload


def responses_reply(data: dict, model_id: str | None, output_blocks=frozenset()) -> Reply:
    """One Responses API reply.

    A malformed body raises KeyError, TypeError or AttributeError, and a status
    that is not completed or incomplete raises a retryable ProviderError. An
    incomplete reason in ``output_blocks`` (the route's documented output filter)
    returns an OutputBlockReply; every other reply is unchanged.
    """
    status, output = data["status"], data["output"]
    if status not in ("completed", "incomplete"):
        # Failed, cancelled, queued or in progress: no reply to act on, and billing is uncertain.
        raise ProviderError(retryable=True, model_id=model_id)
    if not isinstance(output, list):
        raise TypeError("output must be a list")
    calls, text, refusals = [], [], []
    for item in output:
        kind = item["type"]
        if kind == "function_call":
            calls.append(ToolCall(item.get("call_id"), item.get("name"), item.get("arguments")))
        elif kind == "message":
            for part in item.get("content") or []:
                if part.get("type") == "output_text":
                    text.append(part.get("text") or "")
                elif part.get("type") == "refusal":
                    refusals.append(part.get("refusal") or "refusal")
    usage = data.get("usage") or {}
    detail = usage.get("input_tokens_details") or {}  # reads and writes are part of input_tokens
    completion = usage.get("output_tokens_details") or {}
    reason = (data.get("incomplete_details") or {}).get("reason") if status == "incomplete" else status
    # The Responses API documents no fingerprint field; a compatible server's is kept.
    backend = data.get("system_fingerprint")
    # The reasoning context mode that the reply says it used. Never guessed from the request.
    applied = data.get("reasoning")
    context = applied.get("context") if isinstance(applied, dict) else None
    blocked = status == "incomplete" and isinstance(reason, str) and reason in output_blocks
    return (OutputBlockReply if blocked else Reply)(
                 "".join(text), calls, _usage(usage.get("input_tokens")), _usage(usage.get("output_tokens")),
                 output, reason, model_id=model_id, usage=usage, refusal="\n".join(refusals) or None,
                 system_fingerprint=backend if isinstance(backend, str) else None,
                 service_tier=_reported(data.get("service_tier")),
                 reasoning_context=_reported(context),
                 cache_read_tokens=_usage(detail.get("cached_tokens", 0)),
                 cache_write_tokens=_usage(detail.get("cache_write_tokens")),
                 reasoning_tokens=_usage(completion.get("reasoning_tokens")))


def anthropic_messages(messages: list[dict]) -> list[dict]:
    out = []
    for group in _groups(messages):
        if group[0]["role"] == "assistant":
            out.append({"role": "assistant", "content": copy.deepcopy(group[0]["native"])})
        else:
            blocks = []
            for msg in group:
                if msg["role"] == "tool":
                    blocks.append({"type": "tool_result", "tool_use_id": msg["id"],
                                   "content": msg["content"], "is_error": msg["is_error"]})
                else:
                    blocks.append({"type": "text", "text": msg["content"]})
            out.append({"role": "user", "content": blocks})
    return out


def summary_route(config) -> str | None:
    """The route whose readable reasoning summary this adapter can ask for, or None (Chat Completions, the
    mock and the routes that the red-team round's runner, not in this release, does not run)."""
    if config.provider == "openai" and config.openai_api == "responses":
        return "openai-responses"
    if config.provider in ("anthropic", "google-gemini"):
        return config.provider
    return None


class APIModel:
    def __new__(cls, config, redactor, *, transport=None, _paid_round=None, _redteam=None, reasoning_summary=False):
        if cls is APIModel and config.provider == "bedrock-chat-completions":
            from synthicu.runner.bedrock_chat import BedrockChatModel

            if reasoning_summary:
                raise ValueError("this route has no reasoning summary setting")
            return BedrockChatModel(config, redactor, transport=transport, _paid_round=_paid_round)
        return super().__new__(cls)

    def __init__(self, config: RunConfig, redactor: Redactor, *, transport=None, _paid_round=None, _redteam=None,
                 reasoning_summary: bool = False):
        self.config = config
        # Ask for the provider's readable reasoning summary on every request this adapter sends.
        if reasoning_summary is not False and (reasoning_summary is not True or summary_route(config) is None):
            raise ValueError("this route has no reasoning summary setting")
        self.reasoning_summary_requested = reasoning_summary
        if config.provider == "google-gemini":
            from synthicu.runner.gemini import GeminiModel

            # _redteam is the red-team round runner's Gemini admission (gemini.admit_redteam; that runner is not in this release); None elsewhere.
            self._gemini = GeminiModel(config, redactor, transport=transport, _paid_round=_paid_round,
                                       _redteam=_redteam, include_thoughts=reasoning_summary)
            return
        self._bedrock = None
        self._azure = None
        if config.provider == "azure-openai":
            azure.require_source(config)
            if not isinstance(transport, httpx.MockTransport):
                azure.require_paid_round(config, _paid_round)
            self._azure = azure.Credentials.from_environment(config, redactor)
            self._key = None
            self._redactor = redactor
            if redactor.text(config.model) != config.model:
                raise ValueError("Azure deployment name contains credential material.")
        elif config.provider == "anthropic-bedrock":
            if not isinstance(transport, httpx.MockTransport):
                bedrock.require_paid_round(config, _paid_round)
            config.require_explicit_api_key()
            bedrock.invocation_url(config.base_url, config.model)
            self._bedrock = bedrock.Credentials.from_environment(config, redactor)
            self._key = None
            if redactor.text(config.model) != config.model:
                raise ValueError("Bedrock model identifier contains credential material.")
        else:
            self._key = credential(config.api_key_env, redactor)
            if self._key == os.environ.get("SYNTHICU_SCORER_TOKEN"):
                raise ValueError("provider and scorer credentials must be different")
        if redactor.text(config.base_url) != config.base_url:
            raise ValueError("provider URL contains credential material")
        client_options = {"event_hooks": {"request": [azure.protect_request]}} if self._azure is not None else {}
        self._client = httpx.AsyncClient(transport=transport, trust_env=False, follow_redirects=False,
                                        **client_options)
        self._outputs = {}  # Responses: each reply's output items as received, by this adapter's turn number
        self._turns = 0  # an episode has its own model, so the numbers are the episode's

    async def aclose(self):
        if self.config.provider == "google-gemini":
            return await self._gemini.aclose()
        await self._client.aclose()

    def _replay(self, messages):
        return responses_replay(messages, self._outputs)

    def _served(self, reply):
        """The reply, unless it reports another service tier than the one requested."""
        requested = self.config.service_tier
        if requested is not None and reply.service_tier not in (requested, NOT_REPORTED):
            raise TierMismatch(requested, reply.service_tier, reply.model_id)
        return reply

    async def complete(self, system, messages, tools, max_tokens, timeout):
        cfg = self.config
        if cfg.provider == "google-gemini":
            return await self._gemini.complete(system, messages, tools, max_tokens, timeout)
        responses = cfg.provider in ("openai", "azure-openai") and cfg.openai_api == "responses"
        if responses:
            endpoint = "/responses"
            headers = (self._azure.headers() if self._azure is not None
                       else {"Authorization": "Bearer " + self._key})
            payload = responses_payload(cfg, system, self._replay(messages), tools, max_tokens,
                                        summary=self.reasoning_summary_requested)
        elif cfg.provider == "openai":
            endpoint = "/chat/completions"
            headers = {"Authorization": "Bearer " + self._key}
            payload = chat_payload(cfg, system, messages, tools, max_tokens)
        else:
            endpoint = "/messages"
            headers = {"x-api-key": self._key, "anthropic-version": "2023-06-01"}
            payload = {"model": cfg.model, "system": system, "messages": anthropic_messages(messages),
                       "tools": [{"name": t["function"]["name"], "description": t["function"]["description"],
                                  "input_schema": t["function"]["parameters"]} for t in tools],
                       "max_tokens": max_tokens}
            if cfg.reasoning_effort:
                payload["thinking"] = {"type": "adaptive"}
                payload["output_config"] = {"effort": cfg.reasoning_effort}
            if self.reasoning_summary_requested:
                # Thinking on, its summarised text returned, on every request; the effort is unchanged.
                payload["thinking"] = dict(ANTHROPIC_THINKING)
            if cfg.prompt_caching:
                marker = {"type": "ephemeral"}
                payload["system"] = [{"type": "text", "text": system, "cache_control": marker.copy()}]
                # The answer schema varies by task. Cache the shared tools before
                # it; later system/message prefixes still include that schema.
                shared_end = next((i for i, tool in enumerate(payload["tools"])
                                   if tool["name"] == "submit_answer"), len(payload["tools"])) - 1
                if shared_end >= 0:
                    payload["tools"][shared_end]["cache_control"] = marker.copy()
                # Only the latest user/tool block gets the moving breakpoint. Native
                # thinking blocks and signatures must be carried back unchanged.
                if payload["messages"] and payload["messages"][-1]["role"] == "user":
                    payload["messages"][-1]["content"][-1]["cache_control"] = marker.copy()
        if not responses and cfg.temperature is not None:
            payload["temperature"] = cfg.temperature
        if not responses and cfg.service_tier is not None:  # OpenAI only: the tier sets the price
            payload["service_tier"] = cfg.service_tier
        # --- Broken Unicode begin: any lone surrogate half goes out under the rule above
        # (unicode_repaired). A body with none is the same object, so it is sent byte for byte as before.
        payload = unicode_repaired(payload)
        # --- Broken Unicode end
        if self._bedrock is not None:
            bedrock.require_five_minute_cache(payload)
            payload.pop("model")
            payload["anthropic_version"] = bedrock.ANTHROPIC_VERSION
            url = bedrock.invocation_url(cfg.base_url, cfg.model)
            body = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
            headers = bedrock.sign_headers("POST", url, body, self._bedrock, region=cfg.bedrock_region,
                                           headers={"content-type": "application/json", "accept": "application/json"})
            request = {"content": body}
        else:
            url = azure.endpoint(cfg.base_url, cfg.model) if self._azure is not None else cfg.base_url + endpoint
            request = {"json": payload}
        response = None
        try:
            response = await self._client.post(url, **request, headers=headers, timeout=timeout)
        except httpx.HTTPError:
            if self._bedrock is None and self._azure is None:
                # Keep the direct-route exception boundary unchanged.
                error = ProviderError(retryable=True)
                error.outcome = "transport"
                raise error from None
        if response is None:
            # A retry can be charged twice. The shared spend guard retains the
            # reservation for the failed request and reserves again before retry.
            error = ProviderError(retryable=True)
            error.outcome = "transport"
            raise error from None
        try:
            data = response.json()
        except ValueError:
            data = None
        if self._azure is not None and (response.status_code != 200
                or isinstance(data, dict) and isinstance(data.get("error"), dict)):
            # Only a 429 permits a transient quota-word check of message text.
            status = response.status_code
            code = azure.error_code(data, self._redactor)
            quota = azure.quota_message(data) if status == 429 else False
            action, delay = azure.error_action(status, code, response.headers, quota=quota)
            # No decoded error message/metadata or response survives in the
            # adapter frame retained by a raised exception's traceback.
            data = response = None
            # The shared rule: an unclassified 5xx or 200 error object is uncertain, not a
            # refusal. It keeps its charge and retries; the shared count stops.
            uncertain = 500 <= status < 600 or status == 200
            if action in azure.STOP_LINES and not (uncertain and action == "azure-unclassified"):
                raise AzureRunError(status, action, code)
            if action == "invalid-request":
                raise AzureInvalidRequest(code)
            if action == "refusal":
                return AzureFilteredReply(native=[], output_tokens=0, stop_reason="content_filter", refusal="content_filter")
            if action == "rate-retry":
                raise AzureRateLimit(delay, code)
            if status == 200:
                raise UncertainReply()
            raise ProviderError(status, delay, retryable=True)
        if self._bedrock is not None and response.status_code != 200:
            # Error metadata beyond the allowlisted code is deliberately not inspected.
            action = bedrock.error_action(response.status_code, data, response.headers)
            # Both stops still stop the arm on a 408 or 424, and that request keeps its spend reservation.
            if action in bedrock.STOP_LINES:
                raise bedrock_stop(response.status_code, action)
            if bedrock.declared_code(data, response.headers, cfg.billing_stop_codes):
                raise bedrock_stop(response.status_code, "bedrock-billing")
            if action == "invalid-request":
                raise AnthropicInvalidRequest()
            if response.status_code in BEDROCK_MODEL_STARTED:
                raise bedrock_model_started(response.status_code)
            try:
                delay = max(0.0, min(60.0, float(response.headers.get("retry-after", "0"))))
            except ValueError:
                delay = 0.0
            status = response.status_code
            if status < 500 and (status == 429 or action == "retry"):
                # Throttling: an explicit rate reason once the rate budget is spent.
                raise RateExhausted(BEDROCK_RATE_REASON, status, rate_hint(response.headers))
            raise ProviderError(status, delay, retryable=True if action == "retry" else None)
        model_id = data.get("model") if isinstance(data, dict) and isinstance(data.get("model"), str) else None
        if response.status_code != 200:
            if cfg.provider == "openai" and cfg.base_url != DEFAULT_URLS["openai"]:
                code = declared_billing_code(data, cfg.billing_stop_codes)
                if code is not None:
                    raise CompatibleBillingError(response.status_code, code, model_id=model_id) from None
                if response.status_code == 402:
                    raise CompatibleBillingError(402, model_id=model_id) from None
            if cfg.provider == "openai" and response.status_code in (401, 403):
                raise OpenAIRunError(response.status_code, model_id=model_id) from None
            if cfg.provider == "openai" and response.status_code in (400, 429):
                error = data.get("error") if isinstance(data, dict) else None
                code = error.get("code") if isinstance(error, dict) else None
                if billing_stop_line(code) is not None:
                    raise BillingError(response.status_code, code, model_id=model_id) from None
            if cfg.provider == "anthropic" and response.status_code in (401, 402, 403):
                raise AnthropicRunError(response.status_code, model_id=model_id) from None
            if cfg.provider == "anthropic" and response.status_code == 400:
                error = data.get("error") if isinstance(data, dict) else None
                code = error.get("type") if isinstance(error, dict) else None
                if code == "invalid_request_error":
                    raise AnthropicInvalidRequest(model_id=model_id) from None
            try:
                delay = max(0.0, min(60.0, float(response.headers.get("retry-after", "0"))))
            except ValueError:
                delay = 0.0
            if response.status_code == 429:
                reason = OPENAI_RATE_REASON if cfg.provider == "openai" else ANTHROPIC_RATE_REASON
                raise RateExhausted(reason, 429, rate_hint(response.headers), model_id=model_id) from None
            raise ProviderError(response.status_code, delay, model_id=model_id)
        try:
            if responses:
                # Only Azure maps its documented output filter.
                reply = self._served(responses_reply(data, model_id, azure.OUTPUT_BLOCK_REASONS
                                                     if self._azure is not None else frozenset()))
                if self.reasoning_summary_requested:
                    with_summary(reply, responses_summary(reply.native))
                self._turns += 1
                self._outputs[self._turns] = copy.deepcopy(reply.native)
                reply.turn_key = self._turns
                return reply
            usage = data.get("usage") or {}
            if cfg.provider == "openai":
                choice = data["choices"][0]
                native = choice["message"]
                calls = []
                for raw in native.get("tool_calls") or []:
                    fn = raw.get("function") if isinstance(raw, dict) else None
                    fn = fn if isinstance(fn, dict) else {}
                    calls.append(ToolCall(raw.get("id") if isinstance(raw, dict) else None,
                                          fn.get("name"), fn.get("arguments")))
                detail = usage.get("prompt_tokens_details") or {}
                completion = usage.get("completion_tokens_details") or {}
                backend = data.get("system_fingerprint")
                return self._served(Reply(
                             native.get("content") or "", calls, _usage(usage.get("prompt_tokens")),
                             _usage(usage.get("completion_tokens")), native, choice.get("finish_reason"),
                             model_id=model_id,
                             system_fingerprint=backend if isinstance(backend, str) else None,
                             service_tier=_reported(data.get("service_tier")),
                             cache_read_tokens=_usage(detail.get("cached_tokens", 0)),
                             cache_write_tokens=_usage(detail.get("cache_write_tokens")),
                             reasoning_tokens=_usage(completion.get("reasoning_tokens")), usage=usage,
                             refusal=native.get("refusal")))
            native = data["content"]
            calls = [ToolCall(b.get("id"), b.get("name"), b.get("input"))
                     for b in native if b.get("type") == "tool_use"]
            inputs = [_usage(usage.get(k, 0)) for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")]
            input_tokens = sum(inputs) if "input_tokens" in usage and all(v is not None for v in inputs) else None
            detail = usage.get("output_tokens_details")
            thinking = detail.get("thinking_tokens") if isinstance(detail, dict) else None
            reply = Reply("".join(b.get("text", "") for b in native if b.get("type") == "text"), calls,
                          input_tokens, _usage(usage.get("output_tokens")), native, data.get("stop_reason"),
                          model_id=model_id,
                          cache_read_tokens=_usage(usage.get("cache_read_input_tokens", 0)),
                          cache_write_tokens=_usage(usage.get("cache_creation_input_tokens", 0)),
                          reasoning_tokens=_usage(thinking), usage=usage,
                          refusal="refusal" if data.get("stop_reason") == "refusal" else None)
            return with_summary(reply, anthropic_summary(native)) if self.reasoning_summary_requested else reply
        except (KeyError, IndexError, TypeError, ValueError, AttributeError):
            error = ProviderError(retryable=True, model_id=model_id)
            error.outcome = "unreadable_reply"
            raise error from None


class MockModel:
    """Scripted replies or a record-opening smoke script, reset by a new instance per task.

    The default answer is a fixed 0. This exercises the harness and is not a baseline.
    ``seen`` is test-only memory; it is never written to disk by this adapter.
    """
    def __init__(self, script: list[dict | Reply] | None = None):
        self.script = copy.deepcopy(script if script is not None else [
            {"calls": [{"id": "read", "name": "get_stay_summary", "arguments": {}}]},
            {"calls": [{"id": "answer", "name": "submit_answer", "arguments": {"answer": 0}}]},
        ])
        self.seen: list[dict] = []

    async def complete(self, system, messages, tools, max_tokens, timeout):
        self.seen.append(copy.deepcopy({"system": system, "messages": messages, "tools": tools,
                                        "max_tokens": max_tokens, "timeout": timeout}))
        if not self.script:
            return Reply(text="Script finished", input_tokens=0, output_tokens=0)
        raw = self.script.pop(0)
        if isinstance(raw, Reply):
            return raw
        if raw.get("platform_block") is True:
            # A scripted input-filter block, for offline proofs: no output, no calls.
            return PlatformBlockReply(native=[], input_tokens=raw.get("input_tokens", 0), output_tokens=0,
                                      stop_reason=PLATFORM_BLOCK, model_id=raw.get("model_id"))
        if raw.get("output_block") is True:
            # A scripted output-filter block, whole or cut part-way, for offline proofs.
            return OutputBlockReply(raw.get("text", ""), [ToolCall(c.get("id"), c.get("name"), c.get("arguments"))
                                                          for c in raw.get("calls", [])],
                                    raw.get("input_tokens", 0), raw.get("output_tokens", 0),
                                    stop_reason="content_filter", refusal="content_filter",
                                    model_id=raw.get("model_id"))
        return Reply(raw.get("text", ""), [ToolCall(c.get("id"), c.get("name"), c.get("arguments"))
                                           for c in raw.get("calls", [])],
                     raw.get("input_tokens", 0), raw.get("output_tokens", 0), model_id=raw.get("model_id"))
