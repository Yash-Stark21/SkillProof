"""PostgreSQL models for job inputs and privacy-minimized context imports."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.db.models import utc_now


class JobDescription(Base):
    __tablename__ = "job_descriptions"
    __table_args__ = (
        CheckConstraint(
            "char_length(text) BETWEEN 50 AND 20000",
            name="text_length",
        ),
        CheckConstraint("revision >= 1", name="revision_positive"),
        CheckConstraint(
            "confirmed_revision IS NULL OR confirmed_revision = revision",
            name="confirmed_current_revision",
        ),
        Index("ix_job_descriptions_owner_user_id", "owner_user_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    title: Mapped[str | None] = mapped_column(String(200), nullable=True)
    company: Mapped[str | None] = mapped_column(String(200), nullable=True)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    parser_version: Mapped[str] = mapped_column(String(32), nullable=False)
    taxonomy_version: Mapped[str] = mapped_column(String(32), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, default=1, server_default="1", nullable=False)
    confirmed_revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        onupdate=utc_now,
        nullable=False,
    )

    skills: Mapped[list[JobSkill]] = relationship(
        back_populates="job_description",
        passive_deletes=True,
    )
    context_import: Mapped[ContextImport | None] = relationship(
        back_populates="job_description",
        uselist=False,
    )


class JobSkill(Base):
    __tablename__ = "job_skills"
    __table_args__ = (
        UniqueConstraint(
            "job_description_id",
            "revision",
            "canonical_skill_id",
            "requirement",
            name="uq_job_skills_revision_skill_requirement",
        ),
        CheckConstraint("revision >= 1", name="revision_positive"),
        CheckConstraint(
            "requirement IN ('required', 'preferred')",
            name="requirement_valid",
        ),
        CheckConstraint("origin IN ('parser', 'user')", name="origin_valid"),
        Index("ix_job_skills_job_description_id", "job_description_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    job_description_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("job_descriptions.id", ondelete="RESTRICT"),
        nullable=False,
    )
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    canonical_skill_id: Mapped[str] = mapped_column(String(128), nullable=False)
    display_name: Mapped[str] = mapped_column(String(200), nullable=False)
    requirement: Mapped[str] = mapped_column(String(16), nullable=False)
    source_sentence: Mapped[str | None] = mapped_column(Text, nullable=True)
    origin: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=func.now(), nullable=False
    )

    job_description: Mapped[JobDescription] = relationship(back_populates="skills")


class ContextImport(Base):
    __tablename__ = "context_imports"
    __table_args__ = (
        CheckConstraint(
            "(kind = 'job_description' AND job_description_id IS NOT NULL "
            "AND content_hash IS NOT NULL AND character_count BETWEEN 50 AND 20000) "
            "OR (kind = 'resume' AND job_description_id IS NULL "
            "AND content_hash IS NULL AND character_count IS NULL)",
            name="kind_fields_consistent",
        ),
        CheckConstraint(
            "content_hash IS NULL OR content_hash ~ '^[0-9a-f]{64}$'",
            name="content_hash_sha256",
        ),
        Index("ix_context_imports_job_description_id", "job_description_id"),
        Index("ix_context_imports_owner_user_id", "owner_user_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    source_id: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_uri: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    character_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    job_description_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("job_descriptions.id", ondelete="RESTRICT"),
        nullable=True,
        unique=True,
    )
    retrieved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=func.now(), nullable=False
    )

    job_description: Mapped[JobDescription | None] = relationship(
        back_populates="context_import"
    )
    resume_snippets: Mapped[list[ResumeSnippet]] = relationship(
        back_populates="context_import",
        passive_deletes=True,
    )


class ResumeSnippet(Base):
    __tablename__ = "resume_snippets"
    __table_args__ = (
        CheckConstraint(
            "char_length(text) BETWEEN 1 AND 2000",
            name="text_length",
        ),
        CheckConstraint(
            "content_hash ~ '^[0-9a-f]{64}$'",
            name="content_hash_sha256",
        ),
        Index("ix_resume_snippets_context_import_id", "context_import_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    context_import_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("context_imports.id", ondelete="RESTRICT"),
        nullable=False,
    )
    text: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=func.now(), nullable=False
    )

    context_import: Mapped[ContextImport] = relationship(back_populates="resume_snippets")
