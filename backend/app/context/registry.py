"""Build an immutable allowlist of administrator-configured MCP context sources."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from app.context.mcp_source import (
    ContextUriPrefixPolicy,
    McpStdioContextSource,
    McpStdioSourceConfig,
)
from app.domain.context import (
    ContextImportPurpose,
    ContextSource,
    ContextSourceSummary,
)

_SOURCE_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_URI_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")


class ContextSourceConfigurationError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class ConfiguredContextSourceRegistry:
    sources: dict[str, ContextSource]

    def list_sources(self) -> list[ContextSourceSummary]:
        return [self.sources[key].summary for key in sorted(self.sources)]

    def get_source(self, source_id: str) -> ContextSource | None:
        return self.sources.get(source_id)


def build_context_source_registry(
    *,
    enabled: bool,
    sources_json: str,
) -> ConfiguredContextSourceRegistry:
    if not enabled:
        return ConfiguredContextSourceRegistry({})
    try:
        decoded = json.loads(sources_json)
    except json.JSONDecodeError as error:
        raise ContextSourceConfigurationError(
            "MCP_CONTEXT_SOURCES_JSON must be valid JSON."
        ) from error
    if not isinstance(decoded, list):
        raise ContextSourceConfigurationError(
            "MCP_CONTEXT_SOURCES_JSON must contain a JSON array."
        )

    sources: dict[str, ContextSource] = {}
    for value in decoded:
        source = _parse_source(value)
        if source.config.id in sources:
            raise ContextSourceConfigurationError(
                f"Duplicate MCP context source id: {source.config.id}"
            )
        sources[source.config.id] = source
    return ConfiguredContextSourceRegistry(sources)


def _parse_source(value: Any) -> McpStdioContextSource:
    if not isinstance(value, dict):
        raise ContextSourceConfigurationError("Each MCP context source must be an object.")
    permitted = {
        "id",
        "name",
        "transport",
        "command",
        "args",
        "allowed_uri_prefixes",
        "timeout_seconds",
    }
    unexpected = set(value) - permitted
    if unexpected:
        raise ContextSourceConfigurationError(
            "Unsupported MCP context-source fields: " + ", ".join(sorted(unexpected))
        )
    source_id = value.get("id")
    name = value.get("name")
    command = value.get("command")
    args = value.get("args", [])
    raw_prefix_policies = value.get("allowed_uri_prefixes")
    transport = value.get("transport", "stdio")
    timeout = value.get("timeout_seconds", 10)
    if not isinstance(source_id, str) or not _SOURCE_ID.fullmatch(source_id):
        raise ContextSourceConfigurationError("MCP context source id is invalid.")
    if not isinstance(name, str) or not name.strip() or len(name) > 100:
        raise ContextSourceConfigurationError("MCP context source name is invalid.")
    if transport != "stdio":
        raise ContextSourceConfigurationError(
            "Only local stdio MCP context sources are supported."
        )
    if not isinstance(command, str) or not command.strip():
        raise ContextSourceConfigurationError("MCP context source command is required.")
    if not isinstance(args, list) or not all(isinstance(item, str) for item in args):
        raise ContextSourceConfigurationError("MCP context source args must be strings.")
    if (
        not isinstance(raw_prefix_policies, list)
        or not raw_prefix_policies
        or len(raw_prefix_policies) > 64
    ):
        raise ContextSourceConfigurationError(
            "MCP context source URI policies must contain between 1 and 64 entries."
        )
    prefix_policies = tuple(
        _parse_uri_prefix_policy(item) for item in raw_prefix_policies
    )
    if not isinstance(timeout, (int, float)):
        raise ContextSourceConfigurationError("MCP context source timeout must be numeric.")
    try:
        return McpStdioContextSource(
            McpStdioSourceConfig(
                id=source_id,
                name=name.strip(),
                command=command,
                args=tuple(args),
                allowed_uri_prefixes=prefix_policies,
                timeout_seconds=float(timeout),
            )
        )
    except ValueError as error:
        raise ContextSourceConfigurationError(
            "MCP context source configuration is invalid."
        ) from error


def _parse_uri_prefix_policy(value: Any) -> ContextUriPrefixPolicy:
    if not isinstance(value, dict) or set(value) != {"prefix", "purposes"}:
        raise ContextSourceConfigurationError(
            "Each MCP URI prefix must explicitly declare only prefix and purposes."
        )
    prefix = value.get("prefix")
    raw_purposes = value.get("purposes")
    if (
        not isinstance(prefix, str)
        or not 1 <= len(prefix) <= 2_048
        or not _URI_SCHEME.match(prefix)
        or any(ord(character) < 32 for character in prefix)
    ):
        raise ContextSourceConfigurationError(
            "MCP context source URI prefixes must be non-empty absolute namespaces."
        )
    if (
        not isinstance(raw_purposes, list)
        or not raw_purposes
        or len(raw_purposes) > len(ContextImportPurpose)
        or not all(isinstance(item, str) for item in raw_purposes)
    ):
        raise ContextSourceConfigurationError(
            "Each MCP URI prefix must declare job and/or resume purposes."
        )
    try:
        purposes = tuple(ContextImportPurpose(item) for item in raw_purposes)
    except ValueError as error:
        raise ContextSourceConfigurationError(
            "MCP URI prefix purposes must be job or resume."
        ) from error
    if len(set(purposes)) != len(purposes):
        raise ContextSourceConfigurationError(
            "MCP URI prefix purposes must not contain duplicates."
        )
    try:
        return ContextUriPrefixPolicy(
            prefix=prefix,
            purposes=frozenset(purposes),
        )
    except ValueError as error:
        raise ContextSourceConfigurationError(
            "MCP context source URI policy is invalid."
        ) from error
