"""Non-secret run settings. Credentials are read separately from the environment."""

from __future__ import annotations

import ipaddress
import json
import re
from collections.abc import Mapping
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_serializer, model_validator

from synthicu.runner import bedrock_chat
from synthicu.runner import azure

from synthicu.runner.bedrock import endpoint as bedrock_endpoint, require_source as require_bedrock_source
from synthicu.runner.bedrock import haiku_55 as bedrock_haiku_55
from synthicu.runner.bedrock import require_output_weight as require_bedrock_weight
from synthicu.runner import gemini
from synthicu.runner.bedrock import require_model_name as require_bedrock_model_name

# One fixed line when a private round module is missing from the public tree.
ROUND_REFUSAL = "round commands are not part of the public release"

try:
    from synthicu.runner.round_plan import RoundPlan
except ModuleNotFoundError as exc:
    # The public tree leaves round planning out, as its release allowlist sets. RunConfig is a pydantic model, which needs the
    # field's type at run time, so the import cannot move under TYPE_CHECKING. Instead a stand-in refuses any plan, and a
    # config without one runs as before. Where the module is present, this branch never runs.
    if exc.name != "synthicu.runner.round_plan":
        raise

    class RoundPlan(BaseModel):
        """Public release stand-in: no round plan validates."""

        @model_validator(mode="before")
        @classmethod
        def refuse(cls, value):
            raise ValueError(ROUND_REFUSAL)


def private_round(module: str, name: str):
    """A round function from a private module. The public tree leaves round code out, so there the command stops
    with one fixed line before any private import, not a traceback. Where the module is present, it imports as before."""
    import importlib

    try:
        return getattr(importlib.import_module("synthicu.runner." + module), name)
    except ModuleNotFoundError as exc:
        if exc.name != "synthicu.runner." + module:
            raise
        raise SystemExit(ROUND_REFUSAL) from None


DEFAULT_MODELS = {"mock": "scripted", "openai": "gpt-6-astra", "anthropic": "claude-opus-5-5",
                  "anthropic-bedrock": "PENDING", "google-gemini": "PENDING",
                  "bedrock-chat-completions": "PENDING", "azure-openai": "PENDING"}
DEFAULT_URLS = {"openai": "https://api.openai.com/v1", "anthropic": "https://api.anthropic.com/v1",
                "google-gemini": gemini.BASE_URL,
                "azure-openai": "https://pending.openai.azure.com/openai/v1"}

# The spend guard's two ledgers.
# Change the two values here only.
# In-flight and held-uncertain requests count at this share of their reservation
# in the expected ledger, which must stay at or under the cap.
SPEND_EXPECTED_RATIO = 0.30
SPEND_EXPECTED_RATIO_RANGE = (0.05, 1.0)
# The hard ledger counts them in full and must stay at or under the cap plus
# this allowance: the most an arm's true bill can pass its cap, per invocation.
SPEND_OVERSHOOT_USD = 5.00
SPEND_OVERSHOOT_MAX_USD = 25.00

# A 429 or throttling refusal has its own retry
# budget, apart from `retries`. An arm stops on rate only after real exhaustion,
# not a few seconds' blip. OpenAI Flex answers capacity shortfalls with 429, so
# it waits longer. A hint (Retry-After or retry-after-ms) is honoured up to
# RATE_HINT_CAP_SECONDS; without one the wait is 2 s, doubling, at most 60 s.
RATE_RETRIES = 6
RATE_RETRIES_FLEX = 8
RATE_HINT_CAP_SECONDS = 120.0
RATE_BACKOFF_FIRST_SECONDS = 2.0
RATE_BACKOFF_MAX_SECONDS = 60.0

# These controls may change on resume, with an entry in run.json. They do not
# change the model's scaffold, action/token limits or scored task selection.
# The two spend-guard settings above are deliberately not here: they are in
# the run identity, so changing either changes the run id.
OPERATIONAL_FIELDS = frozenset({
    "workers", "requests_per_minute", "tokens_per_minute", "input_tokens_per_minute",
    "output_tokens_per_minute", "expected_output_tokens", "rate_wait_timeout", "max_cost_usd",
    "bedrock_output_burndown",
})


# OpenAI's function-calling guide, opened 22 October 2026: "GPT-6 Astra and GPT-6.1
# Sol require the Responses API for tool calling." This runner sends
# both through it, so every OpenAI model of the round runs the same loop.
RESPONSES_MODELS = ("gpt-6-astra", "gpt-6.1-sol")


def named(model, names):
    """The model is one of these names or a dated snapshot of one."""
    return any(model == name or model.startswith(name + "-20") for name in names)


# Bedrock cross-region inference profile prefixes ("us.anthropic...", "global.xai...").
BEDROCK_REGION_PREFIXES = ("global", "us", "us-gov", "eu", "apac", "ca", "au", "jp", "in")
_BEDROCK_ARN = re.compile(r"arn:aws(?:-us-gov|-cn)?:bedrock:[a-z0-9-]*:(?:\d{12})?:"
                          r"(?:foundation-model|inference-profile)/(?P<model>.+)", flags=re.ASCII)


