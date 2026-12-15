---
title: "SkillProof API Contract"
aliases:
  - "API Contract"
  - "Phase 1 API Contract"
type: contract
status: approved
phase: inception
owner: solo-developer
created: 2026-07-15
updated: 2026-12-16
tags:
  - skillproof
  - inception
  - api
  - contract
---

# SkillProof API Contract

**Status:** Accepted for MVP implementation  
**API version:** `v1`  
**Evidence contract:** `0.1`  
**Base path:** `/api/v1`

## 1. Conventions

- JSON request and response bodies use `application/json` and `snake_case` field names.
- Resource IDs are opaque UUID strings. Clients must not infer ordering or type from them.
- Timestamps are UTC RFC 3339 strings, for example `2026-07-15T10:30:00Z`.
- Scores are JSON numbers from `0` through `100`, rounded to one decimal place for display. Stored calculation precision is not inferred from the response.
- Optional values that are not yet known are `null`; absent fields are reserved for fields not selected or not supported by that API version.
- Every response carries `X-Request-ID`. A caller-supplied valid `X-Request-ID` may be retained; otherwise the API generates one.
- Collection ordering is stable. Cursor pagination is used where a collection can grow.
- The frontend treats unknown enum values as displayable unknown states and does not fail the whole page.

## 2. Shared representations

### 2.1 Repository

```json
{
  "provider": "github",
  "identity": "github:octocat/example",
  "owner": "octocat",
  "name": "example",
  "url": "https://github.com/octocat/example"
}
```

Only `provider=github` is accepted in v1. Owner and repository name preserve GitHub display casing in response; `identity` is normalized for comparison.

### 2.2 Scan

```json
{
  "id": "9ec0aa44-ebac-471e-bbeb-82f34ef0fecd",
  "repository": {
    "provider": "github",
    "identity": "github:octocat/example",
    "owner": "octocat",
    "name": "example",
    "url": "https://github.com/octocat/example"
  },
  "status": "completed",
  "phase": "complete",
  "commit_sha": "0123456789abcdef0123456789abcdef01234567",
  "detector_version": "0.1.0",
  "taxonomy_version": "0.1.0",
  "redaction_version": "0.1.0",
  "evidence_contract_version": "0.1",
  "scan_policy_version": "0.1",
  "coverage": {
    "state": "complete",
    "reasons": [],
    "files_discovered": 24,
    "files_inspected": 12,
    "files_skipped_by_policy": 12,
    "bytes_inspected": 48219,
    "limits": {
      "github_requests": 50,
      "tree_entries": 10000,
      "file_blobs": 40,
      "per_file_bytes": 262144,
      "total_file_bytes": 5242880,
      "evidence_items": 1000,
      "concurrency": 5,
      "request_timeout_seconds": 10
    },
    "observed": {
      "github_requests": 15,
      "tree_entries": 24,
      "file_blobs": 12,
      "largest_file_bytes": 9012,
      "total_file_bytes": 48219,
      "python_ast_parse_failures": 0,
      "manifest_parse_failures": 0,
      "evidence_items": 18,
      "maximum_concurrency": 5
    }
  },
  "error": null,
  "created_at": "2026-07-15T10:30:00Z",
  "started_at": "2026-07-15T10:30:01Z",
  "completed_at": "2026-07-15T10:30:04Z"
}
```

`status` is one of `queued`, `running`, `completed`, or `failed`. `phase` is one of `queued`, `resolving_repository`, `enumerating_tree`, `fetching_files`, `detecting`, `persisting`, `complete`, or `failed` and is informational.

`coverage` is `null` until a deterministic completed result exists. Its `state` is `complete` or `partial`. A failed scan has `coverage=null`; a completed partial scan remains usable but must not imply that an unobserved skill is absent.

Coverage reason codes are:

- `github_tree_truncated`
- `request_limit_reached`
- `tree_entry_limit_reached`
- `file_count_limit_reached`
- `total_byte_limit_reached`
- `eligible_file_too_large`
- `eligible_file_fetch_failed`
- `eligible_file_not_text`
- `eligible_manifest_parse_failed`
- `eligible_python_ast_parse_failed`
- `evidence_item_limit_reached`
- `github_rate_limit_reached`
- `upstream_timeout_after_partial_result`

