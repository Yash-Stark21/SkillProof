"""Restricted MCP client that can only list and read configured resources."""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from urllib.parse import SplitResult, unquote, urlsplit

import anyio
from pydantic import AnyUrl

from app.domain.context import (
    ContextDocument,
    ContextImportPurpose,
    ContextResource,
    ContextResourcePage,
    ContextSourceError,
    ContextSourceSummary,
)
from app.services.redaction import redact_text

MAX_CONTEXT_RESOURCE_BYTES = 200_000
MAX_CONTEXT_RESOURCES_PER_PAGE = 500
MAX_CONTEXT_RESOURCE_PAGES = 20
MAX_CONTEXT_SUBPROCESSES = 4
MAX_CONTEXT_RESOURCE_URI_CHARACTERS = 2_048
MAX_CONTEXT_RESOURCE_NAME_CHARACTERS = 500
MAX_CONTEXT_RESOURCE_METADATA_CHARACTERS = 2_000
MAX_CONTEXT_RESOURCE_PARTS = 16
MAX_CONTEXT_CURSOR_CHARACTERS = 2_048
MAX_CONTEXT_STDIO_FRAME_BYTES = 4_194_304
ALLOWED_TEXT_MIME_TYPES = {
    "application/json",
    "text/markdown",
    "text/plain",
}
_INVALID_PERCENT_ESCAPE = re.compile(r"%(?![0-9A-Fa-f]{2})")
_DANGEROUS_PERCENT_ESCAPE = re.compile(r"%(?:25|2e|2f|5c)", re.IGNORECASE)
_CONTEXT_SUBPROCESS_SEMAPHORE = asyncio.Semaphore(MAX_CONTEXT_SUBPROCESSES)


def _contains_stdio_protocol_error(error: BaseException) -> bool:
    from app.context.bounded_stdio import StdioWireProtocolError

    if isinstance(error, StdioWireProtocolError):
        return True
    if isinstance(error, BaseExceptionGroup):
        return any(_contains_stdio_protocol_error(item) for item in error.exceptions)
    return False