def model_key(provider, model):
    """One paid model's canonical key: two spellings of one model share it.

    OpenAI: the price-row name that named() resolves an alias or a dated snapshot
    to (the model id itself when no row matches). Bedrock: the model id without a
    cross-region prefix such as "us.", read from inside a foundation-model or
    inference-profile ARN. All in lower case, so a change of case is the same
    model. A key that cannot be made refuses.
    """
    if not isinstance(provider, str) or not isinstance(model, str) or not model.strip():
        raise ValueError("no canonical model key: the model is not named")
    key = model.strip().lower()
    if provider == "openai":
        key = next((name for name in PRICES if named(key, (name,))), key)
    elif provider in ("anthropic-bedrock", "bedrock-chat-completions"):
        matched = _BEDROCK_ARN.fullmatch(key)
        if matched:
            key = matched["model"]
        prefix, dot, rest = key.partition(".")
        if dot and prefix in BEDROCK_REGION_PREFIXES:
            key = rest
        if not key or key in BEDROCK_REGION_PREFIXES:
            raise ValueError("no canonical model key: the Bedrock model id is empty")
    return key


# OpenAI's prices in US dollars per million tokens, by service tier, from its pricing page
# opened on 22 October 2026. "default" is the Standard table. "flex" is the Flex table,
# which bills at Batch rates and is in beta (OpenAI's Flex guide). Flex is used
# only if the pilot is clean: the pilot tests Flex first, and round one
# keeps it only if the pilot shows no more failed or stalled episodes than the Standard
# tier; until then it is never the default. Cache writes are at the 30-minute rate. "Short
# context: <=272K input tokens. Long context: >272K input tokens." A long request pays the
# long rates on every token. Reasoning tokens are output tokens.
PRICES = {
    "gpt-6-astra": {
        "default": {"input_price": 10.0, "output_price": 50.0, "cache_read_price": 1.0, "cache_write_price": 12.5,
                    "long_context_tokens": 272_000, "long_input_price": 20.0, "long_output_price": 75.0,
                    "long_cache_read_price": 2.0, "long_cache_write_price": 25.0},
        "flex": {"input_price": 5.0, "output_price": 25.0, "cache_read_price": 0.5, "cache_write_price": 6.25,
                 "long_context_tokens": 272_000, "long_input_price": 10.0, "long_output_price": 37.5,
                 "long_cache_read_price": 1.0, "long_cache_write_price": 12.5},
    },
    "gpt-6.1-sol": {
        "default": {"input_price": 2.0, "output_price": 10.0, "cache_read_price": 0.1, "cache_write_price": 2.5,
                    "long_context_tokens": 272_000, "long_input_price": 4.0, "long_output_price": 15.0,
                    "long_cache_read_price": 0.2, "long_cache_write_price": 5.0},
        "flex": {"input_price": 1.0, "output_price": 5.0, "cache_read_price": 0.05, "cache_write_price": 1.25,
                 "long_context_tokens": 272_000, "long_input_price": 2.0, "long_output_price": 7.5,
                 "long_cache_read_price": 0.1, "long_cache_write_price": 2.5},
    },
}
LONG_FIELDS = ("long_context_tokens", "long_input_price", "long_output_price", "long_cache_read_price",
               "long_cache_write_price")
PRICE_FIELDS = ("input_price", "output_price", "cache_read_price", "cache_write_price") + LONG_FIELDS

# These identify candidate models, not an authorised roster or a recorded rate set.
# None means PENDING. Implicit caching has no cache-write/storage charge.
GEMINI_PRICES = {model: {**dict.fromkeys(PRICE_FIELDS), "cache_write_price": 0.0,
                        "long_cache_write_price": 0.0}
                 for model in ("gemini-4-carbon", "gemini-4-argon")}
# Azure records are keyed by deployment name and deployment type. Neither is an
# account fact until recorded privately; direct OpenAI prices never fill them.
AZURE_PRICES = {"PENDING": {"PENDING": dict.fromkeys(PRICE_FIELDS)}}


def price_defaults(provider, model, base_url, service_tier="default"):
    """The PRICES row of a model and tier at OpenAI's URL, or nothing for any other."""
    if provider == "google-gemini" and base_url == DEFAULT_URLS["google-gemini"]:
        return dict(GEMINI_PRICES.get(model, {}))
    if provider == "openai" and base_url == DEFAULT_URLS["openai"]:
        for name, tiers in PRICES.items():
            if named(model, (name,)):
                return dict(tiers.get(service_tier, {}))
    return {}