Policy exclusions identified before retrieval, such as symlink, binary, dependency, generated, minified, and parser-unsupported manifest files, increase `files_skipped_by_policy` but do not by themselves make coverage partial. Git tree entries must carry a recognized type/mode combination: regular blobs `100644`/`100755` may be fetched, symlink blobs `120000` are recorded with `skip_reason=symlink_file` without a blob request, and a missing/unknown mode fails with safe `GITHUB_TREE_UNREADABLE`. Detector `0.1.0` classifies only `pyproject.toml` and `requirements*.txt` as eligible manifests; `Pipfile`, `poetry.lock`, `pdm.lock`, `setup.cfg`, and `setup.py` are recorded with `skip_reason=unsupported_manifest_type` rather than being silently routed through a parser that cannot inspect them. Eligible dependency strings are validated as PEP 508 requirements and evidence provenance uses the exact parsed entry line; invalid strings or an unsupported dependency table inside an eligible `pyproject.toml` produce `eligible_manifest_parse_failed`, not high evidence. An allowlisted eligible file that downloads but is not deterministic text produces `eligible_file_not_text`. An eligible structured manifest/Python file that cannot be parsed produces `eligible_manifest_parse_failed`/`eligible_python_ast_parse_failed` and increments the corresponding observed parse-failure counter. A safety/resource limit that prevents an otherwise eligible file/evidence item from being retained also makes coverage partial.

A failed scan's embedded safe error uses this smaller representation:

```json
{
  "code": "REPOSITORY_NOT_FOUND",
  "message": "The public repository could not be found."
}
```

### 2.3 Evidence item

```json
{
  "id": "4a47e339-b59b-4b4d-ad58-bfc56b4d47d2",
  "contract_version": "0.1",
  "canonical_skill_id": "fastapi",
  "rule_id": "python.fastapi.route_decorator",
  "detector_version": "0.1.0",
  "repository": "github:octocat/example",
  "commit_sha": "0123456789abcdef0123456789abcdef01234567",
  "path": "backend/app/main.py",
  "content_hash": "ef12e4c75a1dbc72c641ca357a9a983339b5557dc0fb14f17c58366e54231c0c",
  "start_line": 12,
  "end_line": 14,
  "redacted_excerpt": "@app.get(\"/health\")\nasync def health():\n    return {\"status\": \"ok\"}",
  "evidence_kind": "route",
  "confidence": "high",
  "coverage_state": "complete",
  "created_at": "2026-07-15T10:30:04Z",
  "claim_eligible": true
}
```

`confidence` is `high`, `medium`, or `low`. `claim_eligible` is derived, never caller-supplied: contract `0.1` returns `true` only for valid high/medium evidence from a completed scan. README-only evidence is low confidence and always returns `false`.

The content hash is the lowercase SHA-256 hex digest of the exact inspected file bytes; it has no algorithm prefix. The evidence item's semantic equality excludes `id` and `created_at`. Evidence collections are ordered by canonical skill ID, path, start line, rule ID, and then end line as a tie-breaker.

### 2.4 Job skill

```json
{
  "id": "d6bb8713-5841-42ae-88a8-606a9b20e60a",
  "canonical_skill_id": "fastapi",
  "display_name": "FastAPI",
  "requirement": "required",
  "source_sentence": "Build production APIs using FastAPI.",
  "origin": "parser",
  "parser_version": "0.1.0"
}
```

`requirement` is `required` or `preferred`. `origin` is `parser` before correction and `user` for a corrected or explicitly confirmed replacement list. `parser_version` is inherited from the job description for parser output and is `null` for user-origin replacement items.

### 2.5 Error envelope

All endpoint-level errors use one shape:

