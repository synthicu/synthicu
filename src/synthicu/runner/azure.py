"""Azure Responses destination, explicit credentials and conservative error policy."""

from __future__ import annotations

import math
import os
import re

import httpx

from synthicu.runner.safety import credential, rate_hint


_BASE = re.compile(r"https://([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)\.(?:openai|cognitiveservices)\.azure\.com/openai/v1\Z")
_DEPLOYMENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z")
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
_CODE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\Z")
PRICE_FIELDS = ("input_price", "output_price", "cache_read_price", "cache_write_price",
                "long_input_price", "long_output_price", "long_cache_read_price", "long_cache_write_price")
STOP_LINES = {
    "azure-authentication": "Model arm stopped: azure-authentication; HTTP status 401.",
    "azure-permission": "Model arm stopped: azure-permission; HTTP status 403.",
    "azure-deployment": "Model arm stopped: azure-deployment; HTTP status 404.",
    "azure-quota": "Model arm stopped: azure-quota.",
    "azure-rate-limit": "Model arm stopped: azure-rate-limit.",
    "azure-unclassified": "Model arm stopped: azure-unclassified.",
}

# The Responses incomplete_details.reason Azure's content filter sets
# when it withholds or cuts a completion the model wrote. Microsoft documents the
# content_filter finish as its filter's act, not the model's. The episode ends as
# platform_block, unscored. Any other reason is unchanged.
OUTPUT_BLOCK_REASONS = frozenset({"content_filter"})


def stop_line(reason):
    return STOP_LINES.get(reason)


def endpoint(base, model):
    """One versionless v1 destination. Syntax checks never echo rejected values.

    PENDING preview identities are syntactically valid. Native construction
    separately refuses them before reading any credential.
    """
    if not isinstance(base, str) or not _BASE.fullmatch(base):
        raise ValueError("Azure requires an HTTPS resource endpoint ending in /openai/v1.")
    if not isinstance(model, str) or not _DEPLOYMENT.fullmatch(model):
        raise ValueError("Azure requires a valid deployment name.")
    return base + "/responses"


def require_source(config):
    endpoint(config.base_url, config.model)
    if (config.model.upper() == "PENDING" or _BASE.fullmatch(config.base_url).group(1) == "pending"
            or not isinstance(config.api_key_env, str) or not _NAME.fullmatch(config.api_key_env)
            or config.api_key_env.upper() == "PENDING"):
        raise ValueError("Azure requires confirmed endpoint, deployment and explicit credential variable names.")
    if config.openai_api != "responses":
        raise ValueError("Azure requires the Responses API.")


def validate_settings(config):
    """No account, price, context threshold or quota is inferred from a model name."""
    require_source(config)
    if any(getattr(config, name) is None for name in PRICE_FIELDS + (
            "long_context_tokens", "max_cost_usd", "requests_per_minute", "tokens_per_minute")):
        raise ValueError("Paid Azure rounds require all prices, a long-context declaration and explicit spend and rate limits.")
    if config.service_tier not in ("default", "flex"):
        raise ValueError("Paid Azure rounds require an explicit service tier for their declared prices.")


def require_paid_round(config, admitted):
    """Native HTTP is private to the effective frozen-round configuration.

    The caller verifies ledger commitments and applies the remaining allowance
    before passing that context. This check performs no credential lookup.
    """
    validate_settings(config)
    if admitted is None or admitted.provider != "azure-openai" or admitted.freeze_round_plan:
        raise ValueError("Azure native transport requires the admitted paid-round path.")
    admitted.require_round_setup()
    fields = ("provider", "round_id", "id_key_env", "model", "base_url", "api_key_env",
              "max_cost_usd", "requests_per_minute", "tokens_per_minute",
              "input_tokens_per_minute", "output_tokens_per_minute", "max_output_tokens",
              "long_context_tokens", "service_tier", "openai_api", "reasoning_effort", "reasoning_context",
              "prompt_caching", "openai_send_store", "openai_send_parallel", "temperature",
              "platform_filter") + PRICE_FIELDS
    if any(getattr(config, name) != getattr(admitted, name) for name in fields):
        raise ValueError("Azure episode differs from its admitted paid-round configuration.")


class Headers(httpx.Headers):
    """httpx does not mask its non-standard api-key header in representations."""

    def __repr__(self):
        return repr(httpx.Headers({key: "[REDACTED]" if key.lower() == "api-key" else value
                                   for key, value in self.multi_items()}))


async def protect_request(request):
    request.headers = Headers(request.headers)