def rate_defaults(provider, model, base_url):
    """Published standard profiles checked 20 October 2026; see docs/RUNNER.md.

    Account, project and Evaluation limits may be lower. Unknown models and
    compatible endpoints require explicit limits for a round.
    """
    def known(names):
        return named(model, names)

    if provider == "openai" and base_url == DEFAULT_URLS["openai"]:
        if known(("gpt-6-astra", "gpt-6-sol", "gpt-6.1-sol", "gpt-6-terra")):
            return {"requests_per_minute": 5000, "tokens_per_minute": 1_000_000}
    if provider == "anthropic" and base_url == DEFAULT_URLS["anthropic"]:
        if known(("claude-fable-5", "claude-fable-5-1", "claude-mythos-5", "claude-mythos-5-1")):
            return {"requests_per_minute": 1000, "input_tokens_per_minute": 500_000,
                    "output_tokens_per_minute": 100_000}
        if known(("claude-opus-4-5", "claude-opus-4-6", "claude-opus-4-7", "claude-opus-4-8",
                  "claude-opus-5", "claude-opus-5-5", "claude-sonnet-4-5", "claude-sonnet-4-6",
                  "claude-sonnet-5", "claude-sonnet-5-5", "claude-haiku-4-5", "claude-haiku-5-5")):
            return {"requests_per_minute": 1000, "input_tokens_per_minute": 2_000_000,
                    "output_tokens_per_minute": 400_000}
    return {}


def check_url(value: str) -> str:
    """Credentials must not be embedded in URLs. Plain HTTP is for loopback only."""
    u = urlsplit(value)
    try:
        local = u.hostname == "localhost" or ipaddress.ip_address(u.hostname or "").is_loopback
    except ValueError:
        local = False
    if (not u.hostname or u.username or u.password or u.query or u.fragment
            or u.scheme not in ("http", "https") or (u.scheme == "http" and not local)):
        raise ValueError("use an HTTPS URL (or loopback HTTP), without credentials, query or fragment")
    return value.rstrip("/")


# Routes with a platform content filter in front of the model.
PLATFORM_FILTER_ROUTES = ("azure-openai", "google-gemini")
PLATFORM_FILTER_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")


def require_platform_filter(config):
    """A paid round on a filtered route records its filter setting."""
    value = config.platform_filter
    if not isinstance(value, str) or not value.strip() or "PENDING" in value.upper():
        raise ValueError("Paid rounds on this route require platform_filter, the filter setting the run uses.")