```json
{
  "code": "VALIDATION_ERROR",
  "message": "The request contains invalid fields.",
  "details": {
    "fields": [
      {
        "field": "repository_url",
        "code": "unsupported_host",
        "message": "Only public github.com repository URLs are supported."
      }
    ]
  },
  "request_id": "req_01J2KFH6T0B14N5AS19YFQBC7Z"
}
```

`details` is an optional object and must contain only safe field-level or conflict information. No upstream body, token, stack trace, raw source, or secret-like value is returned.

Stable endpoint error codes are:

| HTTP | Code | Meaning |
| --- | --- | --- |
| 400 | `MALFORMED_JSON` | Body is not valid JSON |
| 404 | `RESOURCE_NOT_FOUND` | Local resource ID does not exist |
| 409 | `RESOURCE_VERSION_CONFLICT` | Correction used a stale revision |
| 409 | `SCAN_NOT_COMPLETE` | A report was requested before scan completion |
| 409 | `JOB_SKILLS_NOT_CONFIRMED` | A report was requested before user confirmation |
| 409 | `NO_QUALIFYING_EVIDENCE` | A requested supported output has no high/medium evidence |
| 422 | `VALIDATION_ERROR` | Schema or field validation failed |
| 422 | `UNSUPPORTED_REPOSITORY_HOST` | URL is not an accepted public GitHub repository URL |
| 429 | `RATE_LIMITED` | SkillProof request limit was reached; includes `Retry-After` |
| 500 | `INTERNAL_ERROR` | Unexpected safe server error |
| 503 | `NOT_READY` | Required local dependency such as PostgreSQL is unavailable |

GitHub failures discovered after a scan is accepted are represented on the scan resource, not as a later HTTP response to `POST /scans`.

## 3. Scan endpoints

### 3.1 Start a scan

`POST /api/v1/scans`

Request:

```json
{
  "repository_url": "https://github.com/octocat/example"
}
```

Validation accepts the canonical HTTPS GitHub repository URL with an optional trailing slash or `.git` suffix and normalizes it. Query strings, fragments, embedded credentials, non-GitHub hosts, subpaths such as `/tree/...`, and private/inaccessible repositories are not accepted as successful scans. During asynchronous resolution, visibility fails closed unless GitHub metadata explicitly supplies `private=false`; the gateway requires a positive stable repository ID plus full 40-character commit/tree SHAs, requests the tree by that SHA, and rejects a returned tree identity that differs.

Response: `202 Accepted`

Headers:

```text
Location: /api/v1/scans/9ec0aa44-ebac-471e-bbeb-82f34ef0fecd
Retry-After: 2
```

Body is a Scan with `status=queued`, `phase=queued`, `commit_sha=null`, and `coverage=null`.

The endpoint always creates a scan attempt. Completed semantic results may be reused internally only after repository and commit resolution; reuse must still return a scan resource with auditable versions.

### 3.2 Read scan status

`GET /api/v1/scans/{scan_id}`

Response: `200 OK` with a Scan.

While queued/running, `Retry-After: 2` is returned. `404 RESOURCE_NOT_FOUND` is returned for an unknown ID. HTTP success does not mean the scan succeeded; clients inspect the resource `status` and embedded `error`.

Scan failure codes are stable values:

- `REPOSITORY_NOT_FOUND`
- `REPOSITORY_NOT_PUBLIC`
- `REPOSITORY_CHANGED_DURING_SCAN`
- `GITHUB_RATE_LIMITED`
- `GITHUB_TIMEOUT`
- `GITHUB_UNAVAILABLE`
- `GITHUB_TREE_UNREADABLE`
- `SCAN_LIMIT_PREVENTED_RESULT`
- `SCAN_INTERRUPTED`
- `SCAN_INTERNAL_ERROR`

### 3.3 List scan evidence

`GET /api/v1/scans/{scan_id}/evidence`

Query parameters:

| Name | Default | Rules |
| --- | --- | --- |
| `limit` | `50` | Integer `1..100` |
| `cursor` | none | Opaque cursor returned by the prior page |
| `canonical_skill_id` | none | Exact normalized skill filter |
| `confidence` | none | Repeatable `high`, `medium`, or `low` filter |
| `claim_eligible` | none | Boolean filter |

