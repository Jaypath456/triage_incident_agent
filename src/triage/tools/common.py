"""Shared argument validation for the read tools."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Annotated, Any, Self, TypeVar

from pydantic import (
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    Field,
    TypeAdapter,
    ValidationError,
    ValidationInfo,
    model_validator,
)

from triage.config import MAX_MESSAGE_CHARS
from triage.fixtures_store import get_incident
from triage.schemas import IncidentEntry, IncidentId, StrictModel, ToolResult


def _iso_only(value: Any) -> Any:
    """Accept ISO-8601 strings or datetime objects; refuse numbers and other types."""
    if isinstance(value, (str, datetime)):
        return value
    raise ValueError("must be an ISO-8601 timestamp string with a time zone")


IsoTime = Annotated[
    AwareDatetime,
    BeforeValidator(_iso_only),
    Field(description="ISO-8601 timestamp with time zone, e.g. 2026-01-01T10:00:00Z"),
]


class WindowArgs(StrictModel):
    """Incident ID and a [start, end) window that must lie inside the manifest window.

    The window check needs the incident entry, passed as validation context
    {"entry": IncidentEntry}. The tool functions always pass it.
    """

    incident_id: IncidentId
    start: IsoTime
    end: IsoTime

    @model_validator(mode="after")
    def _check_window(self, info: ValidationInfo) -> Self:
        if self.start >= self.end:
            raise ValueError("start must be before end")
        entry = (info.context or {}).get("entry")
        if entry is not None:
            if self.start < entry.window_start or self.end > entry.window_end:
                raise ValueError(
                    "window must lie inside the incident window "
                    f"{entry.window_start.isoformat()} to {entry.window_end.isoformat()}"
                )
        return self


ArgsT = TypeVar("ArgsT", bound=WindowArgs)


def format_validation_error(exc: ValidationError) -> str:
    """Compact error text for the model. Never echoes offending input values.

    Unexpected argument names are caller-controlled text too, so they are not echoed.
    """
    parts = []
    for err in exc.errors(include_input=False, include_url=False):
        if err["type"] == "extra_forbidden":
            parts.append("unexpected argument (not in the tool schema)")
            continue
        loc = ".".join(str(p) for p in err["loc"]) or "args"
        parts.append(f"{loc}: {err['msg']}")
    return ("invalid arguments: " + "; ".join(parts))[:MAX_MESSAGE_CHARS]


# v31 repeats a model-chosen argument name back only if it looks like one: a short identifier.
_ARGUMENT_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,39}")
_TIME = TypeAdapter(AwareDatetime)


def outside_window(raw: dict[str, Any], lower: datetime, upper: datetime) -> list[str]:
    """Which of `start` and `end` in `raw` fall outside the window [lower, upper].
    Both values must already have passed field validation."""
    inside = {"start": lambda t: lower <= t < upper, "end": lambda t: lower < t <= upper}
    return [name for name, ok in inside.items()
            if raw.get(name) is not None and not ok(_TIME.validate_python(raw[name]))]


def name_arguments(names: list[str]) -> str:
    return ("argument " if len(names) == 1 else "arguments ") + ", ".join(f'"{n}"' for n in names)


def accepted_arguments(problems: list[str], tool: str, model: type[BaseModel]) -> str:
    """The problems (clipped), then every argument the tool takes (never clipped)."""
    return "; ".join(problems)[:MAX_MESSAGE_CHARS] + f"; {tool} accepts: {', '.join(model.model_fields)}"


def describe_argument_errors(exc: ValidationError, tool: str, model: type[BaseModel],
                             raw: dict[str, Any], entry: IncidentEntry) -> str:
    """v31 refusal text: names each offending argument and lists the accepted ones.

    Argument values are never echoed. An argument name is echoed only if it is a short identifier.
    """
    problems = []
    for err in exc.errors(include_input=False, include_url=False):
        loc, message = err["loc"], err["msg"].removeprefix("Value error, ")
        if err["type"] == "extra_forbidden":
            name = str(loc[0])
            shown = f'"{name}"' if _ARGUMENT_NAME_RE.fullmatch(name) else "(name not shown)"
            problems.append(f"unexpected argument {shown}")
        elif err["type"] == "missing":
            problems.append(f'missing argument "{loc[0]}"')
        elif loc:
            problems.append(f"{name_arguments([str(loc[0])])}: {message}")
        else:
            # A whole-model check has no location. Its message names the arguments it is about,
            # except the incident window check, where the values show which end is outside.
            names = ([f for f in model.model_fields if re.search(rf"\b{f}\b", message)]
                     or outside_window(raw, entry.window_start, entry.window_end))
            problems.append(f"{name_arguments(names)}: {message}" if names else message)
    return accepted_arguments(problems, tool, model)


def validate_args(
    tool: str, model: type[ArgsT], raw: dict[str, Any]
) -> tuple[ArgsT | None, IncidentEntry, ToolResult | None]:
    """Resolve the incident (raises UnknownIncident) and validate the arguments.

    Returns (args, entry, None) on success or (None, entry, failed ToolResult).
    """
    entry = get_incident(raw.get("incident_id"))  # type: ignore[arg-type]
    try:
        args = model.model_validate(raw, context={"entry": entry})
    except ValidationError as exc:
        return None, entry, ToolResult(tool=tool, ok=False, error=format_validation_error(exc))
    return args, entry, None


def hhmm(dt: datetime) -> str:
    """UTC HHMM for evidence IDs."""
    return dt.astimezone(timezone.utc).strftime("%H%M")


def parse_ts(value: str) -> datetime:
    """Parse a fixture timestamp (ISO-8601, 'Z' suffix)."""
    return datetime.fromisoformat(value)