def _parse_restricted_uri(uri: str, *, namespace_prefix: bool) -> SplitResult:
    if (
        not uri
        or len(uri) > MAX_CONTEXT_RESOURCE_URI_CHARACTERS
        or any(ord(character) < 32 for character in uri)
        or "\\" in uri
        or _INVALID_PERCENT_ESCAPE.search(uri)
        or _DANGEROUS_PERCENT_ESCAPE.search(uri)
        or redact_text(uri) != uri
    ):
        raise ValueError("The MCP resource URI is unsafe.")
    try:
        parsed = urlsplit(uri)
        _ = parsed.port
    except ValueError as error:
        raise ValueError("The MCP resource URI is malformed.") from error
    if (
        not parsed.scheme
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("The MCP resource URI uses unsupported components.")
    decoded_path = unquote(parsed.path)
    if any(segment in {".", ".."} for segment in decoded_path.split("/")):
        raise ValueError("The MCP resource URI contains path traversal.")
    if namespace_prefix and (
        not parsed.path
        or not parsed.path.endswith("/")
        or parsed.path.endswith("//")
    ):
        raise ValueError("MCP resource URI prefixes must identify a path namespace.")
    return parsed


@dataclass(frozen=True, slots=True)
class ContextUriPrefixPolicy:
    prefix: str
    purposes: frozenset[ContextImportPurpose]

    def __post_init__(self) -> None:
        _parse_restricted_uri(self.prefix, namespace_prefix=True)
        if not self.purposes:
            raise ValueError("MCP context-source URI policies require a purpose.")


@dataclass(frozen=True, slots=True)
class McpStdioSourceConfig:
    id: str
    name: str
    command: str
    args: tuple[str, ...]
    allowed_uri_prefixes: tuple[ContextUriPrefixPolicy, ...]
    timeout_seconds: float = 10.0

    def __post_init__(self) -> None:
        if not self.id or not self.command or not self.allowed_uri_prefixes:
            raise ValueError("MCP context sources require id, command, and URI prefixes.")
        if self.timeout_seconds <= 0 or self.timeout_seconds > 60:
            raise ValueError("MCP context-source timeout must be between 0 and 60 seconds.")
        for policy in self.allowed_uri_prefixes:
            _parse_restricted_uri(policy.prefix, namespace_prefix=True)


class McpStdioContextSource:
    """Launch an administrator-configured stdio server for one read operation."""

    def __init__(self, config: McpStdioSourceConfig) -> None:
        self.config = config

    @property
    def summary(self) -> ContextSourceSummary:
        purposes = tuple(
            purpose
            for purpose in ContextImportPurpose
            if any(purpose in policy.purposes for policy in self.config.allowed_uri_prefixes)
        )
        return ContextSourceSummary(
            id=self.config.id,
            name=self.config.name,
            purposes=purposes,
        )

    def allows_import(self, uri: str, purpose: ContextImportPurpose) -> bool:
        return self._uri_allowed(uri, purpose=purpose)

    async def list_resources(self, cursor: str | None = None) -> ContextResourcePage:
        if cursor is not None and (
            len(cursor) > MAX_CONTEXT_CURSOR_CHARACTERS
            or any(ord(character) < 32 for character in cursor)
            or redact_text(cursor) != cursor
        ):
            raise ContextSourceError(
                "CONTEXT_SOURCE_PROTOCOL_ERROR",
                "The MCP context-source cursor is invalid.",
            )
        try:
            from mcp import ClientSession, StdioServerParameters

            from app.context.bounded_stdio import bounded_stdio_client
        except ImportError as error:  # pragma: no cover - deployment packaging guard
            raise ContextSourceError(
                "CONTEXT_SOURCE_UNAVAILABLE",
                "The MCP context client is not installed.",
            ) from error

        parameters = StdioServerParameters(
            command=self.config.command,
            args=list(self.config.args),
        )
        try:
            with anyio.fail_after(self.config.timeout_seconds):
                async with _CONTEXT_SUBPROCESS_SEMAPHORE:
                    async with bounded_stdio_client(
                        parameters,
                        maximum_frame_bytes=MAX_CONTEXT_STDIO_FRAME_BYTES,
                    ) as (read_stream, write_stream):
                        async with ClientSession(read_stream, write_stream) as session:
                            await session.initialize()
                            result = await session.list_resources(cursor=cursor)
        except Exception as error:
            if _contains_stdio_protocol_error(error):
                raise ContextSourceError(
                    "CONTEXT_SOURCE_PROTOCOL_ERROR",
                    "The MCP context source violated the bounded stdio protocol.",
                ) from error
            raise ContextSourceError(
                "CONTEXT_SOURCE_UNAVAILABLE",
                "The configured context source could not list resources.",
            ) from error

        if len(result.resources) > MAX_CONTEXT_RESOURCES_PER_PAGE:
            raise ContextSourceError(
                "CONTEXT_SOURCE_PROTOCOL_ERROR",
                "The MCP context source returned too many resources.",
            )
        resources: list[ContextResource] = []
        for item in result.resources:
            uri = str(item.uri)
            if not self._uri_allowed(uri):
                continue
            self._validate_uri(uri)
            title = getattr(item, "title", None)
            description = item.description
            mime_type = item.mimeType
            if (
                not isinstance(item.name, str)
                or not item.name
                or len(item.name) > MAX_CONTEXT_RESOURCE_NAME_CHARACTERS
                or (title is not None and len(title) > MAX_CONTEXT_RESOURCE_METADATA_CHARACTERS)
                or (
                    description is not None
                    and len(description) > MAX_CONTEXT_RESOURCE_METADATA_CHARACTERS
                )
                or (
                    mime_type is not None
                    and len(mime_type) > MAX_CONTEXT_RESOURCE_NAME_CHARACTERS
                )
            ):
                raise ContextSourceError(
                    "CONTEXT_SOURCE_PROTOCOL_ERROR",
                    "The MCP context source returned invalid resource metadata.",
                )
            resources.append(
                ContextResource(
                    uri=uri,
                    name=item.name,
                    title=title,
                    description=description,
                    mime_type=mime_type,
                )
            )
        next_cursor = getattr(result, "nextCursor", None)
        if next_cursor is not None and (
            not isinstance(next_cursor, str)
            or len(next_cursor) > MAX_CONTEXT_CURSOR_CHARACTERS
            or any(ord(character) < 32 for character in next_cursor)
            or redact_text(next_cursor) != next_cursor
        ):
            raise ContextSourceError(
                "CONTEXT_SOURCE_PROTOCOL_ERROR",
                "The MCP context source returned an invalid pagination cursor.",
            )
        return ContextResourcePage(
            data=resources,
            next_cursor=next_cursor,
        )

    async def read_resource(self, uri: str) -> ContextDocument:
        self._validate_uri(uri)
        await self._assert_resource_advertised(uri)
        try:
            from mcp import ClientSession, StdioServerParameters

            from app.context.bounded_stdio import bounded_stdio_client
        except ImportError as error:  # pragma: no cover - deployment packaging guard
            raise ContextSourceError(
                "CONTEXT_SOURCE_UNAVAILABLE",
                "The MCP context client is not installed.",
            ) from error

        parameters = StdioServerParameters(
            command=self.config.command,
            args=list(self.config.args),
        )
        try:
            with anyio.fail_after(self.config.timeout_seconds):
                async with _CONTEXT_SUBPROCESS_SEMAPHORE:
                    async with bounded_stdio_client(
                        parameters,
                        maximum_frame_bytes=MAX_CONTEXT_STDIO_FRAME_BYTES,
                    ) as (read_stream, write_stream):
                        async with ClientSession(read_stream, write_stream) as session:
                            await session.initialize()
                            result = await session.read_resource(AnyUrl(uri))
        except Exception as error:
            if _contains_stdio_protocol_error(error):
                raise ContextSourceError(
                    "CONTEXT_SOURCE_PROTOCOL_ERROR",
                    "The MCP context source violated the bounded stdio protocol.",
                ) from error
            raise ContextSourceError(
                "CONTEXT_SOURCE_UNAVAILABLE",
                "The configured context source could not read the resource.",
            ) from error

        texts: list[str] = []
        mime_type = "text/plain"
        total_bytes = 0
        if len(result.contents) > MAX_CONTEXT_RESOURCE_PARTS:
            raise ContextSourceError(
                "CONTEXT_SOURCE_PROTOCOL_ERROR",
                "The MCP context source returned too many resource parts.",
            )
        for content in result.contents:
            content_uri = str(getattr(content, "uri", ""))
            if content_uri != uri:
                raise ContextSourceError(
                    "CONTEXT_RESOURCE_NOT_ALLOWED",
                    "The MCP server returned content for a different resource URI.",
                )
            text = getattr(content, "text", None)
            if not isinstance(text, str):
                raise ContextSourceError(
                    "UNSUPPORTED_CONTEXT_RESOURCE",
                    "SkillProof accepts text MCP resources only.",
                )
            current_mime = getattr(content, "mimeType", None) or "text/plain"
            if current_mime not in ALLOWED_TEXT_MIME_TYPES:
                raise ContextSourceError(
                    "UNSUPPORTED_CONTEXT_RESOURCE",
                    "The MCP resource MIME type is not allowed.",
                )
            mime_type = current_mime
            total_bytes += len(text.encode("utf-8"))
            if total_bytes > MAX_CONTEXT_RESOURCE_BYTES:
                raise ContextSourceError(
                    "CONTEXT_RESOURCE_TOO_LARGE",
                    "The MCP resource exceeds the configured byte limit.",
                )
            texts.append(text)

        joined = "\n".join(texts)
        if not joined.strip():
            raise ContextSourceError(
                "INVALID_CONTEXT_RESOURCE",
                "The MCP resource is blank.",
            )
        if len(joined.encode("utf-8")) > MAX_CONTEXT_RESOURCE_BYTES:
            raise ContextSourceError(
                "CONTEXT_RESOURCE_TOO_LARGE",
                "The MCP resource exceeds the configured byte limit.",
            )
        return ContextDocument(uri=uri, text=joined, mime_type=mime_type)

    async def _assert_resource_advertised(self, uri: str) -> None:
        cursor: str | None = None
        seen_cursors: set[str] = set()
        for _ in range(MAX_CONTEXT_RESOURCE_PAGES):
            page = await self.list_resources(cursor=cursor)
            if any(item.uri == uri for item in page.data):
                return
            cursor = page.next_cursor
            if cursor is None:
                raise ContextSourceError(
                    "CONTEXT_RESOURCE_NOT_ALLOWED",
                    "The requested resource was not advertised by the configured source.",
                )
            if cursor in seen_cursors:
                raise ContextSourceError(
                    "CONTEXT_SOURCE_PROTOCOL_ERROR",
                    "The MCP context source repeated a pagination cursor.",
                )
            seen_cursors.add(cursor)
        raise ContextSourceError(
            "CONTEXT_SOURCE_PROTOCOL_ERROR",
            "The MCP context source exceeded the resource pagination limit.",
        )

    def _validate_uri(self, uri: str) -> None:
        try:
            _parse_restricted_uri(uri, namespace_prefix=False)
        except ValueError as error:
            raise ContextSourceError(
                "CONTEXT_RESOURCE_NOT_ALLOWED",
                "The requested resource URI is outside the configured allowlist.",
            ) from error
        if not self._uri_allowed(uri):
            raise ContextSourceError(
                "CONTEXT_RESOURCE_NOT_ALLOWED",
                "The requested resource URI is outside the configured allowlist.",
            )

    def _uri_allowed(
        self,
        uri: str,
        *,
        purpose: ContextImportPurpose | None = None,
    ) -> bool:
        try:
            candidate = _parse_restricted_uri(uri, namespace_prefix=False)
        except ValueError:
            return False
        for policy in self.config.allowed_uri_prefixes:
            if purpose is not None and purpose not in policy.purposes:
                continue
            prefix = _parse_restricted_uri(policy.prefix, namespace_prefix=True)
            if (
                candidate.scheme.casefold() == prefix.scheme.casefold()
                and candidate.netloc.casefold() == prefix.netloc.casefold()
                and candidate.path.startswith(prefix.path)
            ):
                return True
        return False