Response: `200 OK`

```json
{
  "data": [],
  "page": {
    "next_cursor": null,
    "limit": 50
  },
  "scan": {
    "id": "9ec0aa44-ebac-471e-bbeb-82f34ef0fecd",
    "status": "completed",
    "coverage": {
      "state": "partial",
      "reasons": ["file_count_limit_reached"]
    }
  }
}
```

Each `data` entry is an Evidence item. For a queued/running scan, return `409 SCAN_NOT_COMPLETE`; for a failed scan return the same code with safe scan-failure context. An empty completed collection is a successful `200`.

### 3.4 Read one evidence item

`GET /api/v1/scans/{scan_id}/evidence/{evidence_id}`

Response: `200 OK` with one Evidence item. Lookup is scoped to the scan in the path: an unknown evidence ID or an evidence item owned by another scan returns `404 RESOURCE_NOT_FOUND`. The stable route is the backing representation for exact MCP evidence resources.

## 4. Job-description endpoints

### 4.1 Parse a job description

`POST /api/v1/job-descriptions`

Request:

```json
{
  "title": "Junior Backend Engineer",
  "company": "Example Co",
  "text": "We require Python and FastAPI. React experience is preferred."
}
```

`text` is required and must contain 50 through 20,000 Unicode characters after the blank check. `title` and `company` are optional strings up to 200 characters.

Response: `201 Created`

```json
{
  "id": "d2471f88-2baa-44f9-8e48-3a3f54b66193",
  "title": "Junior Backend Engineer",
  "company": "Example Co",
  "text": "We require Python and FastAPI. React experience is preferred.",
  "parser_version": "0.1.0",
  "revision": 1,
  "skills_confirmed": false,
  "skills": [
    {
      "id": "d6bb8713-5841-42ae-88a8-606a9b20e60a",
      "canonical_skill_id": "python",
      "display_name": "Python",
      "requirement": "required",
      "source_sentence": "We require Python and FastAPI.",
      "origin": "parser",
      "parser_version": "0.1.0"
    },
    {
      "id": "431aeabe-080e-4ae0-b9c0-7bde952bce92",
      "canonical_skill_id": "fastapi",
      "display_name": "FastAPI",
      "requirement": "required",
      "source_sentence": "We require Python and FastAPI.",
      "origin": "parser",
      "parser_version": "0.1.0"
    },
    {
      "id": "4f56cbf4-5c29-4d57-b555-c0adb96b7b07",
      "canonical_skill_id": "react",
      "display_name": "React",
      "requirement": "preferred",
      "source_sentence": "React experience is preferred.",
      "origin": "parser",
      "parser_version": "0.1.0"
    }
  ],
  "created_at": "2026-07-15T11:00:00Z",
  "updated_at": "2026-07-15T11:00:00Z"
}
```

`skills` contains the parser's visible results. A parser result is never silently treated as user-confirmed.

### 4.2 Correct or confirm job skills

`PATCH /api/v1/job-descriptions/{job_description_id}/skills`

The request replaces the entire skill list. To confirm without changes, the client sends back the parsed list. Duplicate canonical skill IDs with the same requirement are invalid.

```json
{
  "expected_revision": 1,
  "confirm": true,
  "skills": [
    {
      "canonical_skill_id": "python",
      "requirement": "required",
      "source_sentence": "We require Python and FastAPI."
    },
    {
      "canonical_skill_id": "fastapi",
      "requirement": "required",
      "source_sentence": "We require Python and FastAPI."
    },
    {
      "canonical_skill_id": "react",
      "requirement": "preferred",
      "source_sentence": "React experience is preferred."
    }
  ]
}
```

At least one skill is required. `canonical_skill_id` must exist in taxonomy version `0.1`; unsupported free-form values return `422 VALIDATION_ERROR`. `confirm` must be `true` in v1.

Response: `200 OK` with the Job Description resource, `revision` incremented by one, `skills_confirmed=true`, and every returned skill `origin=user`.

A stale `expected_revision` returns `409 RESOURCE_VERSION_CONFLICT` without changing the resource.

