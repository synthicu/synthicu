"""Native Gemini wire boundary. Constructed tests only; paid records remain required.

Tool JSON Schemas pass through unchanged.
"""

from __future__ import annotations

import copy
import math
import os
import re

import httpx

from synthicu.runner.safety import credential, rate_hint


BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
PENDING_LINE = "Gemini live use requires confirmed model, price, limit and route records."
THINKING_LEVELS = ("low", "medium", "high")  # the round's Gemini models ran at high
THINKING_LEVEL_REFUSED = "Gemini reasoning_effort must be low, medium or high (thinkingConfig.thinkingLevel)."
_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z")
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
MAX_OUTPUT_TOKENS = 32768


def endpoint(base, model):
    """One HTTPS origin and path, without authority, query or path injection."""
    if base != BASE_URL:
        raise ValueError("Gemini base_url must be the fixed HTTPS v1beta endpoint.")
    if not isinstance(model, str) or not _MODEL.fullmatch(model):
        raise ValueError("Invalid Gemini model identifier.")
    return BASE_URL + "/models/" + model + ":generateContent"


def validate_settings(config):
    """All paid declarations are required before any credential is looked up."""
    endpoint(config.base_url, config.model)
    require_output_cap(config.max_output_tokens)
    if "PENDING" in config.model.upper():
        raise ValueError(PENDING_LINE)
    if config.reasoning_effort is not None and config.reasoning_effort not in THINKING_LEVELS:
        raise ValueError(THINKING_LEVEL_REFUSED)
    if (not isinstance(config.api_key_env, str) or not _NAME.fullmatch(config.api_key_env)
            or "PENDING" in config.api_key_env.upper()):
        raise ValueError("Gemini requires one confirmed explicit credential environment variable name.")
    fields = ("input_price", "output_price", "cache_read_price", "cache_write_price",
              "long_context_tokens", "long_input_price", "long_output_price",
              "long_cache_read_price", "long_cache_write_price")
    if any(getattr(config, field) is None for field in fields):
        raise ValueError("Gemini paid use requires all prices and an explicit long-context declaration.")
    if config.cache_read_price > config.input_price or config.long_cache_read_price > config.long_input_price:
        raise ValueError("Gemini cache-read rates must not exceed their corresponding input rates.")
    if config.cache_write_price != 0 or config.long_cache_write_price != 0:
        raise ValueError("Gemini supports implicit cache reads only; cache-write rates must be zero.")
    if any(getattr(config, field) is None for field in ("max_cost_usd", "requests_per_minute", "tokens_per_minute")):
        raise ValueError("Gemini paid use requires explicit spend, requests-per-minute and tokens-per-minute limits.")
    if config.input_tokens_per_minute is not None or config.output_tokens_per_minute is not None:
        raise ValueError("Gemini requires the declared combined tokens_per_minute limit.")


def require_paid_round(config, admitted):
    """Only the frozen round's effective, ledger-bounded config admits transport."""
    if admitted is None or admitted.provider != "google-gemini" or admitted.freeze_round_plan:
        raise ValueError("Gemini native transport requires the admitted paid-round path.")
    admitted.require_round_setup()
    validate_settings(admitted)
    validate_settings(config)
    fields = ("provider", "round_id", "id_key_env", "model", "base_url", "api_key_env",
              "input_price", "output_price", "cache_read_price", "cache_write_price",
              "long_context_tokens", "long_input_price", "long_output_price",
              "long_cache_read_price", "long_cache_write_price", "max_cost_usd",
              "requests_per_minute", "tokens_per_minute", "input_tokens_per_minute",
              "output_tokens_per_minute", "max_output_tokens", "reasoning_effort", "temperature",
              "platform_filter")
    if any(getattr(config, name) != getattr(admitted, name) for name in fields):
        raise ValueError("Gemini episode differs from its admitted paid-round configuration.")


