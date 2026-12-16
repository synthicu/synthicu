"""Signed Bedrock Chat Completions with explicit model and accounting declarations."""

from __future__ import annotations

import copy
import json
import math
import os
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import httpx

from synthicu.runner import bedrock
from synthicu.runner.safety import rate_hint


PROVIDER = "bedrock-chat-completions"
PATH = "/openai/v1/chat/completions"
# Published profile names only. Recognition does not establish account access.
MODELS = {
    **{prefix + "xai.grok-4.7": "grok" for prefix in ("us.", "global.")},
    **{prefix + "moonshotai.kimi-k3": "kimi" for prefix in ("us.", "global.", "in.")},
    **{prefix + "zai.glm-5.3": "glm" for prefix in ("us.", "global.")},
}
EFFORTS = {
    "grok": frozenset(("low", "medium", "high", "xhigh")),
    "kimi": frozenset(("none", "low", "medium", "high", "xhigh", "max")),
    "glm": frozenset(("low", "medium", "high", "xhigh", "max")),
}
DEFAULT_EFFORTS = {"grok": "high", "kimi": "max", "glm": "max"}
# Grok stays an explicit declaration.
REQUIRED_OUTPUT_WEIGHTS = {"kimi": 10, "glm": 10}
FLEX_MODELS = frozenset(MODELS)
ROSTER_MODEL_IDS = {"grok-4.7": "PENDING", "kimi-k3": "PENDING", "glm-5.3": "PENDING"}
STOP_LINES = {reason: f"Bedrock Chat arm stopped: {reason}." for reason in (
    "bedrock-chat-authentication", "bedrock-chat-permission", "bedrock-chat-model-unavailable",
    "bedrock-chat-unclassified", "bedrock-chat-rate-exhausted", "bedrock-chat-validation-repeat",
    "bedrock-chat-quota-exhausted",
)}
_PRICES = ("input_price", "output_price", "cache_read_price", "cache_write_price",
           "long_input_price", "long_output_price", "long_cache_read_price", "long_cache_write_price")
_FROZEN = ("provider", "round_id", "id_key_env", "model", "base_url", "bedrock_region",
           "bedrock_credential_source", "bedrock_access_key_id_env", "bedrock_secret_access_key_env",
           "max_cost_usd", "requests_per_minute", "tokens_per_minute", "bedrock_output_burndown",
           "bedrock_cache_reads_excluded", "input_tokens_per_minute", "output_tokens_per_minute",
           "max_output_tokens", "long_context_tokens", "service_tier", "reasoning_effort",
           "reasoning_context", "openai_api", "openai_output_field", "openai_send_store",
           "openai_send_parallel", "prompt_caching", "temperature", "request_timeout", "retries",
           "backoff_seconds") + _PRICES


def stop_line(reason):
    return STOP_LINES.get(reason)


def endpoint(base, region):
    expected = bedrock.endpoint(region)
    if base != expected:
        raise ValueError("Bedrock Chat base_url must match the configured region's runtime endpoint.")
    return expected + PATH


def default_effort(model):
    return DEFAULT_EFFORTS.get(MODELS.get(model))


def validate_config(config):
    """Validate a non-secret preview without activating a PENDING model."""
    if config.provider != PROVIDER:
        raise ValueError("Bedrock Chat settings require the Bedrock Chat provider.")
    endpoint(config.base_url, config.bedrock_region)
    if config.api_key_env is not None:
        raise ValueError("Bedrock Chat requires its named AWS credential source, not api_key_env.")
    if config.model != "PENDING" and config.model not in MODELS:
        raise ValueError("Unrecognised Bedrock Chat model profile.")
    if config.openai_api not in (None, "chat_completions") or config.reasoning_context is not None:
        raise ValueError("Bedrock Chat requires Chat Completions without reasoning_context.")
    if config.openai_output_field != "max_completion_tokens":
        raise ValueError("Bedrock Chat requires max_completion_tokens.")
    if config.input_tokens_per_minute is not None or config.output_tokens_per_minute is not None:
        raise ValueError("Bedrock Chat requires one combined tokens_per_minute budget.")
    if config.service_tier not in (None, "default", "flex"):
        raise ValueError("Unsupported Bedrock Chat service tier.")
    if config.service_tier == "flex" and config.model not in FLEX_MODELS:
        raise ValueError("Flex is not confirmed for this Bedrock Chat model.")
    family = MODELS.get(config.model)
    if config.reasoning_effort is not None and config.reasoning_effort not in EFFORTS.get(family, ()):
        raise ValueError("Unsupported Bedrock Chat reasoning effort.")