### 4.3 Read a job description

`GET /api/v1/job-descriptions/{job_description_id}`

Response: `200 OK` with the current Job Description representation from section 4.1, including its current revision and confirmation state. An unknown ID returns `404 RESOURCE_NOT_FOUND`.

## 5. Experimental context-import endpoints

These endpoints are local-only, disabled by default, and return `404 FEATURE_DISABLED` when `MCP_CONTEXT_IMPORTS_ENABLED` is false. Every route requires its direct ASGI peer to be an IPv4 or IPv6 loopback address; forwarded client headers are not an authorization input, trusted-proxy rewriting is unsupported, and a reverse-proxied request is rejected. Enabling the implementation does not make it release-ready: activation remains contingent on the job correction, matching/report, and adversarial privacy gates. Sources and URI-prefix policies come only from administrator configuration; every prefix explicitly allows `job`, `resume`, or both purposes. Requests cannot supply commands, server URLs, credentials, arguments, environment, or allowlist policy.

### 5.1 List configured context sources

`GET /api/v1/context-sources`

Response: `200 OK`

```json
[
  {
    "id": "career-docs",
    "name": "Approved local career documents",
    "purposes": ["job", "resume"]
  }
]
```

Only configured source IDs, display names, and the aggregate administrator-approved purposes are returned. Display names are redacted, control-stripped, and bounded before serialization.

### 5.2 List allowlisted resources

`GET /api/v1/context-sources/{source_id}/resources`

Optional query parameter `cursor` is an opaque source cursor of at most 2,048 characters.

Response: `200 OK`

```json
{
  "data": [
    {
      "uri": "career://jobs/backend-engineer",
      "name": "backend-engineer.md",
      "title": "Backend Engineer",
      "description": "Approved job description",
      "mime_type": "text/markdown"
    }
  ],
  "next_cursor": null
}
```

Resources outside the administrator-configured canonical URI prefixes are omitted. Prefix-confusable URIs plus dot/backslash or encoded traversal are rejected before a source read. Resource names are nonblank and at most 500 characters; titles/descriptions are redacted, control-stripped, and capped at 2,000 characters; cursors are capped at 2,048 characters. A source page may advertise at most 500 resources. An unknown source returns `404 CONTEXT_SOURCE_NOT_FOUND`; a source process/list failure returns `502 CONTEXT_SOURCE_UNAVAILABLE`.

### 5.3 Import a job description

`POST /api/v1/job-descriptions/import`

Request:

```json
{
  "source_id": "career-docs",
  "resource_uri": "career://jobs/backend-engineer",
  "title": "Backend Engineer",
  "company": "Example Co"
}
```

The source ID is 1..64 characters from `[A-Za-z0-9._-]`; the resource URI is at most 2,048 characters. The exact URI must match an administrator-configured prefix whose purposes include `job`; a resume-only source or prefix is rejected before any MCP read. Before a permitted read, the restricted client must find the exact URI in at most 20 bounded `resources/list` pages and reject repeated cursors. It accepts at most 16 text/plain, text/markdown, or application/json content parts whose returned URI exactly equals the request, caps their combined UTF-8 content at 200,000 bytes, redacts it, and then applies the existing 50 through 20,000 Unicode-character job rule. Source subprocesses are globally capped at four, use a configured timeout of at most 60 seconds, reject any newline-delimited stdio frame over 4,194,304 bytes before SDK parsing, and discard child diagnostics.

Response: `201 Created` with the Job Description representation and `Location: /api/v1/job-descriptions/{id}`. The resource has `revision=1` and `skills_confirmed=false`. Persistence includes the sanitized text plus source ID, resource URI, retrieval timestamp, character count, and SHA-256 of that sanitized text. A report cannot use it until the user explicitly confirms a corrected revision.

### 5.4 Preview resume context

`POST /api/v1/resume-contexts/preview`

Request:

```json
{
  "source_id": "career-docs",
  "resource_uri": "career://resumes/current"
}
```

Response: `201 Created` with `Cache-Control: no-store`.

