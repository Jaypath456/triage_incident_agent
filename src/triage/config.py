"""Configuration loaded from environment variables."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from triage.errors import ConfigError
from triage.paths import REPO_ROOT

# v1 budgets (docs/architecture.md sections 3 and 4). Kept so v1 can still be run and compared.
MAX_MODEL_TURNS = 6
MAX_TOOL_CALLS = 7  # read-tool attempts; export is deferred in this checkpoint


READ_TOOL_NAMES = ("query_logs", "query_metrics", "search_runbooks")

# Report families, as the schema names them. v1 to v3 diagnose the first four; v4 diagnoses all 11.
# "none" is always allowed, with status inconclusive.
BASE_FAMILIES = ("connection_pool_exhaustion", "disk_exhaustion", "dependency_failure",
                 "deployment_regression", "none")
V4_FAMILIES = (*BASE_FAMILIES[:-1], "cache_stampede", "certificate_expiry", "dns_resolution_failure",
               "memory_leak", "rate_limit_throttling", "slow_query_regression",
               "thread_pool_saturation", "none")


class AgentBudget(BaseModel):
    """Per-run limits and retrieval settings for one agent version.

    v1: the report deadline lives only in the system prompt.
    v2: code enforces it. Tools are allowed through turn `tool_turns`, the report is due on the
    next turn, and the last turn is reserved for one repair.
    v3: the v2 limits, with runbooks ranked by fused lexical and embedding ranks, a search_logs
    tool (with a service filter), argument refusals that name the field and the tool's arguments,
    a prompt line asking for a runbook search before a diagnosis, and the rule for runbooks of
    other families in the prompt and in the repair message after a bad family value.
    v4: the v3 settings with all 11 runbook families diagnosable, so there is no reference-only
    rule; the repair message after a bad family value still lists the allowed values. On top of
    that: missing rule-out metrics are fetched before the repair turn (auto_fetch), keys outside the
    report schema are dropped from the repair reply (repair_field_cleanup), and runbooks carry the
    "Distinguish from" additions of runbooks/distinguish_v4.json (distinguish_additions).
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    version: str
    max_model_turns: int = Field(gt=0)
    max_tool_calls: int = Field(gt=0)
    enforce_schedule: bool
    retrieval: Literal["lexical", "hybrid"] = "lexical"
    tools: tuple[str, ...] = READ_TOOL_NAMES
    detailed_argument_errors: bool = False
    runbook_before_diagnosis: bool = False
    reference_family_rule: bool = False
    families: tuple[str, ...] = BASE_FAMILIES
    family_error_hint: bool = False
    auto_fetch: bool = False
    repair_field_cleanup: bool = False
    distinguish_additions: bool = False

    @property
    def tool_turns(self) -> int:
        return self.max_model_turns - 2


AGENT_BUDGETS = {
    "v1": AgentBudget(version="v1", max_model_turns=MAX_MODEL_TURNS, max_tool_calls=MAX_TOOL_CALLS,
                      enforce_schedule=False),
    "v2": AgentBudget(version="v2", max_model_turns=10, max_tool_calls=8, enforce_schedule=True),
    "v3": AgentBudget(version="v3", max_model_turns=10, max_tool_calls=8, enforce_schedule=True,
                      retrieval="hybrid", tools=(*READ_TOOL_NAMES, "search_logs"),
                      detailed_argument_errors=True, runbook_before_diagnosis=True,
                      reference_family_rule=True, family_error_hint=True),
    "v4": AgentBudget(version="v4", max_model_turns=10, max_tool_calls=8, enforce_schedule=True,
                      retrieval="hybrid", tools=(*READ_TOOL_NAMES, "search_logs"),
                      detailed_argument_errors=True, runbook_before_diagnosis=True,
                      families=V4_FAMILIES, family_error_hint=True, auto_fetch=True,
                      repair_field_cleanup=True, distinguish_additions=True),
}
DEFAULT_AGENT_VERSION = "v3"
AGENT_VERSION_VAR = "TRIAGE_AGENT_VERSION"


