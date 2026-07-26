"""Versioned job-description API contracts."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator


class JobDescriptionCreateRequest(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    company: str | None = Field(default=None, max_length=200)
    text: str = Field(min_length=1, max_length=20_000)

    @field_validator("text")
    @classmethod
    def validate_text(cls, value: str) -> str:
        if not value.strip() or len(value) < 50:
            raise ValueError("Job description text must contain 50 through 20,000 characters.")
        return value


class JobSkillReplaceInput(BaseModel):
    canonical_skill_id: str = Field(min_length=1, max_length=128)
    requirement: Literal["required", "preferred"]
    source_sentence: str | None = Field(default=None, max_length=2_000)


class JobSkillReplaceRequest(BaseModel):
    expected_revision: int = Field(ge=1)
    confirm: Literal[True]
    skills: list[JobSkillReplaceInput] = Field(min_length=1, max_length=100)


class JobSkillResponse(BaseModel):
    id: UUID
    canonical_skill_id: str
    display_name: str
    requirement: str
    source_sentence: str | None
    origin: str
    parser_version: str | None


class JobDescriptionResponse(BaseModel):
    id: UUID
    title: str | None
    company: str | None
    text: str
    parser_version: str
    revision: int
    skills_confirmed: bool
    skills: list[JobSkillResponse]
    created_at: datetime
    updated_at: datetime