def _number(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def validate_settings(config):
    """Require every paid declaration before any credential or transport access."""
    validate_config(config)
    if config.model == "PENDING":
        raise ValueError("Bedrock Chat model selection remains PENDING.")
    if config.service_tier not in ("default", "flex") or config.openai_api != "chat_completions":
        raise ValueError("Bedrock Chat requires explicit API and service tier declarations.")
    bedrock.require_source(config.bedrock_credential_source, config.bedrock_access_key_id_env,
                           config.bedrock_secret_access_key_env)
    if any("PENDING" in name.upper() for name in (
            config.bedrock_access_key_id_env, config.bedrock_secret_access_key_env)):
        raise ValueError("Bedrock Chat credential variable names remain PENDING.")
    if any(not _number(getattr(config, field)) for field in _PRICES):
        raise ValueError("Bedrock Chat requires all base and long-context price declarations.")
    if type(config.long_context_tokens) is not int or config.long_context_tokens < 1:
        raise ValueError("Bedrock Chat requires an explicit long-context declaration.")
    if config.cache_write_price != 0 or config.long_cache_write_price != 0:
        raise ValueError("Bedrock Chat does not enable explicit cache writes.")
    if config.cache_read_price > config.input_price or config.long_cache_read_price > config.long_input_price:
        raise ValueError("Bedrock Chat cache-read prices must not exceed input prices.")
    if not _number(config.max_cost_usd) or any(type(getattr(config, field)) is not int
            or getattr(config, field) < 1 for field in ("requests_per_minute", "tokens_per_minute", "max_output_tokens")):
        raise ValueError("Bedrock Chat requires explicit spend, rate and output limits.")
    if type(config.bedrock_output_burndown) is not int or config.bedrock_output_burndown < 1:
        raise ValueError("Bedrock Chat requires a declared output quota weight.")
    required = REQUIRED_OUTPUT_WEIGHTS.get(MODELS[config.model])
    if required is not None and config.bedrock_output_burndown != required:
        raise ValueError("Bedrock Kimi K3 and GLM-5.3 require output quota weight 10.")
    if type(config.bedrock_cache_reads_excluded) is not bool:
        raise ValueError("Bedrock Chat requires a declared cache-read quota rule.")
    if config.input_tokens_per_minute is not None or config.output_tokens_per_minute is not None:
        raise ValueError("Bedrock Chat requires one combined tokens_per_minute budget.")


def require_paid_round(config, admitted):
    validate_settings(config)
    if admitted is None or admitted.provider != PROVIDER or admitted.freeze_round_plan:
        raise ValueError("Bedrock Chat native transport requires the admitted paid-round path.")
    admitted.require_round_setup()
    validate_settings(admitted)
    if any(getattr(config, field) != getattr(admitted, field) for field in _FROZEN):
        raise ValueError("Bedrock Chat episode differs from its admitted paid-round configuration.")


def _assistant(native):
    """Never carry prior reasoning or unknown metadata into another request."""
    if not isinstance(native, dict):
        raise ValueError("Malformed Bedrock Chat assistant message.")
    content = native.get("content")
    if content is not None and not isinstance(content, str):
        raise ValueError("Malformed Bedrock Chat assistant text.")
    output = {"role": "assistant", "content": content}
    if "tool_calls" in native:
        calls = native["tool_calls"]
        if not isinstance(calls, list):
            raise ValueError("Malformed Bedrock Chat tool calls.")
        output["tool_calls"] = []
        for call in calls:
            if not isinstance(call, dict):
                raise ValueError("Malformed Bedrock Chat tool call.")
            function = call.get("function")
            function = function if isinstance(function, dict) else {}
            output["tool_calls"].append({"id": call.get("id"), "type": "function",
                "function": {"name": copy.deepcopy(function.get("name")),
                             "arguments": copy.deepcopy(function.get("arguments"))}})
    return output


def build_payload(config, system, messages, tools, max_tokens):
    from synthicu.runner.adapters import chat_payload

    validate_config(config)
    if config.model not in MODELS:
        raise ValueError("Bedrock Chat model selection remains PENDING.")
    clean = [{**message, "native": _assistant(message.get("native"))}
             if message.get("role") == "assistant" else copy.deepcopy(message) for message in messages]
    payload = chat_payload(config, system, clean, copy.deepcopy(tools), max_tokens)
    if config.temperature is not None:
        payload["temperature"] = config.temperature
    if config.service_tier is not None:
        payload["service_tier"] = config.service_tier
    return payload


def _count(value):
    return value if type(value) is int and value >= 0 else None


def _usage(data):
    source = data.get("usage")
    source = source if isinstance(source, dict) else {}
    usage = {key: _count(source[key]) for key in ("prompt_tokens", "completion_tokens", "total_tokens") if key in source}
    for key, fields in (("prompt_tokens_details", ("cached_tokens", "cache_write_tokens")),
                        ("completion_tokens_details", ("reasoning_tokens",))):
        values = source.get(key)
        if isinstance(values, dict):
            usage[key] = {name: _count(values[name]) for name in fields if name in values}
    return usage


def _tier(value):
    from synthicu.runner.adapters import NOT_REPORTED

    if value is None:
        return NOT_REPORTED
    return value if value in ("default", "flex", "priority", "standard") else "unrecognised"


def parse_reply(data, config):
    from synthicu.runner.adapters import Reply, ToolCall

    choice = data["choices"][0]
    raw = choice["message"]
    native = _assistant(raw)
    content = native["content"]
    if content is not None and not isinstance(content, str):
        raise ValueError("Malformed Bedrock Chat content.")
    calls = [ToolCall(call["id"], call["function"]["name"], call["function"]["arguments"])
             for call in native.get("tool_calls", [])]
    usage = _usage(data)
    incoming, outgoing = usage.get("prompt_tokens"), usage.get("completion_tokens")
    detail, completion = usage.get("prompt_tokens_details", {}), usage.get("completion_tokens_details", {})
    cached = detail.get("cached_tokens", 0)
    reasoning = completion.get("reasoning_tokens")
    # Unexpected writes or contradictory totals cannot be priced as a cache hit.
    if (cached is None or incoming is not None and cached > incoming
            or detail.get("cache_write_tokens", 0) != 0
            or reasoning is not None and outgoing is not None and reasoning > outgoing
            or "total_tokens" in usage and (incoming is None or outgoing is None
                                            or usage["total_tokens"] != incoming + outgoing)):
        incoming = outgoing = None
    finish = choice.get("finish_reason")
    if finish not in ("stop", "length", "tool_calls", "function_call", "content_filter"):
        raise ValueError("Unrecognised Bedrock Chat finish reason.")
    reply = Reply(content or "", calls, incoming, outgoing, native, finish,
                  model_id=data.get("model") if isinstance(data.get("model"), str) else None,
                  service_tier=_tier(data.get("service_tier")), cache_read_tokens=cached,
                  cache_write_tokens=0, reasoning_tokens=reasoning, usage=usage,
                  refusal="refusal" if raw.get("refusal") or finish == "content_filter" else None)
    return reply


_KNOWN_CODES = frozenset(("ThrottlingException", "ModelNotReadyException", "AccessDeniedException",
    "ResourceNotFoundException", "ServiceQuotaExceededException", "ValidationException", "invalid_request_error",
    "InternalServerException", "ServiceUnavailableException", "rate_limit_error", "insufficient_quota"))
_VALIDATION = frozenset(("ValidationException", "invalid_request_error"))
# A hard or daily quota does not recover within the retry budget.
_HARD_QUOTA = frozenset(("ServiceQuotaExceededException", "insufficient_quota"))


def error_codes(data, headers):
    """Inspect typed code fields only; never retain unknown strings."""
    values = [headers.get("x-amzn-errortype")]
    error = data.get("error") if isinstance(data, dict) else None
    if isinstance(error, dict):
        values += [error.get("type"), error.get("code")]
    codes = []
    for value in values:
        if value is None:
            continue
        code = value.rsplit("#", 1)[-1].split(":", 1)[0] if isinstance(value, str) else None
        codes.append(code if code in _KNOWN_CODES else "unrecognised")
    return codes


def error_action(status, data, headers):
    """Bounded policy; these status rules are not claims about model error envelopes."""
    codes = error_codes(data, headers)
    if status == 429:
        return "bedrock-chat-quota-exhausted" if any(code in _HARD_QUOTA for code in codes) else "rate-limit"
    if status in (500, 503, 529):
        return "retry"
    if status in (401, 403, 404):
        return {401: "bedrock-chat-authentication", 403: "bedrock-chat-permission",
                404: "bedrock-chat-model-unavailable"}[status]
    if status == 400 and codes and all(code in _VALIDATION for code in codes):
        return "invalid-request"
    return "bedrock-chat-unclassified"


def retry_delay(headers):
    value = headers.get("retry-after")
    if value is None:
        return 0.0
    try:
        delay = float(value)
    except (TypeError, ValueError):
        try:
            when = parsedate_to_datetime(value)
            if when.tzinfo is None:
                return 0.0
            delay = (when - datetime.now(timezone.utc)).total_seconds()
        except (TypeError, ValueError, OverflowError):
            return 0.0
    return max(0.0, min(60.0, delay)) if math.isfinite(delay) else 0.0


_FIELD_NAMES = ("role", "content", "tool_calls", "refusal", "reasoning", "reasoning_content", "thinking")
_USAGE_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}\Z")


