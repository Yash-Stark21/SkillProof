"""Short-lived in-process storage for redacted resume previews."""

from __future__ import annotations

import asyncio
import hashlib
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

RESUME_PREVIEW_TTL = timedelta(minutes=15)
MAX_RESUME_CHARACTERS = 50_000
MAX_PERSISTED_SNIPPET_CHARACTERS = 2_000
MAX_RESUME_PREVIEW_ENTRIES = 32
MAX_RESUME_PREVIEWS_PER_USER = 8
MAX_RESUME_PREVIEW_TOTAL_CHARACTERS = 500_000


@dataclass(frozen=True, slots=True)
class ResumePreviewRecord:
    id: UUID
    owner_user_id: UUID
    source_id: str
    resource_uri: str
    text: str
    content_hash: str
    created_at: datetime
    expires_at: datetime
    expires_monotonic: float


class ResumePreviewStore:
    """Single-process cache; losing previews on restart is intentional."""

    def __init__(
        self,
        *,
        clock: Callable[[], datetime] | None = None,
        monotonic_clock: Callable[[], float] | None = None,
        ttl: timedelta = RESUME_PREVIEW_TTL,
    ) -> None:
        if ttl <= timedelta(0) or ttl > RESUME_PREVIEW_TTL:
            raise ValueError("Resume preview TTL must be positive and at most 15 minutes.")
        self._records: dict[UUID, ResumePreviewRecord] = {}
        self._expiry_handles: dict[UUID, asyncio.TimerHandle] = {}
        self._lock = asyncio.Lock()
        self._clock = clock or (lambda: datetime.now(UTC))
        self._monotonic_clock = monotonic_clock or time.monotonic
        self._ttl = ttl

    async def create(
        self,
        *,
        source_id: str,
        resource_uri: str,
        sanitized_text: str,
        owner_user_id: UUID,
    ) -> ResumePreviewRecord:
        if not sanitized_text.strip():
            raise ValueError("The resume resource is blank.")
        if len(sanitized_text) > MAX_RESUME_CHARACTERS:
            raise ValueError(
                f"Resume context cannot exceed {MAX_RESUME_CHARACTERS} Unicode characters."
            )
        async with self._lock:
            now = self._clock()
            monotonic_now = self._monotonic_clock()
            self._purge(monotonic_now)
            user_count = sum(
                1 for item in self._records.values() if item.owner_user_id == owner_user_id
            )
            if user_count >= MAX_RESUME_PREVIEWS_PER_USER:
                raise ValueError(
                    "The resume preview cache is at capacity for your account; "
                    "retry after a preview expires."
                )
            if (
                len(self._records) >= MAX_RESUME_PREVIEW_ENTRIES
                or sum(len(item.text) for item in self._records.values())
                + len(sanitized_text)
                > MAX_RESUME_PREVIEW_TOTAL_CHARACTERS
            ):
                raise ValueError(
                    "The resume preview cache is at capacity; retry after a preview expires."
                )
            record = ResumePreviewRecord(
                id=uuid4(),
                owner_user_id=owner_user_id,
                source_id=source_id,
                resource_uri=resource_uri,
                text=sanitized_text,
                content_hash=hashlib.sha256(sanitized_text.encode("utf-8")).hexdigest(),
                created_at=now,
                expires_at=now + self._ttl,
                expires_monotonic=monotonic_now + self._ttl.total_seconds(),
            )
            self._records[record.id] = record
            self._expiry_handles[record.id] = asyncio.get_running_loop().call_later(
                self._ttl.total_seconds(),
                self._schedule_expiry,
                record.id,
            )
        return record

    async def get(
        self,
        preview_id: UUID,
        *,
        owner_user_id: UUID,
        is_admin: bool = False,
    ) -> ResumePreviewRecord | None:
        async with self._lock:
            self._purge(self._monotonic_clock())
            record = self._records.get(preview_id)
            if record is None:
                return None
            if not is_admin and record.owner_user_id != owner_user_id:
                return None
            return record

    async def consume(
        self,
        preview_id: UUID,
        *,
        owner_user_id: UUID,
        is_admin: bool = False,
    ) -> ResumePreviewRecord | None:
        async with self._lock:
            self._purge(self._monotonic_clock())
            existing = self._records.get(preview_id)
            if existing is None:
                return None
            if not is_admin and existing.owner_user_id != owner_user_id:
                return None
            record = self._records.pop(preview_id, None)
            self._cancel_expiry(preview_id)
            return record

    async def retained_count(self) -> int:
        """Return the in-memory entry count without triggering lazy cleanup."""

        async with self._lock:
            return len(self._records)

    def _purge(self, monotonic_now: float) -> None:
        expired = [
            preview_id
            for preview_id, record in self._records.items()
            if record.expires_monotonic <= monotonic_now
        ]
        for preview_id in expired:
            self._records.pop(preview_id, None)
            self._cancel_expiry(preview_id)

    def _cancel_expiry(self, preview_id: UUID) -> None:
        handle = self._expiry_handles.pop(preview_id, None)
        if handle is not None:
            handle.cancel()

    def _schedule_expiry(self, preview_id: UUID) -> None:
        self._expiry_handles.pop(preview_id, None)
        asyncio.create_task(
            self._expire(preview_id),
            name=f"resume-preview-expiry-{preview_id}",
        )

    async def _expire(self, preview_id: UUID) -> None:
        async with self._lock:
            self._records.pop(preview_id, None)


def select_resume_snippets(
    text: str,
    selections: list[tuple[int, int]],
) -> list[str]:
    """Select one-based inclusive line ranges and enforce a total persisted bound."""

    lines = text.splitlines()
    snippets: list[str] = []
    selected_line_indexes: set[int] = set()
    total = 0
    for start_line, end_line in selections:
        if start_line < 1 or end_line < start_line or end_line > len(lines):
            raise ValueError("A selected resume line range is invalid.")
        snippet = "\n".join(lines[start_line - 1 : end_line]).strip()
        if not snippet:
            raise ValueError("Selected resume snippets cannot be blank.")
        total += len(snippet)
        if total > MAX_PERSISTED_SNIPPET_CHARACTERS:
            raise ValueError(
                "Selected resume snippets exceed the 2,000-character persistence limit."
            )
        selected_line_indexes.update(range(start_line - 1, end_line))
        snippets.append(snippet)
    if not snippets:
        raise ValueError("Select at least one resume snippet.")
    meaningful_line_indexes = {
        index for index, line in enumerate(lines) if line.strip()
    }
    if meaningful_line_indexes.issubset(selected_line_indexes):
        raise ValueError(
            "Selected resume snippets cannot cover the complete resume."
        )
    return snippets
