"""Bedrock's offline-tested InvokeModel transport primitives. No credential chain."""

from __future__ import annotations

import hashlib
import hmac
import re
from datetime import datetime, timezone
from urllib.parse import parse_qsl, quote, urlsplit

import httpx

from synthicu.runner.safety import credential


ANTHROPIC_VERSION = "bedrock-2023-05-31"
# These are configuration labels, not AWS model IDs or a claim of regional availability.
ROSTER_MODEL_IDS = {"claude-opus-5-5": "PENDING", "claude-haiku-5-5": "PENDING",
                    "claude-fable-5-2": "PENDING", "claude-sonnet-5-5": "PENDING"}
PENDING_LINE = "Bedrock live use is disabled until model IDs, prices and billing are confirmed."
SOURCE_LINE = "Bedrock requires an explicit environment credential source and two distinct variable names."
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
_REGION = re.compile(r"(?:us|eu|ap|sa|ca|me|af|il|mx)-[a-z]+-[1-9][0-9]?\Z")


def _new_roster_model(model, family, version):
    """Recognise bounded new roster names, without claiming deployment availability.

    Optional date, version and revision suffixes follow the older recogniser.
    ARN recognition is commercial AWS only; it does not establish the
    underlying model of an opaque application inference profile.
    """
    if not isinstance(model, str):
        return False
    name = (r"(?:(?:global|us)\.)?anthropic\.claude-" + family + "-" + version
            + r"(?:-\d{8})?(?:-v\d+)?(?::\d+)?")
    arn = (r"arn:aws:bedrock:(?P<region>[^:]+):(?:[0-9]{12})?:"
           r"(?:foundation-model|inference-profile|application-inference-profile)/")
    matched = re.fullmatch(r"(?:" + arn + r")?" + name, model, flags=re.ASCII)
    return bool(matched and (matched["region"] is None or _REGION.fullmatch(matched["region"])))


def fable_52(model):
    return _new_roster_model(model, "fable", "5-2")


def sonnet_55(model):
    return _new_roster_model(model, "sonnet", "5-5")


def require_model_name(model):
    """Bound new Claude families while preserving existing opaque/custom IDs."""
    if isinstance(model, str) and any(name in model.lower() for name in ("claude-fable", "claude-sonnet")):
        if not (fable_52(model) or sonnet_55(model)):
            raise ValueError("Unrecognised Bedrock Fable or Sonnet model identifier.")


def _model_55(model, family):
    """Bounded Bedrock names, also inside a model/profile ARN resource."""
    name = (r"(?:(?:global|us|eu|apac|ca|au|jp|us-gov)\.)?anthropic\.claude-"
            + family + r"-5-5(?:-\d{8})?(?:-v\d+)?(?::\d+)?")
    arn = (r"arn:aws(?:-us-gov|-cn)?:bedrock:[a-z0-9-]+:(?:\d{12})?:"
           r"(?:foundation-model|inference-profile|application-inference-profile)/")
    return re.fullmatch(r"(?:" + arn + r")?" + name, model, flags=re.ASCII) is not None


def haiku_55(model):
    return _model_55(model, "haiku")


def require_output_weight(config):
    """Paid quota accounting needs an explicit model weight, including after resume."""
    if config.bedrock_output_burndown is None:
        raise ValueError("Paid Bedrock rounds require an explicit output burndown weight.")
    if _model_55(config.model, "opus") and config.bedrock_output_burndown != 10:
        raise ValueError("Bedrock Opus 5.5 requires output burndown weight 10.")
    if fable_52(config.model) and config.bedrock_output_burndown != 10:
        raise ValueError("Bedrock Fable 5.2 requires output burndown weight 10.")


def endpoint(region):
    """Commercial AWS runtime only; no configurable credential destination."""
    if not isinstance(region, str) or not _REGION.fullmatch(region):
        raise ValueError("Bedrock requires an explicit commercial AWS region.")
    return f"https://bedrock-runtime.{region}.amazonaws.com"


def require_source(source, access_name, secret_name):
    if (source != "environment" or not isinstance(access_name, str)
            or not isinstance(secret_name, str) or not _NAME.fullmatch(access_name)
            or not _NAME.fullmatch(secret_name) or access_name == secret_name):
        raise ValueError(SOURCE_LINE)