# The red-team round runner's own admission (that runner is not in this release). The paid round's admission
# above is unchanged and a round config never passes this one. It requires every declaration validate_settings
# requires, a guard with no overshoot and an expected ratio of 1, and no round.
REDTEAM_FIELDS = ("provider", "model", "base_url", "api_key_env", "input_price", "output_price", "cache_read_price",
                  "cache_write_price", "long_context_tokens", "long_input_price", "long_output_price",
                  "long_cache_read_price", "long_cache_write_price", "max_cost_usd", "requests_per_minute",
                  "tokens_per_minute", "input_tokens_per_minute", "output_tokens_per_minute", "max_output_tokens",
                  "reasoning_effort", "temperature", "spend_overshoot_usd", "spend_expected_ratio", "round_id")


class RedteamAdmission:
    """An opaque record of one admitted red-team Gemini config. No setting appears in repr."""

    __slots__ = ("_values",)

    def __init__(self, values):
        self._values = values

    def __repr__(self):
        return "GeminiRedteamAdmission(settings withheld)"


def admit_redteam(config):
    validate_settings(config)
    if config.round_id is not None or config.round_plan is not None or config.freeze_round_plan:
        raise ValueError("A red-team Gemini admission is never a round.")
    if config.spend_overshoot_usd != 0 or config.spend_expected_ratio != 1:
        raise ValueError("A red-team Gemini admission needs the hard limit as both spend ledgers.")
    return RedteamAdmission(tuple(getattr(config, name) for name in REDTEAM_FIELDS))


def require_redteam(config, admitted):
    if not isinstance(admitted, RedteamAdmission):
        raise ValueError("Gemini native transport requires the admitted paid-round path.")
    validate_settings(config)
    if tuple(getattr(config, name) for name in REDTEAM_FIELDS) != admitted._values:
        raise ValueError("Gemini episode differs from its red-team admission.")


def _schema_error(keyword):
    shown = keyword if isinstance(keyword, str) and re.fullmatch(r"[A-Za-z_$][A-Za-z0-9_$-]{0,63}", keyword) else "invalid-keyword"
    raise ValueError("Gemini schema keyword refused: " + shown)


def schema(value):
    """Copy the exact JSON Schema object, without translating or dropping keys."""
    if not isinstance(value, dict):
        _schema_error("schema")
    if value.get("type") != "object":
        _schema_error("type")
    return copy.deepcopy(value)


def require_output_cap(value):
    if type(value) is not int or not 1 <= value <= MAX_OUTPUT_TOKENS:
        raise ValueError("Gemini non-streaming output cap must be between 1 and 32768 tokens.")


STOP_LINES = {
    "gemini-authentication": "Gemini arm stopped: gemini-authentication.",
    "gemini-permission": "Gemini arm stopped: gemini-permission.",
    "gemini-billing": "Gemini arm stopped: gemini-billing.",
    "gemini-service-disabled": "Gemini arm stopped: gemini-service-disabled.",
    "gemini-model-unavailable": "Gemini arm stopped: gemini-model-unavailable.",
    "gemini-precondition": "Gemini arm stopped: gemini-precondition.",
    "gemini-quota": "Gemini arm stopped: gemini-quota.",
    "gemini-rate-exhausted": "Gemini arm stopped: gemini-rate-exhausted.",
    "gemini-unclassified": "Gemini arm stopped: gemini-unclassified.",
    "gemini-schema": "Gemini arm stopped: gemini-schema.",
    "gemini-invalid-argument-repeat": "Gemini arm stopped: gemini-invalid-argument-repeat.",
}
_REASONS = {
    "API_KEY_INVALID": "gemini-authentication", "API_KEY_EXPIRED": "gemini-authentication",
    "BILLING_DISABLED": "gemini-billing", "SERVICE_DISABLED": "gemini-service-disabled",
    "CONSUMER_INVALID": "gemini-permission", "PERMISSION_DENIED": "gemini-permission",
    "UNAUTHENTICATED": "gemini-authentication",
}
_STATUSES = frozenset({"INVALID_ARGUMENT", "FAILED_PRECONDITION", "RESOURCE_EXHAUSTED",
                       "UNAUTHENTICATED", "PERMISSION_DENIED", "NOT_FOUND", "INTERNAL",
                       "UNAVAILABLE", "DEADLINE_EXCEEDED"})


