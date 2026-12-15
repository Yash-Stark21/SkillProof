"""Privacy and expiry-independent behavior for resume preview selection."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from app.services.context_preview import (
    MAX_RESUME_CHARACTERS,
    MAX_RESUME_PREVIEW_ENTRIES,
    MAX_RESUME_PREVIEW_TOTAL_CHARACTERS,
    MAX_RESUME_PREVIEWS_PER_USER,
    ResumePreviewStore,
    select_resume_snippets,
)

OWNER_A = uuid4()
OWNER_B = uuid4()


@pytest.mark.asyncio
async def test_preview_store_hashes_and_consumes_full_text() -> None:
    store = ResumePreviewStore()
    record = await store.create(
        source_id="local-docs",
        resource_uri="file:///resume.txt",
        sanitized_text="First bullet\nSecond bullet",
        owner_user_id=OWNER_A,
    )

    assert len(record.content_hash) == 64
    assert await store.get(record.id, owner_user_id=OWNER_A) == record
    assert await store.consume(record.id, owner_user_id=OWNER_A) == record
    assert await store.get(record.id, owner_user_id=OWNER_A) is None


@pytest.mark.asyncio
async def test_preview_store_enforces_ownership_without_destroying_unowned_preview() -> None:
    store = ResumePreviewStore()
    record = await store.create(
        source_id="local-docs",
        resource_uri="file:///resume.txt",
        sanitized_text="First bullet\nSecond bullet",
        owner_user_id=OWNER_A,
    )

    assert await store.get(record.id, owner_user_id=OWNER_B) is None
    # Non-owner consume must fail cleanly without popping the owner's preview.
    assert await store.consume(record.id, owner_user_id=OWNER_B) is None
    assert await store.get(record.id, owner_user_id=OWNER_A) == record
    assert await store.consume(record.id, owner_user_id=OWNER_A) == record


@pytest.mark.asyncio
async def test_preview_store_allows_admin_consume_and_caps_per_user_entries() -> None:
    store = ResumePreviewStore()
    for index in range(MAX_RESUME_PREVIEWS_PER_USER):
        await store.create(
            source_id="local-docs",
            resource_uri=f"docs://approved/user-a-{index}",
            sanitized_text=f"Preview {index}",
            owner_user_id=OWNER_A,
        )

    with pytest.raises(ValueError, match="for your account"):
        await store.create(
            source_id="local-docs",
            resource_uri="docs://approved/user-a-overflow",
            sanitized_text="One too many for owner A",
            owner_user_id=OWNER_A,
        )

    other_record = await store.create(
        source_id="local-docs",
        resource_uri="docs://approved/user-b-0",
        sanitized_text="Preview for B",
        owner_user_id=OWNER_B,
    )
    consumed = await store.consume(other_record.id, owner_user_id=OWNER_A, is_admin=True)
    assert consumed == other_record


@pytest.mark.asyncio
async def test_preview_is_unavailable_after_process_local_store_restart() -> None:
    first_process_store = ResumePreviewStore()
    record = await first_process_store.create(
        source_id="local-docs",
        resource_uri="docs://approved/resume",
        sanitized_text="Process-local full resume text",
        owner_user_id=OWNER_A,
    )

    restarted_process_store = ResumePreviewStore()

    assert await restarted_process_store.get(record.id, owner_user_id=OWNER_A) is None
    assert await first_process_store.consume(record.id, owner_user_id=OWNER_A) == record


@pytest.mark.asyncio
async def test_preview_expires_after_fifteen_minutes() -> None:
    now = datetime(2026, 7, 26, 10, 0, tzinfo=UTC)
    current = [now]
    monotonic_now = [100.0]
    store = ResumePreviewStore(
        clock=lambda: current[0],
        monotonic_clock=lambda: monotonic_now[0],
    )
    record = await store.create(
        source_id="local-docs",
        resource_uri="docs://approved/resume",
        sanitized_text="A bounded resume preview",
        owner_user_id=OWNER_A,
    )

    current[0] = now + timedelta(minutes=15)
    monotonic_now[0] += timedelta(minutes=15).total_seconds()

    assert await store.get(record.id, owner_user_id=OWNER_A) is None


@pytest.mark.asyncio
async def test_preview_text_is_actively_evicted_without_another_preview_operation() -> None:
    store = ResumePreviewStore(ttl=timedelta(milliseconds=10))
    await store.create(
        source_id="local-docs",
        resource_uri="docs://approved/resume",
        sanitized_text="A short-lived full resume",
        owner_user_id=OWNER_A,
    )

    await asyncio.sleep(0.05)

    assert await store.retained_count() == 0


@pytest.mark.asyncio
async def test_preview_expiry_uses_monotonic_time_when_wall_clock_moves_backward() -> None:
    wall_now = [datetime(2026, 7, 26, 10, 0, tzinfo=UTC)]
    monotonic_now = [500.0]
    store = ResumePreviewStore(
        clock=lambda: wall_now[0],
        monotonic_clock=lambda: monotonic_now[0],
    )
    record = await store.create(
        source_id="local-docs",
        resource_uri="docs://approved/resume",
        sanitized_text="A bounded resume preview",
        owner_user_id=OWNER_A,
    )

    wall_now[0] -= timedelta(days=1)
    monotonic_now[0] += timedelta(minutes=15).total_seconds()

    assert await store.get(record.id, owner_user_id=OWNER_A) is None


@pytest.mark.asyncio
async def test_preview_store_rejects_new_entries_at_capacity() -> None:
    store = ResumePreviewStore()
    for index in range(MAX_RESUME_PREVIEW_ENTRIES):
        await store.create(
            source_id="local-docs",
            resource_uri=f"docs://approved/resume-{index}",
            sanitized_text=f"Preview {index}",
            owner_user_id=uuid4(),
        )

    with pytest.raises(ValueError, match="at capacity"):
        await store.create(
            source_id="local-docs",
            resource_uri="docs://approved/overflow",
            sanitized_text="One preview too many",
            owner_user_id=uuid4(),
        )


@pytest.mark.asyncio
async def test_preview_store_bounds_aggregate_text() -> None:
    store = ResumePreviewStore()
    entries = MAX_RESUME_PREVIEW_TOTAL_CHARACTERS // MAX_RESUME_CHARACTERS
    for index in range(entries):
        await store.create(
            source_id="local-docs",
            resource_uri=f"docs://approved/large-resume-{index}",
            sanitized_text="x" * MAX_RESUME_CHARACTERS,
            owner_user_id=uuid4(),
        )

    with pytest.raises(ValueError, match="at capacity"):
        await store.create(
            source_id="local-docs",
            resource_uri="docs://approved/aggregate-overflow",
            sanitized_text="x",
            owner_user_id=uuid4(),
        )


def test_resume_snippets_are_selected_by_verified_line_ranges() -> None:
    snippets = select_resume_snippets(
        "Heading\nBuilt a safe API.\nAdded tests.",
        [(2, 3)],
    )

    assert snippets == ["Built a safe API.\nAdded tests."]


@pytest.mark.parametrize(
    ("text", "selections"),
    [
        ("Short complete resume", [(1, 1)]),
        ("One\nTwo\nThree", [(1, 3)]),
        ("One\n\nTwo", [(1, 1), (3, 3)]),
        ("One\nTwo\nThree", [(1, 2), (2, 3)]),
    ],
)
def test_resume_snippet_selection_never_covers_the_complete_resume(
    text: str,
    selections: list[tuple[int, int]],
) -> None:
    with pytest.raises(ValueError, match="cannot cover the complete resume"):
        select_resume_snippets(text, selections)


@pytest.mark.parametrize("selection", [[(0, 1)], [(2, 1)], [(1, 4)], []])
def test_resume_snippet_selection_rejects_invalid_or_empty_ranges(
    selection: list[tuple[int, int]],
) -> None:
    with pytest.raises(ValueError):
        select_resume_snippets("One\nTwo", selection)