# Graceful degradation (Week 13): a data source can be switched off for a run, by flag or env.
SOURCES = {"logs": "query_logs", "metrics": "query_metrics", "runbooks": "search_runbooks"}
# The data source each read tool reads; switching a source off switches all its tools off.
TOOL_SOURCES = {**{tool: source for source, tool in SOURCES.items()}, "search_logs": "logs"}
DISABLE_SOURCES_VAR = "TRIAGE_DISABLE_SOURCES"


def get_disabled_sources(names: list[str] | None = None) -> list[str]:
    """Sources to switch off: `names`, else TRIAGE_DISABLE_SOURCES (comma-separated), else none."""
    if names is None:
        names = [n for n in os.environ.get(DISABLE_SOURCES_VAR, "").split(",") if n.strip()]
    cleaned = sorted({n.strip().lower() for n in names})
    unknown = [n for n in cleaned if n not in SOURCES]
    if unknown:
        raise ConfigError(f"unknown data source(s) {', '.join(unknown)}; choose from {', '.join(SOURCES)}")
    return cleaned


def get_budget(version: str | None = None) -> AgentBudget:
    """Budget for `version`, else TRIAGE_AGENT_VERSION, else the default (v3)."""
    name = (version or os.environ.get(AGENT_VERSION_VAR, "").strip() or DEFAULT_AGENT_VERSION).lower()
    if name not in AGENT_BUDGETS:
        raise ConfigError(f"unknown agent version {name!r}; choose one of {', '.join(AGENT_BUDGETS)}")
    return AGENT_BUDGETS[name]
MAX_LOG_RESULTS = 50
MAX_MESSAGE_CHARS = 300

DEFAULT_ENV_FILE = REPO_ROOT / ".env"
LLM_VARS = ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL")

ENV_ALIASES = {
    "LLM_BASE_URL": "OPENAI_BASE_URL",
    "LLM_API_KEY": "OPENAI_API_KEY",
    "LLM_MODEL": "OPENAI_MODEL",
}


class Settings(BaseModel):
    """LLM settings. Values may be missing until require_llm_settings() is called."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    LLM_BASE_URL: str | None = None
    LLM_API_KEY: str | None = Field(default=None, repr=False)
    LLM_MODEL: str | None = None
    LLM_TIMEOUT_S: float = Field(default=60.0, gt=0)
    # On by default: sends response_format={"type": "json_object"}. "0" turns it off.
    LLM_JSON_MODE: bool = True


OPTIONAL_VARS = ("LLM_TIMEOUT_S", "LLM_JSON_MODE")


def load_settings(env_file: Path | None = DEFAULT_ENV_FILE) -> Settings:
    """Read settings from the environment, loading `env_file` first if it exists.

    Existing environment variables always win over values in the file.
    """
    if env_file is not None and env_file.is_file():
        load_dotenv(env_file, override=False)
    values: dict[str, str] = {}
    for name in (*LLM_VARS, *OPTIONAL_VARS):
        value = os.environ.get(name, "").strip()
        if not value and name in ENV_ALIASES:
            value = os.environ.get(ENV_ALIASES[name], "").strip()
        if value:
            values[name] = value
    try:
        return Settings.model_validate(values)
    except ValidationError as exc:
        # Name the fields only; never echo values (one of them is the API key).
        bad = sorted({str(err["loc"][0]) for err in exc.errors() if err["loc"]})
        raise ConfigError("invalid LLM configuration for: " + ", ".join(bad)) from None


def require_llm_settings(env_file: Path | None = DEFAULT_ENV_FILE) -> Settings:
    """Return settings, raising ConfigError that names every missing LLM variable."""
    settings = load_settings(env_file)
    missing = [name for name in LLM_VARS if not getattr(settings, name)]
    if missing:
        hint = ("copy .env.example to .env and fill them in"
                if env_file is None or not env_file.is_file()
                else f"set them in {env_file.name} or the environment")
        raise ConfigError(f"missing required environment variables: {', '.join(missing)} ({hint})")
    return settings