def diagnostic_metadata(data, status, headers, redactor=None):
    """Numeric usage names and bounded observations, never provider message text."""
    data = data if isinstance(data, dict) else {}
    choices = data.get("choices")
    choice = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
    message = choice.get("message")
    message = message if isinstance(message, dict) else {}
    finish = choice.get("finish_reason")

    def numeric(value):
        return type(value) in (int, float) and math.isfinite(value)

    def counts(values):
        if not isinstance(values, dict):
            return {}
        out = {}
        for name, value in values.items():
            if (not isinstance(name, str) or not _USAGE_NAME.fullmatch(name)
                    or redactor is not None and redactor.text(name) != name):
                continue
            if numeric(value):
                out[name] = value
            elif isinstance(value, dict):
                out[name] = {key: number for key, number in value.items()
                             if isinstance(key, str) and _USAGE_NAME.fullmatch(key)
                             and numeric(number)
                             and (redactor is None or redactor.text(key) == key)}
        return out

    return {"http_status": status, "error_code": error_codes(data, headers),
            "finish_reason": finish if finish in ("stop", "length", "tool_calls", "function_call", "content_filter") else None,
            "service_tier": _tier(data.get("service_tier")), "usage": counts(data.get("usage")),
            "field_kinds": [name for name in _FIELD_NAMES if name in message],
            "part_kinds": (["text"] if isinstance(message.get("content"), str) else [])
                          + (["tool_calls"] if isinstance(message.get("tool_calls"), list) else []),
            "reasoning_present": any(name in message for name in ("reasoning", "reasoning_content", "thinking"))}


