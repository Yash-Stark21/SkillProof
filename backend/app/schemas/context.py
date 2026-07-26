"""API contracts for administrator-approved MCP context imports."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field

from app.domain.context import ContextImportPurpose


class ContextSourceResponse(BaseModel):
    id: str
    name: str
    purposes: list[ContextImportPurpose]


class ContextResourceResponse(BaseModel):
    uri: str
    name: str
    title: str | None = None
    description: str | None = None
    mime_type: str | None = None


class ContextResourcePageResponse(BaseModel):
    data: list[ContextResourceResponse]
    next_cursor: str | None = None


class ContextImportRequest(BaseModel):
    source_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9._-]+$")
    resource_uri: str = Field(min_length=1, max_length=2048)


class JobDescriptionImportRequest(ContextImportRequest):
    title: str | None = Field(default=None, max_length=200)
    company: str | None = Field(default=None, max_length=200)


class ResumePreviewResponse(BaseModel):
    id: UUID
    source_id: str
    resource_uri: str
    text: str
    content_hash: str
    created_at: datetime
    expires_at: datetime


class ResumeSnippetSelection(BaseModel):
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)


class ResumeSnippetCreateRequest(BaseModel):
    selections: list[ResumeSnippetSelection] = Field(min_length=1, max_length=20)


class ResumeSnippetResponse(BaseModel):
    id: UUID
    source_id: str
    resource_uri: str
    text: str
    content_hash: str
    created_at: datetime
