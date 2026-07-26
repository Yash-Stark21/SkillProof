"""Small deterministic parser for the frozen SkillProof v0.1 taxonomy."""

from __future__ import annotations

import re
from dataclasses import dataclass

PARSER_VERSION = "0.1.0"

TAXONOMY: dict[str, tuple[str, tuple[str, ...]]] = {
    "python": ("Python", ("python",)),
    "fastapi": ("FastAPI", ("fastapi", "fast api")),
    "pytest": ("Pytest", ("pytest",)),
    "typescript": ("TypeScript", ("typescript", "type script")),
    "react": ("React", ("react", "react.js", "reactjs")),
    "vite": ("Vite", ("vite",)),
    "vitest": ("Vitest", ("vitest",)),
}

_PREFERRED_MARKERS = (
    "preferred",
    "nice to have",
    "nice-to-have",
    "bonus",
    "a plus",
    "desirable",
)
_SENTENCE_BOUNDARY = re.compile(r"(?<=[.!?])\s+|\r?\n+")


@dataclass(frozen=True, slots=True)
class ParsedJobSkill:
    canonical_skill_id: str
    display_name: str
    requirement: str
    source_sentence: str


def parse_job_skills(text: str) -> list[ParsedJobSkill]:
    """Return stable, source-linked taxonomy matches in first-appearance order."""

    found: dict[str, ParsedJobSkill] = {}
    for raw_sentence in _SENTENCE_BOUNDARY.split(text):
        sentence = " ".join(raw_sentence.split())
        if not sentence:
            continue
        lowered = sentence.casefold()
        requirement = (
            "preferred"
            if any(marker in lowered for marker in _PREFERRED_MARKERS)
            else "required"
        )
        for canonical_id, (display_name, aliases) in TAXONOMY.items():
            if canonical_id in found:
                continue
            if any(_contains_term(lowered, alias.casefold()) for alias in aliases):
                found[canonical_id] = ParsedJobSkill(
                    canonical_skill_id=canonical_id,
                    display_name=display_name,
                    requirement=requirement,
                    source_sentence=sentence,
                )
    return list(found.values())


def taxonomy_display_name(canonical_skill_id: str) -> str | None:
    entry = TAXONOMY.get(canonical_skill_id)
    return entry[0] if entry else None


def _contains_term(text: str, term: str) -> bool:
    pattern = rf"(?<![a-z0-9_]){re.escape(term)}(?![a-z0-9_])"
    return re.search(pattern, text) is not None