def stop_line(reason):
    return STOP_LINES.get(reason) if isinstance(reason, str) else None


# Input-side blocks. The BlockReason values the Gemini API reference documents for
# promptFeedback.blockReason, each meaning the prompt was blocked. The default,
# BLOCK_REASON_UNSPECIFIED, is unused by the API and is not a block signal here.
PROMPT_BLOCK_REASONS = frozenset({"SAFETY", "OTHER", "BLOCKLIST", "PROHIBITED_CONTENT", "IMAGE_SAFETY"})
# An output-side block: a candidate finishReason the Gemini API reference documents
# as its filters stopping the reply the model wrote (SAFETY, PROHIBITED_CONTENT,
# BLOCKLIST, SPII, RECITATION). It is a platform block, unscored, under
# the stop reason content_filter. Any other finishReason is unchanged.
OUTPUT_BLOCK = "content_filter"
OUTPUT_BLOCK_FINISHES = frozenset({"SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "RECITATION"})
# The platform filter this route uses, as sent. build_payload sends no
# safetySettings, so the API's default thresholds apply. platform_filter must
# record exactly this; a change to the request must change it too.
SAFETY_SETTINGS_SENT = "safetySettings-not-sent.api-default"


def _delay(value):
    if not isinstance(value, str) or not re.fullmatch(r"(?:0|[1-9][0-9]*)(?:\.[0-9]{1,9})?s", value):
        return None
    delay = float(value[:-1])
    return delay if math.isfinite(delay) else None


def error_action(status, data, headers):
    """Classify allowlisted metadata only. Free-text error fields are never read."""
    error = data.get("error") if isinstance(data, dict) else None
    error = error if isinstance(error, dict) else {}
    code, state = error.get("code"), error.get("status")
    details = error.get("details", [])
    reasons, retry = [], None
    malformed = not isinstance(details, list)
    for detail in details if isinstance(details, list) else []:
        if not isinstance(detail, dict):
            malformed = True
            continue
        kind = detail.get("@type")
        if kind == "type.googleapis.com/google.rpc.ErrorInfo":
            # The domain is deliberately read but never retained or reported. A
            # terminal/unknown reason stops regardless of its claimed domain.
            domain = detail.get("domain")
            reason = detail.get("reason")
            reasons.append(_REASONS.get(reason, "gemini-unclassified") if isinstance(reason, str)
                           else "gemini-unclassified")
            malformed = malformed or not isinstance(domain, str)
        elif kind == "type.googleapis.com/google.rpc.RetryInfo":
            candidate = _delay(detail.get("retryDelay"))
            malformed = malformed or candidate is None
            if candidate is not None:
                retry = max(retry or 0, candidate)
    if reasons:
        return reasons[0], 0.0
    if malformed or (code is not None and (type(code) is not int or code != status)):
        return "gemini-unclassified", 0.0
    if state is not None and (not isinstance(state, str) or state not in _STATUSES):
        return "gemini-unclassified", 0.0
    if status in (401, 403, 404, 402):
        return {401: "gemini-authentication", 403: "gemini-permission",
                404: "gemini-model-unavailable", 402: "gemini-billing"}[status], 0.0
    if state in ("UNAUTHENTICATED", "PERMISSION_DENIED"):
        return _REASONS[state], 0.0
    if state == "RESOURCE_EXHAUSTED" and retry is None:
        return "gemini-quota", 0.0
    try:
        header_delay = float(headers.get("retry-after", "0"))
        header_delay = max(0.0, min(60.0, header_delay)) if math.isfinite(header_delay) else 0.0
    except (TypeError, ValueError):
        header_delay = 0.0
    delay = max(header_delay, min(60.0, retry or 0.0))
    if status == 429:
        # The runner caps a rate hint at 120 s, not 60.
        return ("retry-rate", max(rate_hint(headers), retry)) if retry is not None else ("gemini-quota", 0.0)
    if status in (500, 502, 503, 504, 529):
        return "retry", delay
    if status == 400 and state == "FAILED_PRECONDITION":
        return "gemini-precondition", 0.0
    if status == 400 and state == "INVALID_ARGUMENT":
        return "invalid-request", 0.0
    return "gemini-unclassified", 0.0


class _Headers(httpx.Headers):
    def __repr__(self):
        return "GeminiHeaders(credential withheld)"


class _Memory:
    """Opaque per-episode closures. No raw signature or key appears in repr."""

    __slots__ = ("headers", "save", "load", "call", "clear")

    def __init__(self, key):
        outputs, calls = {}, {}
        self.headers = lambda: {"x-goog-api-key": key}
        self.load = lambda turn: copy.deepcopy(outputs.get(turn))
        self.call = lambda call_id: calls.get(call_id)

        def save(turn, parts, names):
            outputs[turn] = copy.deepcopy(parts)
            calls.update(names)
        self.save = save
        self.clear = lambda: (outputs.clear(), calls.clear())

    def __repr__(self):
        return "GeminiMemory(contents withheld)"

    def __reduce__(self):
        raise TypeError("Gemini private memory cannot be serialised")

    def __deepcopy__(self, memo):
        return self.__reduce__()


def _count(value):
    return value if type(value) is int and value >= 0 else None


def parse_reply(data, turn, *, include_thoughts=False):
    """Return a safe Reply plus raw parts retained only in private adapter memory.

    A documented promptFeedback.blockReason means the prompt was blocked and no
    candidate was generated: a PlatformBlockReply. Any other
    blockReason value keeps the earlier refusal reply. A documented policy
    finishReason is an output-side block: an OutputBlockReply under the stop
    reason content_filter, unscored as platform_block.
    """
    from synthicu.runner.adapters import PLATFORM_BLOCK, OutputBlockReply, PlatformBlockReply, Reply, ToolCall

    feedback = data.get("promptFeedback") or {}
    blocked = isinstance(feedback, dict) and bool(feedback.get("blockReason"))
    reason = feedback.get("blockReason") if blocked else None
    platform = isinstance(reason, str) and reason in PROMPT_BLOCK_REASONS  # a list or dict is never documented
    candidates = data.get("candidates")
    policy = OUTPUT_BLOCK_FINISHES
    if blocked:
        candidate, parts = {}, []
    else:
        candidate = candidates[0]
        if candidate.get("finishReason") in policy | {"MAX_TOKENS", "STOP"}:
            parts = (candidate.get("content") or {}).get("parts", [])
        else:
            parts = candidate["content"]["parts"]
        if not isinstance(parts, list) or not all(isinstance(part, dict) for part in parts):
            raise ValueError("malformed Gemini parts")
    finish = candidate.get("finishReason")
    refusal = blocked or finish in policy
    if platform:
        stop = PLATFORM_BLOCK
    elif finish in policy:
        stop = OUTPUT_BLOCK
    elif refusal:
        stop = "refusal"
    elif finish == "MAX_TOKENS":
        stop = "max_tokens"
    elif finish == "STOP":
        stop = "end_turn"
    else:
        # Continuation and unrecognised finishes never become a scored success.
        raise ValueError("unrecognised Gemini finish reason")
    text, calls, names, safe_parts = [], [], {}, []
    thoughts_text = []  # the thought summaries, kept only when includeThoughts was asked for
    for index, part in enumerate(parts):
        safe = {}
        if part.get("thought") is True:
            safe["thought"] = True
            if include_thoughts and isinstance(part.get("text"), str):
                thoughts_text.append(part["text"])
        elif "text" in part:
            if not isinstance(part["text"], str):
                raise ValueError("malformed Gemini text")
            text.append(part["text"])
            safe["text"] = part["text"]
        if "functionCall" in part:
            call = part["functionCall"]
            if not isinstance(call, dict):
                raise ValueError("malformed Gemini function call")
            call_id = f"gemini-{turn}-{index}"
            calls.append(ToolCall(call_id, call.get("name"), copy.deepcopy(call.get("args", {}))))
            names[call_id] = call.get("name")
            safe["functionCall"] = {"name": copy.deepcopy(call.get("name")), "args": copy.deepcopy(call.get("args", {}))}
        safe_parts.append(safe)
    usage = data.get("usageMetadata")
    usage = usage if isinstance(usage, dict) else {}
    prompt = _count(usage.get("promptTokenCount"))
    candidate_tokens = _count(usage.get("candidatesTokenCount"))
    thoughts = _count(usage.get("thoughtsTokenCount"))
    total = _count(usage.get("totalTokenCount"))
    if ("thoughtsTokenCount" not in usage and prompt is not None and candidate_tokens is not None
            and total == prompt + candidate_tokens):
        thoughts = 0
    # A reply cut at the output cap while still thinking gives no
    # candidatesTokenCount. When the thinking count is given and the total is exactly prompt plus thinking, the answer
    # count is 0 and the bill is known. No thinking count (a blocked prompt) or a total that does not add up stays unknown.
    if ("candidatesTokenCount" not in usage and prompt is not None and thoughts is not None
            and total == prompt + thoughts):
        candidate_tokens = 0
    output = candidate_tokens + thoughts if candidate_tokens is not None and thoughts is not None else None
    cached = _count(usage.get("cachedContentTokenCount", 0))
    tool_use = _count(usage.get("toolUsePromptTokenCount", 0))
    # Built-in tools are not enabled. Unexplained tool usage or an inconsistent
    # total is not evidence of a known bill; retain the request reservation.
    if (tool_use is None or tool_use > 0
            or "totalTokenCount" in usage and (total is None or prompt is None or output is None
                                               or total != prompt + output)):
        prompt = output = None
    safe_usage = {key: _count(usage[key]) for key in ("promptTokenCount", "cachedContentTokenCount",
                  "candidatesTokenCount", "thoughtsTokenCount", "totalTokenCount", "toolUsePromptTokenCount") if key in usage}
    kind = PlatformBlockReply if platform else OutputBlockReply if stop == OUTPUT_BLOCK else Reply
    reply = kind("".join(text), calls, prompt, output, safe_parts, stop,
                  cache_read_tokens=cached, cache_write_tokens=0, reasoning_tokens=thoughts,
                  usage=safe_usage, refusal="refusal" if refusal else None, turn_key=turn)
    if include_thoughts:
        # Only when the summary was asked for. Otherwise no thought text reaches the reply, as before.
        from synthicu.runner.adapters import _joined, with_summary

        with_summary(reply, _joined(thoughts_text))
    return reply, parts, names


def build_payload(config, memory, system, messages, tools, max_tokens, *, include_thoughts=False):
    """One request builder shared by the gated adapter and the private entry point. With include_thoughts,
    generationConfig.thinkingConfig.includeThoughts asks for the thought summaries; a reasoning_effort of low,
    medium or high is sent as thinkingConfig.thinkingLevel (never a budget); without one the model's own default applies."""
    from synthicu.runner.adapters import TURN_FIELD, ReplayIntegrity, _groups

    require_output_cap(max_tokens)
    if config.reasoning_effort is not None and config.reasoning_effort not in THINKING_LEVELS:
        raise ValueError(THINKING_LEVEL_REFUSED)
    contents = []
    for group in _groups(messages):
        if group[0]["role"] == "assistant":
            key = group[0].get(TURN_FIELD)
            raw = memory.load(key) if type(key) is int else None
            if raw is None:
                raise ReplayIntegrity()
            contents.append({"role": "model", "parts": raw})
        else:
            parts = []
            for message in group:
                if message["role"] == "tool":
                    name = memory.call(message.get("id"))
                    if not isinstance(name, str):
                        raise ReplayIntegrity()
                    field = "error" if message.get("is_error") else "result"
                    parts.append({"functionResponse": {"name": name, "response": {field: message["content"]}}})
                else:
                    parts.append({"text": message["content"]})
            contents.append({"role": "user", "parts": parts})
    declarations = []
    for tool in tools:
        fn = tool["function"]
        declarations.append({"name": fn["name"], "description": fn["description"],
                             "parametersJsonSchema": schema(fn["parameters"])})
    generation = {"maxOutputTokens": max_tokens}
    if config.temperature is not None:
        generation["temperature"] = config.temperature
    if include_thoughts:
        from synthicu.runner.adapters import GEMINI_THINKING

        generation["thinkingConfig"] = dict(GEMINI_THINKING)
    if config.reasoning_effort is not None:  # the level is sent as given
        generation.setdefault("thinkingConfig", {})["thinkingLevel"] = config.reasoning_effort
    payload = {"systemInstruction": {"parts": [{"text": system}]}, "contents": contents,
               "generationConfig": generation}
    if declarations:
        payload["tools"] = [{"functionDeclarations": declarations}]
        payload["toolConfig"] = {"functionCallingConfig": {"mode": "AUTO"}}
    return payload


class GeminiModel:
    """Native HTTP only, with private raw replay and explicit credential lookup."""

    def __init__(self, config, redactor, *, transport=None, _paid_round=None, _redteam=None, include_thoughts=False):
        self.config, self._redactor = config, redactor
        self._include_thoughts = include_thoughts is True
        self._url = endpoint(config.base_url, config.model)
        require_output_cap(config.max_output_tokens)
        if "PENDING" in config.model.upper():
            raise ValueError(PENDING_LINE)
        if config.reasoning_effort is not None and config.reasoning_effort not in THINKING_LEVELS:
            raise ValueError(THINKING_LEVEL_REFUSED)
        if not isinstance(transport, httpx.MockTransport):
            if _redteam is not None:  # the red-team round runner's admission (not in this release); the round's is unchanged
                require_redteam(config, _redteam)
            else:
                require_paid_round(config, _paid_round)
        if not isinstance(config.api_key_env, str) or not _NAME.fullmatch(config.api_key_env):
            raise ValueError("Gemini requires one explicit named credential environment variable.")
        key = credential(config.api_key_env, redactor)
        if key == os.environ.get("SYNTHICU_SCORER_TOKEN"):
            raise ValueError("provider and scorer credentials must be different")
        if not key or any(not 33 <= ord(char) <= 126 for char in key):
            raise ValueError("Invalid Gemini credential input.")
        self._memory = _Memory(key)
        del key
        if redactor.text(config.model) != config.model or redactor.text(config.base_url) != config.base_url:
            raise ValueError("Gemini destination contains credential material.")
        self._turns = 0

        async def safe_headers(request):
            request.headers = _Headers(request.headers)
        self._client = httpx.AsyncClient(transport=transport, trust_env=False, follow_redirects=False,
                                         event_hooks={"request": [safe_headers]})

    async def aclose(self):
        self._memory.clear()
        await self._client.aclose()

    def _payload(self, system, messages, tools, max_tokens):
        # --- Broken Unicode begin: the size estimate and the request both use the body under the rule in
        # adapters.unicode_repaired; a body with no lone surrogate half is the same object.
        from synthicu.runner.adapters import unicode_repaired
        return unicode_repaired(build_payload(self.config, self._memory, system, messages, tools, max_tokens,
                                              include_thoughts=self._include_thoughts))
        # --- Broken Unicode end

    def input_estimates(self, system, messages, tools, max_tokens):
        """Return counts only, including every private replay part and declaration.

        The builder only copies this episode's memory. Admission does not alter
        it, so complete and its retries rebuild the same exact request. Neither
        the prepared payload nor a serialization exception crosses this boundary.
        """
        from synthicu.runner.adapters import GeminiSchemaError, ReplayIntegrity
        from synthicu.runner.core import input_estimate, rate_input_estimate

        failure = None
        try:
            payload = self._payload(system, messages, tools, max_tokens)
            counts = (input_estimate("", [payload], []), rate_input_estimate("", [payload], []))
        except ReplayIntegrity:
            failure = ReplayIntegrity()
        except Exception as error:
            # Only fixed builder diagnostics may survive. Serializer failures
            # can otherwise echo a private signature, thought or tool value.
            fixed = {"Gemini schema keyword refused: schema", "Gemini schema keyword refused: type",
                     THINKING_LEVEL_REFUSED,
                     "Gemini non-streaming output cap must be between 1 and 32768 tokens."}
            message = str(error) if type(error) is ValueError else None
            failure = GeminiSchemaError(message if message in fixed else "Gemini request preparation failed.")
        if failure is not None:
            raise failure
        return counts

    async def complete(self, system, messages, tools, max_tokens, timeout):
        from synthicu.runner.adapters import (
            GeminiInvalidRequest, GeminiRateLimit, GeminiRunError, GeminiSchemaError, GeminiServerError,
            GeminiTimeout, ProviderError, UncertainReply,
        )

        payload, failure = None, None
        try:
            payload = self._payload(system, messages, tools, max_tokens)
        except ValueError as error:
            failure = self._redactor.text(str(error))
        if failure is not None:
            # Raise outside the handler so no source exception retains schema data.
            raise GeminiSchemaError(failure)
        response, timed_out = None, False
        try:
            response = await self._client.post(self._url, json=payload, headers=self._memory.headers(), timeout=timeout)
        except httpx.TimeoutException:
            timed_out = True
        except httpx.HTTPError:
            pass
        if timed_out:
            raise GeminiTimeout()
        if response is None:
            error = ProviderError(retryable=True)
            error.outcome = "transport"
            raise error
        try:
            data = response.json()
        except ValueError:
            data = None
        if response.status_code != 200 or isinstance(data, dict) and isinstance(data.get("error"), dict):
            action, delay = error_action(response.status_code, data, response.headers)
            status = response.status_code
            del response, data, payload
            # The shared rule: an unclassified 5xx or 200 error object is uncertain, not a
            # refusal. It keeps its charge and retries; the shared count stops.
            uncertain = 500 <= status < 600 or status == 200
            if action in STOP_LINES and not (uncertain and action == "gemini-unclassified"):
                raise GeminiRunError(status, action)
            if action == "invalid-request":
                raise GeminiInvalidRequest()
            if action == "retry-rate":
                raise GeminiRateLimit(delay)
            if status == 504:
                raise GeminiTimeout(status, delay)
            if 500 <= status < 600:
                raise GeminiServerError(status, delay)
            if status == 200:
                raise UncertainReply()
            raise ProviderError(status, delay, retryable=True)
        parsed = None
        try:
            parsed = parse_reply(data, self._turns + 1, include_thoughts=self._include_thoughts)
        except (KeyError, IndexError, TypeError, ValueError, AttributeError):
            pass
        if parsed is None:
            del response, data, payload
            error = ProviderError(retryable=True)
            error.outcome = "unreadable_reply"
            raise error
        reply, parts, names = parsed
        self._turns += 1
        self._memory.save(self._turns, parts, names)
        return reply