class BedrockChatModel:
    def __init__(self, config, redactor, *, transport=None, _paid_round=None):
        validate_config(config)
        if config.model == "PENDING":
            raise ValueError("Bedrock Chat model selection remains PENDING.")
        if not isinstance(transport, httpx.MockTransport):
            require_paid_round(config, _paid_round)
        bedrock.require_source(config.bedrock_credential_source, config.bedrock_access_key_id_env,
                               config.bedrock_secret_access_key_env)
        self.config = config
        self._credentials = bedrock.Credentials.from_environment(config, redactor)
        scorer = os.environ.get("SYNTHICU_SCORER_TOKEN")
        if isinstance(scorer, str) and self._credentials.matches(scorer):
            raise ValueError("provider and scorer credentials must be different")
        if redactor.text(config.model) != config.model or redactor.text(config.base_url) != config.base_url:
            raise ValueError("Bedrock Chat destination contains credential material.")
        self._client = httpx.AsyncClient(transport=transport, trust_env=False, follow_redirects=False)

    async def aclose(self):
        await self._client.aclose()

    async def complete(self, system, messages, tools, max_tokens, timeout):
        from synthicu.runner.adapters import (BedrockChatInvalidRequest, BedrockChatMalformedReply,
                                              BedrockChatRateLimit, BedrockChatRunError, ProviderError,
                                              BEDROCK_MODEL_STARTED, bedrock_model_started,
                                              TierMismatch, UncertainReply)

        body = None
        try:
            payload = build_payload(self.config, system, messages, tools, max_tokens)
            url = endpoint(self.config.base_url, self.config.bedrock_region)
            body = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
        except (KeyError, TypeError, ValueError):
            pass
        if body is None:
            error = ProviderError(retryable=False)
            error.sent = False
            error.args = ("Bedrock Chat request could not be built.",)
            raise error from None
        headers = bedrock.sign_headers("POST", url, body, self._credentials, region=self.config.bedrock_region,
                                       service="bedrock", headers={"content-type": "application/json", "accept": "application/json"})
        response = None
        try:
            response = await self._client.post(url, content=body, headers=headers, timeout=timeout)
        except httpx.HTTPError:
            pass
        if response is None:
            error = ProviderError(retryable=True)
            error.outcome = "transport"
            raise error from None
        try:
            data = response.json()
        except ValueError:
            data = None
        status = response.status_code
        if status != 200 or isinstance(data, dict) and isinstance(data.get("error"), dict):
            action = error_action(status, data, response.headers)
            if action == "invalid-request":
                error = BedrockChatInvalidRequest()
            elif action == "rate-limit":
                error = BedrockChatRateLimit(rate_hint(response.headers))
            elif status in BEDROCK_MODEL_STARTED:
                error = bedrock_model_started(status)
            elif action == "retry" or 500 <= status < 600:
                # Every 5xx is uncertain. It keeps its charge and retries.
                error = ProviderError(status, retry_delay(response.headers), retryable=True)
            elif status == 200:
                error = UncertainReply()
            else:
                error = BedrockChatRunError(action, status)
            error.codes = tuple(error_codes(data, response.headers))
            raise error
        reply = None
        try:
            reply = parse_reply(data, self.config)
        except TierMismatch:
            raise
        except (KeyError, IndexError, TypeError, ValueError, AttributeError):
            pass
        if reply is None:
            # A billed completion: never a confirmed rejection, so nothing is refunded.
            raise BedrockChatMalformedReply() from None
        if self.config.service_tier is not None and reply.service_tier not in (self.config.service_tier, "not reported"):
            raise TierMismatch(self.config.service_tier, reply.service_tier, reply.model_id)
        return reply