```json
{
  "id": "48cdde6c-11f3-4fa4-a87f-1de943198766",
  "source_id": "career-docs",
  "resource_uri": "career://resumes/current",
  "text": "Redacted preview text",
  "content_hash": "ef12e4c75a1dbc72c641ca357a9a983339b5557dc0fb14f17c58366e54231c0c",
  "created_at": "2026-07-26T10:30:00Z",
  "expires_at": "2026-07-26T10:45:00Z"
}
```

The exact URI must match an administrator-configured prefix whose purposes include `resume`; a job-only source or prefix is rejected before any MCP read. The redacted preview is limited to 50,000 Unicode characters and exists only in the API process for 15 minutes. Expiry is enforced with a monotonic clock; the cache holds at most 32 previews and 500,000 aggregate characters. It is intentionally lost on restart and is never persisted in full. The response's preview hash is ephemeral and must not be stored as resume provenance.

### 5.5 Persist selected resume snippets

`POST /api/v1/resume-contexts/{preview_id}/snippets`

Request:

```json
{
  "selections": [
    {
      "start_line": 3,
      "end_line": 5
    }
  ]
}
```

Between 1 and 20 one-based inclusive ranges are required. Every range must exist, select nonblank text, and keep total persisted snippet text at or below 2,000 characters. The union of the ranges must leave at least one nonblank normalized resume line unselected, so a short resume or several disjoint ranges can never persist the complete resume.

Response: `201 Created`

```json
[
  {
    "id": "df78414a-f088-4d03-ab4d-a398bb7bbd4e",
    "source_id": "career-docs",
    "resource_uri": "career://resumes/current",
    "text": "Selected redacted lines",
    "content_hash": "c8491b1a3f9f5f03f9417eedb11e97bf95db92c6ce2d88b2ed35a6152f78f38d",
    "created_at": "2026-07-26T10:35:00Z"
  }
]
```

The preview is consumed before selection validation/persistence so concurrent submissions have at-most-once semantics. The write stores one resume import-provenance row plus the selected snippets and their hashes. Resume provenance stores source ID, resource URI, and the preview's original retrieval time—not the later snippet-save time—while the full resume text, full-preview hash, and full-preview character count are all absent. An unknown, expired, already consumed, or restart-lost preview returns `404 RESUME_PREVIEW_EXPIRED`; a failed one-shot attempt requires creating a fresh preview.

Context-specific safe errors also include `CONTEXT_RESOURCE_NOT_ALLOWED`, `CONTEXT_RESOURCE_TOO_LARGE`, `INVALID_CONTEXT_RESOURCE`, and `UNSUPPORTED_CONTEXT_RESOURCE` as `422` responses; malformed source metadata/wire results use `502 CONTEXT_SOURCE_PROTOCOL_ERROR`; source transport failures use `502 CONTEXT_SOURCE_UNAVAILABLE`; and non-loopback peers receive `403 CONTEXT_IMPORT_LOCAL_ONLY`.

## 6. Report endpoints

### 6.1 Create a report

`POST /api/v1/reports`

Request:

```json
{
  "scan_id": "9ec0aa44-ebac-471e-bbeb-82f34ef0fecd",
  "job_description_id": "d2471f88-2baa-44f9-8e48-3a3f54b66193"
}
```

Preconditions:

- The scan is `completed` with a pinned commit.
- Partial scans are permitted but produce an explicit warning and never convert unobserved skills into definitive absence. Complete coverage permits `missing` only for a skill declared by the recorded detector version.
- Job skills are explicitly confirmed.
- Score input uses only evidence stored for that scan.

Response: `201 Created` with the complete Report resource and `Location: /api/v1/reports/{id}`. Matching is synchronous because all input is already persisted.

### 6.2 Read a report

`GET /api/v1/reports/{report_id}`

Response: `200 OK`

