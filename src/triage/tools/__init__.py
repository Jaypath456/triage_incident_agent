"""Read-only investigation tools and the gated export tool."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from functools import partial
from types import MappingProxyType
from typing import Any

from pydantic import BaseModel

from triage.config import READ_TOOL_NAMES
from triage.embeddings import Semantic
from triage.schemas import ToolResult
from triage.tools import logs, metrics, runbooks, search_logs


@dataclass(frozen=True)
class ToolSpec:
    func: Callable[..., ToolResult]
    args_model: type[BaseModel]
    description: str
    hybrid: Callable[..., ToolResult] | None = None  # takes a Semantic first; used by v3
    hybrid_description: str | None = None  # shown instead of `description` when retrieval is hybrid


# The model-facing allowlist. export_report is deliberately NOT here: only the
# EXPORT state may call it, after a matching human approval. Each agent version offers and
# allows only the tools in its budget's `tools` (search_logs: v3 only; see the guard).
READ_TOOLS: Mapping[str, ToolSpec] = MappingProxyType({
    logs.TOOL_NAME: ToolSpec(logs.query_logs, logs.QueryLogsArgs, logs.DESCRIPTION),
    metrics.TOOL_NAME: ToolSpec(metrics.query_metrics, metrics.QueryMetricsArgs, metrics.DESCRIPTION),
    runbooks.TOOL_NAME: ToolSpec(runbooks.search_runbooks, runbooks.SearchRunbooksArgs, runbooks.DESCRIPTION,
                                   hybrid=runbooks.search_runbooks_hybrid,
                                   hybrid_description=runbooks.HYBRID_DESCRIPTION),
    search_logs.TOOL_NAME: ToolSpec(partial(search_logs.search_logs, Semantic()), search_logs.SearchLogsArgs,
                                    search_logs.DESCRIPTION, hybrid=search_logs.search_logs),
})


_SEARCH_LOGS_WITH_SERVICE = ToolSpec(
    partial(search_logs.search_logs_with_service, Semantic()), search_logs.SearchLogsServiceArgs,
    search_logs.SERVICE_DESCRIPTION, hybrid=search_logs.search_logs_with_service)


def versioned_spec(name: str, spec: ToolSpec, search_logs_service: bool) -> ToolSpec:
    """The spec an agent version uses for tool `name`: v32 has its own search_logs."""
    return _SEARCH_LOGS_WITH_SERVICE if search_logs_service and name == search_logs.TOOL_NAME else spec


def tool_catalog(tools: Sequence[str] = READ_TOOL_NAMES, hybrid: bool = False,
                 search_logs_service: bool = False) -> list[dict[str, Any]]:
    """Name, description and JSON schema of each named read tool, for the system prompt.
    The defaults give the v1 and v2 catalog."""
    return [
        {"name": name, "description": (spec.hybrid_description if hybrid and spec.hybrid_description
                                       else spec.description),
         "parameters": spec.args_model.model_json_schema()}
        for name, spec in ((n, versioned_spec(n, s, search_logs_service)) for n, s in READ_TOOLS.items())
        if name in tools
    ]


__all__ = ["READ_TOOLS", "ToolSpec", "tool_catalog", "versioned_spec"]