class Credentials:
    """In-memory signing closure. Normal representations and serialization reveal nothing."""

    __slots__ = ("_authorization", "matches")

    def __init__(self, access_key, secret_key):
        if any(not isinstance(v, str) or not v or any(not 33 <= ord(c) <= 126 for c in v)
               for v in (access_key, secret_key)):
            raise ValueError("Bedrock credential input is invalid.")

        def authorization(string_to_sign, date, region, service, signed_headers):
            key = ("AWS4" + secret_key).encode("ascii")
            for part in (date, region, service, "aws4_request"):
                key = hmac.new(key, part.encode("ascii"), hashlib.sha256).digest()
            signature = hmac.new(key, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
            scope = f"{date}/{region}/{service}/aws4_request"
            return (f"AWS4-HMAC-SHA256 Credential={access_key}/{scope}, "
                    f"SignedHeaders={signed_headers}, Signature={signature}")

        self._authorization = authorization
        self.matches = lambda value: any(hmac.compare_digest(value.encode("utf-8"), item.encode("ascii"))
                                         for item in (access_key, secret_key))

    def __repr__(self):
        return "BedrockCredentials(redacted)"

    def __reduce__(self):
        raise TypeError("Bedrock credentials cannot be serialized.")

    @classmethod
    def from_environment(cls, config, redactor):
        require_model_name(config.model)
        if config.provider == "bedrock-chat-completions":
            from synthicu.runner.bedrock_chat import validate_settings

            validate_settings(config)
        require_source(config.bedrock_credential_source, config.bedrock_access_key_id_env,
                       config.bedrock_secret_access_key_env)
        # The only two lookups. No default AWS names, profile, metadata, SDK or refresh path.
        access = credential(config.bedrock_access_key_id_env, redactor)
        secret = credential(config.bedrock_secret_access_key_env, redactor)
        return cls(access, secret)


def register_credentials(config, redactor, scorer):
    """Register the complete explicit pair before any output, preserving scorer separation."""
    credentials = Credentials.from_environment(config, redactor)
    if credentials.matches(scorer):
        raise ValueError("provider and scorer credentials must be different")
    return credentials


def require_paid_round(config, admitted):
    """Native construction is private to the already admitted paid-round path.

    run_round supplies its effective configuration only after opening the frozen
    spend record, verifying both commitments and applying the remaining cap.
    No file, credential or environment lookup occurs in this additional gate.
    """
    if admitted is None or admitted.provider != "anthropic-bedrock" or admitted.freeze_round_plan:
        raise ValueError("Bedrock native transport requires the admitted paid-round path.")
    admitted.require_round_setup()
    require_model_name(config.model)
    require_output_weight(config)
    if any(getattr(config, name) is None for name in (
            "input_price", "output_price", "cache_read_price", "cache_write_price")):
        raise ValueError("Bedrock native transport requires all four model prices.")
    if any(getattr(config, name) is None for name in (
            "max_cost_usd", "tokens_per_minute")):
        raise ValueError("Bedrock native transport requires explicit spend and rate limits.")
    if config.input_tokens_per_minute is not None or config.output_tokens_per_minute is not None:
        raise ValueError("Bedrock requires one combined tokens_per_minute budget.")
    # An episode must retain the route, price and bounded-budget declarations
    # of the effective config admitted by run_round, not the pre-ledger cap.
    fields = ("provider", "round_id", "id_key_env", "model", "base_url", "bedrock_region",
              "bedrock_credential_source", "bedrock_access_key_id_env", "bedrock_secret_access_key_env",
              "input_price", "output_price", "cache_read_price", "cache_write_price",
              "max_cost_usd", "requests_per_minute", "tokens_per_minute", "bedrock_output_burndown",
              "billing_stop_codes",
              "input_tokens_per_minute", "output_tokens_per_minute", "max_output_tokens",
              "long_context_tokens", "long_input_price", "long_output_price",
              "long_cache_read_price", "long_cache_write_price")
    if any(getattr(config, name) != getattr(admitted, name) for name in fields):
        raise ValueError("Bedrock episode differs from its admitted paid-round configuration.")


def require_five_minute_cache(payload):
    """The scalar cache-write price covers five minutes only. Refuse other durations.

    Inspect protocol block markers, never tool input/schema or user text.
    The wire default omits ttl; an explicit five-minute marker is equivalent.
    """
    blocks = list(payload.get("tools", []))
    system = payload.get("system", [])
    if isinstance(system, list):
        blocks.extend(system)
    for message in payload.get("messages", []):
        content = message.get("content", [])
        if isinstance(content, list):
            blocks.extend(content)
    for block in blocks:
        if isinstance(block, dict) and "cache_control" in block:
            marker = block["cache_control"]
            if not isinstance(marker, dict) or marker.get("ttl", "5m") != "5m":
                raise ValueError("Bedrock cache-write prices cover five-minute entries only.")


def sign_headers(method, url, body, credentials, *, region, service="bedrock", now=None, headers=None):
    """Sign the exact wire bytes, without retaining the canonical request or signing key.

    The input URL is already wire-encoded. SigV4's normal (non-S3) canonical
    URI encodes that path once more. InvokeModel puts the model ID in one segment.
    The S3 GET example used in tests has no escaped path characters.
    """
    when = now if now is not None else datetime.now(timezone.utc)
    if when.tzinfo is None or when.utcoffset() is None:
        raise ValueError("SigV4 requires a timezone-aware timestamp.")
    timestamp = when.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
        raise ValueError("Invalid SigV4 destination.")
    values = {str(k).lower(): " ".join(str(v).split()) for k, v in (headers or {}).items()}
    if "authorization" in values:
        raise ValueError("SigV4 does not accept an existing authorization header.")
    digest = hashlib.sha256(body).hexdigest()
    values.update({"host": parsed.netloc, "x-amz-date": timestamp, "x-amz-content-sha256": digest})
    names = ";".join(sorted(values))
    canonical_headers = "".join(f"{name}:{values[name]}\n" for name in sorted(values))
    query = "&".join(f"{k}={v}" for k, v in sorted(
        (quote(k, safe="-_.~"), quote(v, safe="-_.~"))
        for k, v in parse_qsl(parsed.query, keep_blank_values=True)))
    canonical = "\n".join((method.upper(), quote(parsed.path or "/", safe="/-_.~"), query,
                            canonical_headers, names, digest))
    date = timestamp[:8]
    scope = f"{date}/{region}/{service}/aws4_request"
    to_sign = "\n".join(("AWS4-HMAC-SHA256", timestamp, scope,
                         hashlib.sha256(canonical.encode("utf-8")).hexdigest()))
    values["authorization"] = credentials._authorization(to_sign, date, region, service, names)
    # httpx's normal repr masks Authorization (which contains the access-key ID).
    return httpx.Headers(values)


def invocation_url(base_url, model):
    if not isinstance(model, str) or not model or "PENDING" in model.upper():
        raise ValueError(PENDING_LINE)
    if model in (".", ".."):
        raise ValueError("Invalid Bedrock model identifier.")
    require_model_name(model)
    # No path, query or fragment injection, including inference-profile ARN slashes.
    return base_url + "/model/" + quote(model, safe="") + "/invoke"


STOP_LINES = {
    "bedrock-authentication": "Bedrock arm stopped: bedrock-authentication.",
    "bedrock-permission": "Bedrock arm stopped: bedrock-permission.",
    "bedrock-model-unavailable": "Bedrock arm stopped: bedrock-model-unavailable.",
    "bedrock-billing": "Bedrock arm stopped: bedrock-billing.",
    "bedrock-quota": "Bedrock arm stopped: bedrock-quota.",
}


def stop_line(reason):
    return STOP_LINES.get(reason) if isinstance(reason, str) else None


STOP_CODES = {
    "AccessDeniedException": "bedrock-permission",
    "NotAuthorized": "bedrock-permission",
    "InvalidClientTokenId": "bedrock-authentication",
    "UnrecognizedClientException": "bedrock-authentication",
    "ExpiredTokenException": "bedrock-authentication",
    "IncompleteSignature": "bedrock-authentication",
    "InvalidSignatureException": "bedrock-authentication",
    "SignatureDoesNotMatch": "bedrock-authentication",
    "RequestExpired": "bedrock-authentication",
    "MissingAuthenticationToken": "bedrock-authentication",
    "FTUFormNotFilled": "bedrock-model-unavailable",
    "OptInRequired": "bedrock-model-unavailable",
    "ResourceNotFoundException": "bedrock-model-unavailable",
    "MPAgreementBeingCreated": "bedrock-model-unavailable",
    "ServiceQuotaExceededException": "bedrock-quota",
    "billing_error": "bedrock-billing",
}
INVALID_CODES = frozenset({"invalid_request_error", "ValidationException", "ValidationError"})
RETRY_CODES = frozenset({"ThrottlingException"})
_KNOWN_CODES = STOP_CODES.keys() | INVALID_CODES | RETRY_CODES


def error_codes(data, headers):
    """Read code fields only. Unknown strings never escape this boundary."""
    candidates = [headers.get("x-amzn-errortype")]
    if isinstance(data, dict):
        candidates.extend((data.get("__type"), data.get("code")))
        error = data.get("error")
        if isinstance(error, dict):
            candidates.append(error.get("type"))
    known = []
    for candidate in candidates:
        if isinstance(candidate, str):
            code = candidate.rsplit("#", 1)[-1].split(":", 1)[0]
            if code in _KNOWN_CODES:
                known.append(code)
    return known


def declared_code(data, headers, declared):
    """True when a code field exactly equals a code the round declared before the freeze."""
    if not declared:
        return False
    candidates = [headers.get("x-amzn-errortype")]
    if isinstance(data, dict):
        candidates.extend((data.get("__type"), data.get("code")))
        error = data.get("error")
        if isinstance(error, dict):
            candidates.append(error.get("type"))
    return any(isinstance(candidate, str) and candidate.rsplit("#", 1)[-1].split(":", 1)[0] in declared
               for candidate in candidates)


def error_action(status, data, headers):
    """Fixed stop reason, invalid-request marker, retry marker, or ordinary failure."""
    codes = error_codes(data, headers)
    for code in codes:
        if code in STOP_CODES:
            return STOP_CODES[code]
    if status in (401, 402, 403):
        return {401: "bedrock-authentication", 402: "bedrock-billing", 403: "bedrock-permission"}[status]
    if status == 400 and any(code in INVALID_CODES for code in codes):
        return "invalid-request"
    if any(code in RETRY_CODES for code in codes):
        return "retry"
    return None