```json
{
  "id": "3f39cd31-acf1-408d-a239-0ef0581c8955",
  "scan_id": "9ec0aa44-ebac-471e-bbeb-82f34ef0fecd",
  "job_description_id": "d2471f88-2baa-44f9-8e48-3a3f54b66193",
  "repository": {
    "identity": "github:octocat/example",
    "commit_sha": "0123456789abcdef0123456789abcdef01234567"
  },
  "coverage": {
    "state": "complete",
    "reasons": []
  },
  "taxonomy_version": "0.1.0",
  "matcher_version": "0.1.1",
  "job_fit": {
    "score": 83.3,
    "version": "0.1",
    "required_coverage": 100.0,
    "preferred_coverage": 16.7,
    "weights": {
      "required": 0.8,
      "preferred": 0.2
    }
  },
  "portfolio_quality": {
    "score": 70.0,
    "version": "0.1",
    "components": [
      {
        "id": "tests",
        "value": 100.0,
        "weight": 0.3,
        "reason": "Qualifying test evidence was detected.",
        "evidence_ids": ["4a47e339-b59b-4b4d-ad58-bfc56b4d47d2"]
      }
    ]
  },
  "skill_matches": [
    {
      "job_skill_id": "d6bb8713-5841-42ae-88a8-606a9b20e60a",
      "canonical_skill_id": "fastapi",
      "normalized_job_skill": "fastapi",
      "normalized_repository_skill": "fastapi",
      "taxonomy_version": "0.1.0",
      "matcher_version": "0.1.1",
      "requirement": "required",
      "match_type": "exact",
      "awarded": true,
      "score_contribution": 40.0,
      "reason": "A qualifying FastAPI route declaration was detected.",
      "evidence_ids": ["4a47e339-b59b-4b4d-ad58-bfc56b4d47d2"]
    }
  ],
  "generated_claims": [
    {
      "id": "fc013568-e5f4-4d1f-8604-d47c42afc37e",
      "type": "interview_talking_point",
      "text": "Implemented FastAPI route handlers in a public project.",
      "scan_id": "9ec0aa44-ebac-471e-bbeb-82f34ef0fecd",
      "generation_rule_version": "0.1.0",
      "validity_state": "active",
      "evidence_ids": ["4a47e339-b59b-4b4d-ad58-bfc56b4d47d2"]
    }
  ],
  "warnings": [],
  "created_at": "2026-07-15T11:05:00Z"
}
```

`match_type` is `exact`, `equivalent`, `related`, `missing`, or `unverified`. Only exact or approved equivalent matches with qualifying evidence can set `awarded=true`. Related, missing, and unverified matches award no score. Matcher `0.1.1` selects a capability map from the exact detector version recorded on the scan. Detector `0.1.0` declares only Python, FastAPI, and Pytest. TypeScript, React, Vite, and Vitest are accepted taxonomy values but are `unverified`, never `missing`, under that detector even when coverage is complete; an unknown detector version fails closed in the same way. Within a declared detector capability, partial coverage produces `unverified`, while complete coverage may produce `missing`. Each match inherits the report's taxonomy and matcher versions.

Job Fit v0.1 is `80% required coverage + 20% preferred coverage` when both classes exist. If only required skills exist, required coverage supplies 100%; if only preferred skills exist, preferred coverage supplies 100%. Portfolio Quality uses its independent score version. No combined score exists.

Both score objects expose their component inputs and weights. A class that does not exist has coverage `null` and weight `0`; the present class has weight `1`. Portfolio Quality component IDs and weights are frozen by its score version before implementation.

Each generated claim contains at least one evidence ID whose item has `claim_eligible=true`. Claim creation and evidence associations are atomic; an unsupported claim is omitted or causes `409 NO_QUALIFYING_EVIDENCE` when specifically requested by a future endpoint.

## 7. Health endpoints

### 7.1 Liveness

`GET /api/v1/health/live`

Response: `200 OK`

```json
{
  "status": "ok",
  "version": "0.1.0"
}
```

This performs no external dependency call.

### 7.2 Readiness

`GET /api/v1/health/ready`

Response `200 OK` when application initialization and PostgreSQL connectivity pass:

```json
{
  "status": "ready",
  "checks": {
    "database": "ok"
  }
}
```

Response `503 NOT_READY` uses the standard error envelope. GitHub availability is not a readiness dependency.

