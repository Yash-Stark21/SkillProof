"""Frozen, versioned MCP resource contracts.

These schemas are intentionally independent from the mutable HTTP response models.
Changing an API model must not silently rewrite a published MCP contract version.
"""

from __future__ import annotations

from typing import Final

EVIDENCE_CONTRACT_V0_1_JSON: Final = """\
{
  "$id": "skillproof://contracts/evidence/0.1",
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "additionalProperties": false,
  "description": "One immutable, redacted SkillProof evidence item with exact source provenance.",
  "properties": {
    "canonical_skill_id": {
      "maxLength": 128,
      "minLength": 1,
      "pattern": "^[a-z][a-z0-9_]*$",
      "type": "string"
    },
    "claim_eligible": {
      "type": "boolean"
    },
    "commit_sha": {
      "pattern": "^[0-9a-f]{40}$",
      "type": "string"
    },
    "confidence": {
      "enum": [
        "high",
        "medium",
        "low"
      ],
      "type": "string"
    },
    "content_hash": {
      "pattern": "^[0-9a-f]{64}$",
      "type": "string"
    },
    "contract_version": {
      "const": "0.1",
      "type": "string"
    },
    "coverage_state": {
      "enum": [
        "complete",
        "partial"
      ],
      "type": "string"
    },
    "created_at": {
      "format": "date-time",
      "type": "string"
    },
    "detector_version": {
      "maxLength": 32,
      "minLength": 1,
      "type": "string"
    },
    "end_line": {
      "description": "Inclusive final line; it must be greater than or equal to start_line.",
      "maximum": 2147483647,
      "minimum": 1,
      "type": "integer"
    },
    "evidence_kind": {
      "enum": [
        "manifest_dependency",
        "import",
        "route",
        "test",
        "component",
        "hook",
        "configuration",
        "language_syntax",
        "documentation_reference"
      ],
      "type": "string"
    },
    "id": {
      "format": "uuid",
      "type": "string"
    },
    "path": {
      "minLength": 1,
      "pattern": "^(?!/)(?!.*(?:^|/)\\\\.\\\\.(?:/|$))(?!.*\\\\\\\\).+$",
      "type": "string"
    },
    "redacted_excerpt": {
      "maxLength": 2000,
      "minLength": 1,
      "type": "string"
    },
    "repository": {
      "pattern": "^github:[A-Za-z0-9-]+/[A-Za-z0-9._-]+$",
      "type": "string"
    },
    "rule_id": {
      "maxLength": 255,
      "minLength": 1,
      "pattern": "^[a-z][a-z0-9_.-]*$",
      "type": "string"
    },
    "start_line": {
      "maximum": 2147483647,
      "minimum": 1,
      "type": "integer"
    }
  },
  "required": [
    "id",
    "contract_version",
    "canonical_skill_id",
    "rule_id",
    "detector_version",
    "repository",
    "commit_sha",
    "path",
    "content_hash",
    "start_line",
    "end_line",
    "redacted_excerpt",
    "evidence_kind",
    "confidence",
    "coverage_state",
    "created_at",
    "claim_eligible"
  ],
  "title": "SkillProof Evidence Contract 0.1",
  "type": "object"
}"""