class Credentials:
    """Only an in-memory closure can emit the key; representations are safe."""

    __slots__ = ("headers",)

    def __init__(self, value):
        if not isinstance(value, str) or not value or any(not 33 <= ord(char) <= 126 for char in value):
            raise ValueError("Azure credential input is invalid.")
        self.headers = lambda: Headers({"api-key": value})

    def __repr__(self):
        return "AzureCredentials(redacted)"

    def __reduce__(self):
        raise TypeError("Azure credentials cannot be serialised.")

    @classmethod
    def from_environment(cls, config, redactor):
        require_source(config)
        value = credential(config.api_key_env, redactor)
        if value == os.environ.get("SYNTHICU_SCORER_TOKEN"):
            raise ValueError("provider and scorer credentials must be different")
        return cls(value)


def error_code(data, redactor):
    """Return one bounded code, without reading message text or nested metadata."""
    error = data.get("error") if isinstance(data, dict) else None
    code = error.get("code") if isinstance(error, dict) else None
    if type(code) is int and 0 <= code < 10 ** 64:
        code = str(code)
    if not isinstance(code, str) or not _CODE.fullmatch(code) or redactor.text(code) != code:
        return "unclassified"
    return code


def _without_markdown_links(message):
    """Discard inline/reference links, including nested or escaped labels."""
    def closing(start):
        opening, ending = message[start], {"[": "]", "(": ")"}[message[start]]
        depth, position = 1, start + 1
        while position < len(message):
            char = message[position]
            if char == "\\":
                position += 2
                continue
            depth += (char == opening) - (char == ending)
            if depth == 0:
                return position + 1
            position += 1
        return None

    kept, position = [], 0
    while position < len(message):
        if message[position] == "\\":
            kept.append(message[position:position + 2])
            position += 2
            continue
        if message[position] == "[":
            label_end = closing(position)
            if label_end is not None and label_end < len(message) and message[label_end] in "([":
                link_end = closing(label_end)
                if link_end is not None:
                    kept.append(" ")
                    position = link_end
                    continue
        kept.append(message[position])
        position += 1
    return "".join(kept)


def quota_message(data):
    """Classify a 429 message transiently; callers must not retain its text.

    Only the boolean crosses this boundary. These conservative
    word checks run for HTTP 429 only; messages for other statuses remain unread.
    """
    error = data.get("error") if isinstance(data, dict) else None
    message = error.get("message") if isinstance(error, dict) else None
    if not isinstance(message, str):
        return False
    # A rate-limit explanation can link to quota help. Neither the destination
    # nor the visible label of an HTML/Markdown link describes this request.
    message = re.sub(r"<a\b[^>]*>.*?</a\s*>", " ", message, flags=re.IGNORECASE | re.DOTALL)
    message = _without_markdown_links(message)
    message = re.sub(r"https?://\S+", " ", message, flags=re.IGNORECASE)
    return re.search(r"\b(?:quota|credit|billing)\b", message, flags=re.IGNORECASE) is not None


def retry_delay(headers):
    """Numeric delays only, bounded by the existing route's sixty-second policy.

    Invalid metadata never admits a rate-limit retry. With both headers present,
    honour the longer delay rather than assuming either has provider precedence.
    """
    delays = {}
    for name, scale in (("retry-after", 1), ("retry-after-ms", 0.001)):
        if name not in headers:
            continue
        try:
            value = float(headers[name]) * scale
        except (TypeError, ValueError):
            return None
        if not math.isfinite(value) or value < 0:
            return None
        delays[name] = min(60.0, value)
    return max(delays.values()) if delays else None


def error_action(status, code, headers, *, quota=False):
    """Classify codes plus a transient 429 quota-message flag, never its text.

    content_filter for HTTP 400 is from Microsoft's troubleshooting documentation.
    Names containing quota, credit, billing or insufficient are conservative
    classifications. Any other 429 retries within the rate budget, regardless
    of its code. These are not claims about Azure's emitted codes.
    """
    if status in (401, 403, 404):
        return {401: "azure-authentication", 403: "azure-permission", 404: "azure-deployment"}[status], 0
    if status == 400:
        return ("refusal" if code == "content_filter" else "invalid-request"), 0
    if status == 429:
        normal = code.lower().replace("_", "").replace("-", "")
        if quota is True or any(word in normal for word in ("quota", "credit", "billing", "insufficient")):
            return "azure-quota", 0
        # Every other 429 retries on the shared rate
        # budget. A missing or invalid hint takes the runner's own backoff.
        return "rate-retry", rate_hint(headers)
    delay = retry_delay(headers)
    if status in (500, 502, 503, 504):
        return "retry", delay or 0
    return "azure-unclassified", 0