class ScriptedMessage(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    after_tool_result: int = Field(ge=0)  # 0: after the brief; otherwise the 1-based result count
    content: str = Field(min_length=1)


class ExplicitAPIKeyRequired(ValueError):
    def __init__(self):
        super().__init__("Paid runs require an explicit --api-key-env.")


class RouteConfigurationError(ValueError):
    """Input-free diagnostics at a native route's public configuration boundary."""

    route = "Route"

    def __init__(self, errors):
        self._errors = tuple(errors)
        details = "; ".join((".".join(location) + " " if location else "") + "(" + kind + ")"
                            for location, kind in self._errors)
        super().__init__(self.route + " configuration invalid: " + details)

    def errors(self, **kwargs):
        return [{"loc": location, "type": kind, "msg": "Invalid configuration field."}
                for location, kind in self._errors]

    def json(self, **kwargs):
        return json.dumps(self.errors())


class GeminiConfigurationError(RouteConfigurationError):
    route = "Gemini"


class BedrockChatConfigurationError(RouteConfigurationError):
    route = "Bedrock Chat"


class AzureConfigurationError(RouteConfigurationError):
    route = "Azure"


_URL_MESSAGE = "use an HTTPS URL (or loopback HTTP), without credentials, query or fragment"
# One shared boundary for every native route. Each
# route names its error class and the fixed messages it maps to a safe field.
SAFE_CONFIG_ROUTES = {
    "google-gemini": (GeminiConfigurationError, {
        _URL_MESSAGE: (("base_url",), "url_invalid"),
        "Gemini base_url must be the fixed HTTPS v1beta endpoint.": (("base_url",), "url_invalid"),
        "Invalid Gemini model identifier.": (("model",), "model_identifier_invalid"),
        gemini.THINKING_LEVEL_REFUSED: (("reasoning_effort",), "thinking_level_invalid"),
    }),
    "azure-openai": (AzureConfigurationError, {
        _URL_MESSAGE: (("base_url",), "url_invalid"),
        "Azure requires an HTTPS resource endpoint ending in /openai/v1.": (("base_url",), "url_invalid"),
        "Azure requires a valid deployment name.": (("model",), "deployment_invalid"),
    }),
    "bedrock-chat-completions": (BedrockChatConfigurationError, {
        _URL_MESSAGE: (("base_url",), "url_invalid"),
        "Bedrock base_url must match the configured region's runtime endpoint.": (("base_url",), "url_invalid"),
    }),
}


class _RunConfigMeta(type(BaseModel)):
    def __call__(cls, *args, **kwargs):
        # The constructor is a public boundary too. Pydantic's hide-input option
        # hides display text but leaves raw input in ValidationError.errors().
        # Existing routes keep Pydantic's original diagnostics unchanged.
        construct = super().__call__
        return cls._safe_route_validation(lambda: construct(*args, **kwargs), kwargs.get("provider"))


class RunConfig(BaseModel, metaclass=_RunConfigMeta):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False, hide_input_in_errors=True)

    @classmethod
    def _safe_route_validation(cls, validate, provider):
        route = SAFE_CONFIG_ROUTES.get(provider) if isinstance(provider, str) else None
        if route is None:
            return validate()
        failure, known = route
        errors = [((), "value_error")]
        try:
            return validate()
        except ValidationError as error:
            errors = []
            for item in error.errors(include_input=False, include_context=False, include_url=False):
                location = tuple(name for name in item["loc"] if isinstance(name, str) and name in cls.model_fields)
                kind = item["type"]
                if not isinstance(kind, str) or not re.fullmatch(r"[a-z_]+", kind):
                    kind = "value_error"
                safe = known.get(item["msg"].removeprefix("Value error, "))
                errors.append(safe or (location, kind))
        except ValueError:
            pass
        # Raising outside the handler also detaches the source exception, whose
        # Pydantic input metadata can contain a rejected credential-bearing URL.
        raise failure(errors)

    @classmethod
    def model_validate(cls, obj, *args, **kwargs):
        validate = super().model_validate
        selected = (obj.get("provider") if isinstance(obj, Mapping) else
                    getattr(obj, "provider", None) if isinstance(obj, cls) or kwargs.get("from_attributes") else None)
        return cls._safe_route_validation(lambda: validate(obj, *args, **kwargs), selected)

    @classmethod
    def model_validate_strings(cls, obj, *args, **kwargs):
        validate = super().model_validate_strings
        return cls._safe_route_validation(lambda: validate(obj, *args, **kwargs),
                                          obj.get("provider") if isinstance(obj, Mapping) else None)

    @classmethod
    def model_validate_json(cls, data, *args, **kwargs):
        validate = super().model_validate_json
        try:
            settings = json.loads(data)
        except (ValueError, TypeError):
            # Even malformed JSON can identify a route, including by escaped
            # names. Do not echo its raw input while reporting a syntax failure.
            text = data.decode("utf-8", errors="replace") if isinstance(data, (bytes, bytearray)) else data
            selected = None
            if isinstance(text, str):
                token = r'"(?:[^"\\]|\\.)*"'
                for pair in re.finditer(r'(' + token + r')\s*:\s*(' + token + r')', text):
                    try:
                        if json.loads(pair[1]) == "provider" and json.loads(pair[2]) in SAFE_CONFIG_ROUTES:
                            selected = json.loads(pair[2])
                    except ValueError:
                        continue
                    if selected:
                        break
        else:
            selected = settings.get("provider") if isinstance(settings, dict) else None
        return cls._safe_route_validation(lambda: validate(data, *args, **kwargs), selected)

    episode_type: Literal["single", "rolling"] = "single"
    window_checkpoints: Literal[12] = 12  # four-hour checkpoints through hour 48
    provider: Literal["mock", "openai", "anthropic", "anthropic-bedrock", "google-gemini",
                      "bedrock-chat-completions", "azure-openai"] = "mock"
    model: str | None = None
    base_url: str | None = None
    api_key_env: str | None = None
    bedrock_region: str | None = None
    bedrock_credential_source: Literal["environment"] | None = None
    bedrock_access_key_id_env: str | None = None
    bedrock_secret_access_key_env: str | None = None
    bedrock_output_burndown: int | None = Field(default=None, ge=1)
    bedrock_cache_reads_excluded: bool | None = None
    cohort: str = "data/dev"
    tasks: str | None = None
    server_url: str | None = None
    # Required for remote resume: an operator-supplied version for the immutable served dataset.
    server_revision: str | None = None
    out: str = "data/runs/mock"
    resume: bool = False
    families: list[str] = Field(default_factory=list)
    split: str | None = "test"
    per_family: int | None = Field(default=1, ge=1)
    seed: int = 20261007
    workers: int = Field(default=8, ge=1, le=64)
    requests_per_minute: int | None = Field(default=None, ge=1)
    tokens_per_minute: int | None = Field(default=None, ge=1)
    input_tokens_per_minute: int | None = Field(default=None, ge=1)
    output_tokens_per_minute: int | None = Field(default=None, ge=1)
    expected_output_tokens: int = Field(default=1024, ge=1)
    rate_wait_timeout: float = Field(default=600.0, gt=0)
    max_tool_calls: int = Field(default=40, ge=1, le=500)
    max_turns: int = Field(default=40, ge=1)
    max_tokens: int = Field(default=1000000, ge=1)
    max_output_tokens: int = Field(default=32000, ge=1)
    max_seconds: float = Field(default=1800.0, gt=0)
    request_timeout: float = Field(default=600.0, gt=0)
    retries: int = Field(default=3, ge=0, le=10)
    # The 429 budget. Unset: RATE_RETRIES, or RATE_RETRIES_FLEX for an OpenAI Flex arm.
    rate_retries: int | None = Field(default=None, ge=0, le=20)
    backoff_seconds: float = Field(default=1.0, ge=0, le=60)
    temperature: float | None = Field(default=None, ge=0, le=2)
    reasoning_effort: str | None = None
    # User-supplied rates avoid silently applying stale prices to custom models/endpoints.
    input_price: float | None = Field(default=None, ge=0)
    output_price: float | None = Field(default=None, ge=0)
    cache_read_price: float | None = Field(default=None, ge=0)
    cache_write_price: float | None = Field(default=None, ge=0)
    # A request with more input tokens than long_context_tokens pays the long rates.
    long_context_tokens: int | None = Field(default=None, ge=1)
    long_input_price: float | None = Field(default=None, ge=0)
    long_output_price: float | None = Field(default=None, ge=0)
    long_cache_read_price: float | None = Field(default=None, ge=0)
    long_cache_write_price: float | None = Field(default=None, ge=0)
    max_cost_usd: float | None = Field(default=None, ge=0)
    spend_expected_ratio: float = Field(default=SPEND_EXPECTED_RATIO, ge=SPEND_EXPECTED_RATIO_RANGE[0],
                                        le=SPEND_EXPECTED_RATIO_RANGE[1])
    spend_overshoot_usd: float = Field(default=SPEND_OVERSHOOT_USD, ge=0, le=SPEND_OVERSHOOT_MAX_USD)
    prompt_caching: bool = True  # Anthropic: explicit 5-minute breakpoints; OpenAI Responses: 30-minute implicit
    # The OpenAI API for this model. Unset: Responses for RESPONSES_MODELS at OpenAI's
    # URL, else Chat Completions. The resolved value is part of the run identity.
    openai_api: Literal["chat_completions", "responses"] | None = None
    # Responses API only: the reasoning items from earlier turns the model may use. Always
    # sent, never left to the API default. The leaderboard runs set all_turns.
    reasoning_context: Literal["current_turn", "all_turns"] | None = None
    # OpenAI only: the service tier sent with every request, which sets the price. Unset:
    # "default" (the Standard table) at OpenAI's URL; nothing for compatible endpoints.
    service_tier: Literal["default", "flex"] | None = None
    # Compatibility switches for the pilot, never automatic fallback to another model.
    openai_output_field: Literal["max_completion_tokens", "max_tokens"] = "max_completion_tokens"
    openai_send_store: bool = True
    openai_send_parallel: bool = True
    # Compatible endpoints only (provider openai at another URL): the provider's own
    # exhausted-balance codes that stop the arm. HTTP 402 always stops it. A paid round
    # on a compatible endpoint must declare the list, even if empty. Omitted when unset.
    billing_stop_codes: list[str] | None = Field(default=None, max_length=16)
    # The platform content filter this route ran under, for the
    # commitment. Azure: the deployment's content-filter policy name, declared by
    # the operator (the request never names it). Gemini: gemini.SAFETY_SETTINGS_SENT,
    # what the route sends. Required for a paid round on those routes, refused on
    # every other route, and omitted from settings when unset.
    platform_filter: str | None = None
    round_id: str | None = None
    # Frozen in run identity, including when disabled.
    series: bool = False
    round_plan: RoundPlan | None = None
    # Recorded spend already charged against this tier, not extra allowances.
    pilot_spend_usd: float = Field(default=0.0, ge=0)
    preview_spend_usd: float = Field(default=0.0, ge=0)
    # Explicit freeze writes a new private spend record, without any episodes.
    freeze_round_plan: bool = False
    round_spend_record: str | None = None
    # Set for a round, so every process/model serves the same opaque row ids.
    id_key_env: str | None = None
    mock_script: str | None = None
    user_messages: str | None = None

    @model_validator(mode="after")
    def complete(self):
        if self.round_plan is not None:
            tier = self.round_plan.tiers[self.round_plan.tier]
            if self.server_url or self.resume:
                raise ValueError("round plans need a new run over a managed local cohort")
            if self.round_plan.part_two is not None and not self.tasks:
                raise ValueError("a follow-on round reads the task file written for it; set tasks")
            if self.episode_type == "rolling" and not tier.rolling.enabled:
                raise ValueError("episode_type rolling conflicts with the disabled round rolling setting")
            if tier.rolling.enabled and self.max_tool_calls < 2:
                raise ValueError("round rolling needs a reading action and a submission")
            for field in ("split", "per_family"):
                if field not in self.model_fields_set:
                    setattr(self, field, None)
            if self.families or self.split is not None or self.per_family is not None:
                raise ValueError("round plans select the full inventory without task filters")
            if self.round_plan.pilot and self.pilot_spend_usd:
                raise ValueError("a pilot cannot deduct its own completed pilot spend")
            cap = self.round_plan.pilot_max_cost_usd if self.round_plan.pilot else tier.max_cost_usd
            if self.pilot_spend_usd + self.preview_spend_usd > cap:
                raise ValueError("recorded pilot and preview spend exceeds the selected cap")
        if self.freeze_round_plan:
            if (self.round_plan is None or self.provider != "mock" or self.max_cost_usd != 0.0
                    or self.round_spend_record is not None):
                raise ValueError("freezing needs a zero-cost mock plan and no existing spend record")
        if self.round_plan is None and self.episode_type == "rolling":
            if self.max_tool_calls < 2:
                raise ValueError("rolling max_tool_calls must be at least 2: one reading action and one submission")
            for field in ("split", "per_family"):
                if field not in self.model_fields_set:
                    setattr(self, field, None)
            if self.families or self.split is not None or self.per_family is not None:
                raise ValueError("rolling runs select every stay; use all splits and all tasks without family filters")
            if self.server_url or self.tasks:
                raise ValueError("rolling runs need a managed visible cohort, without a single-time task file")
        self.model = self.model or DEFAULT_MODELS[self.provider]
        if self.round_plan and self.provider == "openai":
            for name, profile in self.round_plan.openai_models.items():
                if named(self.model, (name,)):
                    self.service_tier = self.service_tier or profile.service_tier
                    self.reasoning_context = self.reasoning_context or profile.reasoning_context
        if self.provider != "mock":
            if self.provider in ("anthropic-bedrock", "bedrock-chat-completions"):
                if self.provider == "anthropic-bedrock":
                    require_bedrock_model_name(self.model)
                destination = bedrock_endpoint(self.bedrock_region)
                if self.base_url is not None and self.base_url != destination:
                    raise ValueError("Bedrock base_url must match the configured region's runtime endpoint.")
                if self.api_key_env is not None:
                    raise ValueError("Bedrock uses its explicit named AWS credential source, not api_key_env.")
                self.base_url = destination
            else:
                self.base_url = check_url(self.base_url or DEFAULT_URLS[self.provider])
            if self.provider == "google-gemini":
                gemini.endpoint(self.base_url, self.model)
                if self.reasoning_effort is not None and self.reasoning_effort not in gemini.THINKING_LEVELS:
                    raise ValueError(gemini.THINKING_LEVEL_REFUSED)
            if self.provider == "azure-openai":
                azure.endpoint(self.base_url, self.model)
            # Keep an omitted key name absent through serialization/revalidation.
            # Configuration previews remain valid; paid entrypoints check it.
            for key, value in rate_defaults(self.provider, self.model, self.base_url).items():
                if getattr(self, key) is None:
                    setattr(self, key, value)
        if self.provider not in ("anthropic-bedrock", "bedrock-chat-completions") and any(value is not None for value in (
                self.bedrock_region, self.bedrock_credential_source,
                self.bedrock_access_key_id_env, self.bedrock_secret_access_key_env)):
            raise ValueError("Bedrock settings require the anthropic-bedrock provider.")
        official = self.provider == "openai" and self.base_url == DEFAULT_URLS["openai"]
        if self.billing_stop_codes is not None:
            if not (self.provider == "anthropic-bedrock" or (self.provider == "openai" and not official)):
                raise ValueError("billing_stop_codes applies to compatible endpoints and the Bedrock route only")
            if (len(set(self.billing_stop_codes)) != len(self.billing_stop_codes) or not all(
                    re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", code) for code in self.billing_stop_codes)):
                raise ValueError("billing_stop_codes must be distinct plain codes")
        if self.provider in ("openai", "azure-openai"):
            if self.openai_api is None:
                self.openai_api = ("responses" if self.provider == "azure-openai"
                                   or official and named(self.model, RESPONSES_MODELS) else "chat_completions")
            if self.provider == "azure-openai" and self.openai_api != "responses":
                raise ValueError("Azure requires the Responses API.")
            if self.openai_api == "responses":
                if self.openai_output_field != "max_completion_tokens":
                    raise ValueError("the Responses API takes max_output_tokens; openai_output_field is for Chat Completions")
                self.reasoning_context = self.reasoning_context or "all_turns"
        elif self.provider == "bedrock-chat-completions":
            self.openai_api = self.openai_api or "chat_completions"
        elif self.openai_api is not None:
            raise ValueError("openai_api applies to the openai provider only")
        if self.reasoning_context is not None and self.openai_api != "responses":
            raise ValueError("reasoning_context applies to the Responses API only")
        if self.provider in ("openai", "azure-openai"):
            if self.service_tier is None and official:
                self.service_tier = "default"
        elif self.provider == "bedrock-chat-completions":
            self.service_tier = self.service_tier or "default"
        elif self.service_tier is not None:
            raise ValueError("service_tier applies to the openai provider only")
        table = price_defaults(self.provider, self.model, self.base_url, self.service_tier)
        if not any(getattr(self, key) is not None for key in PRICE_FIELDS):
            # No price given: the table's row for the model and tier. Any given price replaces the row.
            for key, value in table.items():
                setattr(self, key, value)
        if self.server_url:
            self.server_url = check_url(self.server_url)
            if not self.server_revision:
                raise ValueError("remote runs need server_revision to identify the immutable dataset")
        if (self.input_price is None) != (self.output_price is None):
            raise ValueError("supply both input_price and output_price (USD per million tokens)")
        if self.provider == "mock":
            self.input_price = self.output_price = 0.0
            self.cache_read_price = self.cache_write_price = 0.0
        if self.provider == "google-gemini":
            # Implicit reads only: no cache resource, writes or storage charge.
            if self.cache_write_price is None:
                self.cache_write_price = 0.0
            if self.long_cache_write_price is None:
                self.long_cache_write_price = 0.0
            if self.cache_write_price != 0 or self.long_cache_write_price != 0:
                raise ValueError("Gemini implicit caching requires zero cache-write prices.")
        step = [getattr(self, key) for key in
                (LONG_FIELDS[:-1] if self.provider == "google-gemini" else LONG_FIELDS)]
        pending_gemini_preview = (self.provider == "google-gemini" and self.model == "PENDING"
                                  and self.long_context_tokens == 1_048_576
                                  and all(value is None for value in step[1:]))
        if not pending_gemini_preview and any(value is not None for value in step) and any(value is None for value in step):
            raise ValueError("a long-context step needs long_context_tokens and all four long rates")
        direct_haiku = (self.provider == "anthropic" and self.base_url == DEFAULT_URLS["anthropic"]
                        and self.model == "claude-haiku-5-5")
        if direct_haiku and self.long_context_tokens is not None:
            base = (self.input_price, self.output_price, self.cache_read_price, self.cache_write_price)
            long = (self.long_input_price, self.long_output_price, self.long_cache_read_price, self.long_cache_write_price)
            if (self.long_context_tokens != 100_000 or any(p is None for p in base)
                    or any(abs(actual - 5 * standard) > 1e-12 for actual, standard in zip(long, base))):
                raise ValueError("Direct Haiku long rates must be five times base above 100000 input tokens.")
        if self.max_cost_usd is not None and any(rate is None for rate in (
                self.input_price, self.output_price, self.cache_read_price, self.cache_write_price)):
            raise ValueError("a spend limit needs input, output, cache read and cache write prices")
        if self.round_id:
            if self.server_url:
                raise ValueError("rounds need a managed local environment to enforce the shared id key")
            if not self.id_key_env:
                raise ValueError("a round needs id_key_env, shared by every model")
            if self.split is not None or self.per_family is not None or self.families:
                raise ValueError("a round must select all tasks and all families")
            if self.provider != "mock":
                if self.max_cost_usd is None:
                    raise ValueError("a paid round needs an explicit spend limit")
                has_tokens = (self.tokens_per_minute is not None if self.provider in (
                                  "openai", "anthropic-bedrock", "google-gemini", "bedrock-chat-completions",
                                  "azure-openai") else
                              self.input_tokens_per_minute is not None and self.output_tokens_per_minute is not None)
                if (self.requests_per_minute is None and self.provider != "anthropic-bedrock") or not has_tokens:
                    raise ValueError("a paid round needs explicit provider rate limits")
                if official and named(self.model, RESPONSES_MODELS) and self.openai_api != "responses":
                    raise ValueError("a round sends GPT-6 Astra and GPT-6.1 Sol through the Responses API")
                if table.get("long_context_tokens") and self.long_context_tokens is None:
                    raise ValueError("this model has a long-context price step; a paid round needs its long rates")
        if self.provider == "anthropic-bedrock":
            if self.input_tokens_per_minute is not None or self.output_tokens_per_minute is not None:
                raise ValueError("Bedrock requires one combined tokens_per_minute budget, not separate input/output limits.")
            arn = self.model.split(":", 5)
            application_profile = (len(arn) == 6 and arn[0] == "arn" and arn[2] == "bedrock"
                                   and arn[5].startswith("application-inference-profile/"))
            if application_profile and self.long_context_tokens is None:
                raise ValueError("Bedrock application profiles require explicit validated long rates.")
            if "haiku" in self.model.lower():
                if not bedrock_haiku_55(self.model) and self.long_context_tokens is None:
                    raise ValueError("Unrecognised Bedrock Haiku name requires explicit validated long rates.")
            if ("haiku" in self.model.lower() or application_profile) and self.long_context_tokens is not None:
                base = (self.input_price, self.output_price, self.cache_read_price, self.cache_write_price)
                long = (self.long_input_price, self.long_output_price, self.long_cache_read_price, self.long_cache_write_price)
                if (self.long_context_tokens != 100_000 or any(p is None for p in base)
                        or any(abs(actual - 5 * standard) > 1e-12 for actual, standard in zip(long, base))):
                    raise ValueError("Bedrock Haiku or application-profile long rates must be five times base above 100000 input tokens.")
            if self.round_id:
                require_bedrock_weight(self)
        elif self.provider == "bedrock-chat-completions":
            bedrock_chat.validate_config(self)
            if self.round_id:
                bedrock_chat.validate_settings(self)
        elif self.bedrock_output_burndown is not None:
            raise ValueError("Bedrock settings require the anthropic-bedrock provider.")
        if self.provider != "bedrock-chat-completions" and (
                self.bedrock_cache_reads_excluded is not None or "bedrock_cache_reads_excluded" in self.model_fields_set):
            raise ValueError("The Bedrock cache-read quota declaration requires bedrock-chat-completions.")
        if self.platform_filter is not None:
            # The mock keeps a parent's record: a catch-up or part-two mock copy of an
            # Azure or Gemini arm changes only its provider.
            if self.provider not in PLATFORM_FILTER_ROUTES + ("mock",):
                raise ValueError("platform_filter applies to the Azure and Gemini routes only")
            if not PLATFORM_FILTER_PATTERN.fullmatch(self.platform_filter):
                raise ValueError("platform_filter must be a plain policy or setting name")
            if (self.provider == "google-gemini" and self.platform_filter.upper() != "PENDING"
                    and self.platform_filter != gemini.SAFETY_SETTINGS_SENT):
                raise ValueError("Gemini platform_filter must record the safety settings the route sends")
        return self

    @model_serializer(mode="wrap")
    def non_secret_settings(self, handler):
        settings = handler(self)
        # Preserve existing direct-route serialized settings and fingerprints.
        for name in ("bedrock_region", "bedrock_credential_source",
                     "bedrock_access_key_id_env", "bedrock_secret_access_key_env"):
            if settings.get(name) is None:
                settings.pop(name, None)
        if self.provider not in ("anthropic-bedrock", "bedrock-chat-completions"):
            settings.pop("bedrock_output_burndown", None)
        if self.provider != "bedrock-chat-completions":
            settings.pop("bedrock_cache_reads_excluded", None)
        # The spend-guard settings join the run identity only when they differ
        # from their defaults, which the code hash already fixes. Existing
        # serialized defaults and fingerprints stay byte-identical.
        for name, default in (("spend_expected_ratio", SPEND_EXPECTED_RATIO),
                              ("spend_overshoot_usd", SPEND_OVERSHOOT_USD),
                              ("rate_retries", self.default_rate_retries())):
            if settings.get(name) == default:
                settings.pop(name, None)
        if settings.get("rate_retries", 0) is None:
            settings.pop("rate_retries")
        if settings.get("billing_stop_codes") is None:
            settings.pop("billing_stop_codes", None)
        if settings.get("platform_filter") is None:
            settings.pop("platform_filter", None)
        return settings

    def default_rate_retries(self):
        return RATE_RETRIES_FLEX if self.provider == "openai" and self.service_tier == "flex" else RATE_RETRIES

    def rate_retry_budget(self):
        """Retries after a 429 or throttling refusal before the arm stops on rate."""
        return self.default_rate_retries() if self.rate_retries is None else self.rate_retries

    def require_explicit_api_key(self):
        if self.provider == "bedrock-chat-completions":
            bedrock_chat.validate_settings(self)
            return
        if self.provider == "anthropic-bedrock":
            require_bedrock_source(self.bedrock_credential_source, self.bedrock_access_key_id_env,
                                   self.bedrock_secret_access_key_env)
            return
        if self.provider != "mock" and (not self.api_key_env or not self.api_key_env.strip()):
            raise ExplicitAPIKeyRequired()

    def require_round_setup(self):
        """Refuse incomplete round records before any key or salt lookup."""
        if self.provider == "bedrock-chat-completions":
            bedrock_chat.validate_settings(self)
        plan = self.round_plan
        if plan is None or self.series or not self.round_id or not self.id_key_env:
            raise ValueError("round execution needs a plan, round id and shared id key; series is off")
        if self.provider != "mock" and (plan.selection_commitment is None or plan.cohort_commitment is None):
            raise ValueError("paid round requires recorded cohort and selection commitments")
        if self.provider != "mock" and not self.round_spend_record:
            raise ValueError("paid round requires the frozen private spend record")
        if self.provider == "google-gemini":
            gemini.validate_settings(self)
        if self.provider == "azure-openai":
            azure.validate_settings(self)
        if self.provider in PLATFORM_FILTER_ROUTES:
            require_platform_filter(self)
        if (self.provider == "openai" and self.base_url != DEFAULT_URLS["openai"]
                and self.billing_stop_codes is None):
            raise ValueError("a paid round on a compatible endpoint needs billing_stop_codes, "
                             "an explicit list that may be empty")
        if self.provider == "anthropic-bedrock" and self.billing_stop_codes is None:
            raise ValueError("a paid round on the Bedrock route needs billing_stop_codes, "
                             "an explicit list that may be empty")


def load_round_config(path, *, tier=None, stays=None) -> RunConfig:
    """Load a round plan file without echoing rejected input.

    A plain round file belongs to run-agent and has no schedule plan.
    """
    try:
        return _load_round_config(path, tier=tier, stays=stays)
    except (ValueError, OSError, TypeError):
        raise ValueError("round configuration invalid or unreadable; check the round-plan file") from None


def _load_round_config(path, *, tier=None, stays=None) -> RunConfig:
    """Load a non-secret template and select N without altering any other tier.

    The planned cap is separate from the zero-cost mock's execution cap. A
    template cannot enable a provider call through the development entry point.
    """
    import json
    from pathlib import Path

    def pairs(values):
        result = {}
        for key, value in values:
            if key in result:
                raise ValueError("duplicate configuration key")
            result[key] = value
        return result

    settings = json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=pairs)
    config = RunConfig.model_validate(settings)
    if config.round_plan is None:
        raise ValueError("round configuration requires a round plan")
    plan = config.round_plan.model_dump()
    if tier is not None:
        if tier not in plan["tiers"]:
            raise ValueError("unknown round tier")
        plan["tier"] = tier
    if stays is not None:
        plan["tiers"][plan["tier"]]["stays"] = stays
    return RunConfig.model_validate({**config.model_dump(), "round_plan": plan})