## 8. Compatibility and contract tests

- Additive optional response fields may be introduced inside `v1`; removing or changing existing meaning requires `/api/v2`.
- Enum additions are additive. Clients must provide a safe unknown-state presentation.
- OpenAPI is generated by FastAPI and checked against the committed contract snapshot in CI.
- Contract tests cover every success status, every listed workflow conflict, validation errors, request IDs, partial coverage, and safe serialization of failures.
- Golden-fixture API tests assert exact evidence provenance fields and claim eligibility.
- Logs and error responses are tested to ensure fixture secrets and GitHub tokens never appear.

## 9. MCP protocol projection

The local stdio MCP process is a protocol adapter, not an independent API or persistence owner:

| MCP tool | Backing API | Annotation and contract |
| --- | --- | --- |
| `check_skillproof_health` | `GET /health/ready` | Read-only; returns readiness and safe request ID |
| `start_repository_scan` | `POST /scans` | Side-effecting, non-idempotent, open-world; explicit approval required |
| `get_scan_status` | `GET /scans/{scan_id}` | Read-only; preserves status, coverage, error, and polling delay |
| `list_scan_evidence` | `GET /scans/{scan_id}/evidence` | Read-only; preserves filters and opaque pagination |
| `get_evidence_item` | `GET /scans/{scan_id}/evidence/{evidence_id}` | Read-only exact provenance |

Resources are `skillproof://contracts/evidence/0.1`, `skillproof://scans/{scan_id}`, and `skillproof://scans/{scan_id}/evidence/{evidence_id}`. Results contain schema-validated structured content plus compact text. The adapter accepts only a loopback API base URL, carries no database state, logs only to stderr, and suppresses upstream bodies and stack traces when translating errors.

## 10. Authentication and owner-scoped authorization endpoints

SkillProof supports local accounts with Argon2id password hashing, short-lived `HS256` JWT access tokens (`Authorization: Bearer <token>`), and PostgreSQL-backed rotating refresh sessions (`ADR-010`).

- `/api/v1/health/*` remain public.
- `/api/v1/scans*` accept optional bearer auth: unauthenticated requests create and read anonymous scans (`owner_user_id = NULL`), while authenticated requests bind created scans to the caller and restrict access to the owner or `admin`. Malformed, expired, or revoked `Authorization` headers fail closed with `401`.
- `/api/v1/job-descriptions*`, `/api/v1/reports*`, and loopback-gated context-import endpoints require bearer auth (`401 AUTH_REQUIRED` when absent) and return `404 RESOURCE_NOT_FOUND` (or `404 RESUME_PREVIEW_EXPIRED`) on cross-owner access.

| Endpoint | Summary |
| --- | --- |
| `POST /api/v1/auth/register` | Register a `'user'` account (`201 Created`, rate-limited, `Cache-Control: no-store`) |
| `POST /api/v1/auth/login` | Authenticate credentials and issue access JWT + refresh token (`200 OK`, rate-limited, `Cache-Control: no-store`) |
| `POST /api/v1/auth/refresh` | Atomically rotate a refresh token and issue a fresh token pair; revokes session family on replay (`200 OK`, `Cache-Control: no-store`) |
| `POST /api/v1/auth/logout` | Revoke the current session family immediately (`204 No Content`, bearer auth required) |
| `POST /api/v1/auth/logout-all` | Revoke all active sessions for the current user (`204 No Content`, bearer auth required) |
| `GET /api/v1/auth/me` | Return current user and session identifier (`200 OK`, `Cache-Control: no-store`, bearer auth required) |
| `GET /api/v1/auth/sessions` | List active non-expired sessions for the current user (`200 OK`, `Cache-Control: no-store`, bearer auth required) |
| `DELETE /api/v1/auth/sessions/{session_id}` | Revoke one owned session family (`204 No Content`, `404` if not owned, bearer auth required) |

## Related notes

- [[Home]]
- [[MOCs/Engineering MOC]]
- [[inception/ARCHITECTURE]]
- [[inception/REQUIREMENTS]]
