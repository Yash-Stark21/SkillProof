"""Transport-neutral types for importing bounded context from approved sources."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol


class ContextSourceError(RuntimeError):
    """Safe, stable failure raised by an external context source."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class ContextImportPurpose(StrEnum):
    """Administrator-approved endpoint purpose for an imported resource."""

    JOB = "job"
    RESUME = "resume"


@dataclass(frozen=True, slots=True)
class ContextSourceSummary:
    id: str
    name: str
    purposes: tuple[ContextImportPurpose, ...]


@dataclass(frozen=True, slots=True)
class ContextResource:
    uri: str
    name: str
    title: str | None
    description: str | None
    mime_type: str | None


@dataclass(frozen=True, slots=True)
class ContextResourcePage:
    data: list[ContextResource]
    next_cursor: str | None


@dataclass(frozen=True, slots=True)
class ContextDocument:
    uri: str
    text: str
    mime_type: str


class ContextSource(Protocol):
    """Read-only MCP capability subset used by SkillProof."""

    @property
    def summary(self) -> ContextSourceSummary: ...

    def allows_import(self, uri: str, purpose: ContextImportPurpose) -> bool: ...

    async def list_resources(self, cursor: str | None = None) -> ContextResourcePage: ...

    async def read_resource(self, uri: str) -> ContextDocument: ...


class ContextSourceRegistry(Protocol):
    def list_sources(self) -> list[ContextSourceSummary]: ...

    def get_source(self, source_id: str) -> ContextSource | None: ...
