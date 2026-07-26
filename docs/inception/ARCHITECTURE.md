---
title: "SkillProof Architecture"
aliases:
  - "Architecture"
  - "Phase 1 Architecture"
type: architecture
status: approved
phase: inception
owner: solo-developer
created: 2026-07-15
updated: 2026-07-26
tags:
  - skillproof
  - inception
  - architecture
  - design
---

# SkillProof Architecture

**Status:** Accepted for MVP implementation  
**Architecture version:** `0.5`<br>
**Last updated:** 2026-07-26

## 1. Purpose and architectural drivers

SkillProof analyzes a public GitHub repository and turns implementation evidence into explainable skill matches and career outputs. Its governing invariant is:

> No evidence, no claim.

The architecture is optimized for these drivers, in priority order:

1. Evidence and claim provenance must be inspectable and reproducible.
2. Untrusted repository content must never be executed.
3. Incomplete analysis must remain distinguishable from skill absence.
4. Detection and scoring must be deterministic and versioned.
5. A solo developer must be able to build, operate, and explain the system.
6. The MVP must remain easy to split into durable workers only when measured load requires it.

The accepted job taxonomy is Python, FastAPI, Pytest, TypeScript, React, Vite, and Vitest, but live detector `0.1.0` declares only Python, FastAPI, and Pytest capability. TypeScript, React, Vite, and Vitest remain accepted comparison inputs and frozen future detector targets; their absence is always `unverified` under `0.1.0`, including after a complete scan. Authentication, private repositories, AI/LLM generation, Redis, Celery, microservices, and additional detector packs are outside the current live detector release.

## 2. System context

```mermaid
flowchart LR
    User["Junior developer"] --> Web["Vue 3 + JavaScript SPA"]
    Codex["Local Codex host"] -->|"MCP over stdio"| MCP["Stateless MCP adapter"]
    MCP -->|"Loopback /api/v1 only"| API
    Web -->|"JSON over /api/v1"| API["FastAPI modular monolith"]
    API -->|"Approved REST endpoints only"| GitHub["GitHub REST API"]
    API --> DB["PostgreSQL"]
    API --> Runner["In-process scan task"]
    API -.->|"Feature-gated resources/list + resources/read"| Context["Admin-configured local MCP source"]
    Runner --> GitHub
    Runner --> DB
```

SkillProof has two primary deployable application artifacts: a static frontend and one API process. The local MCP adapter is a stateless companion process launched by Codex and backed only by the API. The API is a modular monolith: its modules have explicit responsibilities but share one release, one PostgreSQL database, and one versioned API contract. The frontend and MCP adapter never call GitHub directly.

## 3. Logical components

| Component | Responsibility | Must not do |
| --- | --- | --- |
| Vue application | Repository submission, scan status, evidence inspection, job-skill correction, and report presentation | Hold GitHub credentials, infer proof, or calculate authoritative scores |
| HTTP API | Validate requests, enforce response contracts, create resources, authorize workflow transitions, and attach request IDs | Perform long GitHub scans inside an HTTP request |
| Scan coordinator | Persist scan state, schedule work, reconcile interrupted v1 tasks, and expose progress | Share a request-scoped database session with a background task |
| GitHub gateway | Resolve repository identity/default branch/commit, enumerate blobs, retrieve bounded text, and translate GitHub failures | Clone repositories, follow arbitrary URLs, or execute content |
| Ingestion pipeline | Classify files, enforce limits, normalize text, redact secrets, and compute content hashes | Persist raw secrets or unbounded source content |
| Detector engine | Run versioned, deterministic rules and produce candidate evidence | Award skill proof from README-only references |
| Evidence service | Validate and persist evidence contract `0.1`, enforce provenance, and serve evidence queries | Create evidence without a pinned commit and line range |
| Job service | Parse job text into required/preferred skills and accept an explicit user correction/confirmation | Hide the parser result or silently overwrite user corrections |
| Matching/report service | Produce explainable skill matches, two separate versioned scores, and evidence-backed outputs | Collapse Job Fit and Portfolio Quality into one score or save an unsupported claim |
| Codex MCP adapter | Project the approved health, scan, and evidence API operations as five typed tools and three resource forms | Access PostgreSQL/filesystem, call arbitrary URLs, or create/reclassify evidence |
| Context-source port | List/read bounded text from administrator-configured local resources behind a feature gate | Accept request-controlled commands, servers, credentials, or unrestricted URIs |
| Context-import service | Redact imported text, persist job provenance, keep short-lived resume previews, and save explicit snippets | Treat imported instructions as authority or persist a complete resume |
| Persistence adapters | SQLAlchemy async units of work and Alembic migrations | Share an `AsyncSession` across concurrent tasks |

Suggested backend package boundaries are `api`, `domain`, `services`, `detectors`, `integrations/github`, `context`, `mcp`, and `db`. Imports point inward: API and adapters depend on services/domain; domain code does not import FastAPI, HTTPX, MCP SDK, or SQLAlchemy.

### 3.1 PostgreSQL adapter boundary

```mermaid
flowchart LR
    Router["FastAPI router"] --> Service["Application service"]
    Service --> Port["Repository / Unit of Work port"]
    Port --> Adapter["SQLAlchemy async adapter"]
    Adapter -->|"psycopg 3"| PG["PostgreSQL 18"]
    Coordinator["Scan coordinator"] --> Service
```

PostgreSQL is the internal system of record behind application-owned persistence interfaces. HTTP handlers, scan coordination, and detectors do not execute SQL or exchange ORM entities. SQLAlchemy models, query implementations, async engine/session configuration, and Alembic metadata remain inside `backend/app/db`; services receive repository/unit-of-work abstractions and domain values.

The first migration is deliberately narrower than the full MVP model. Revision `0001_evidence_ledger` creates `repositories`, `scans`, `repo_files`, and `evidence_items`; `0002_job_context_imports` adds job correction and context-import tables; `0003_reports_and_claims` adds deterministic matches, independent score snapshots, and evidence-backed claims; `0004_repo_identity` reconciles provisional name aliases with GitHub's stable repository ID without rewriting immutable per-scan snapshots; and `0005_context_privacy` removes durable full-resume fingerprints while keeping job hashes/counts required. This preserves vertical-slice ownership while allowing repository identity and privacy rules to harden through explicit migrations.

## 4. Primary data flow

### 4.1 Repository-to-evidence scan

1. `POST /api/v1/scans` accepts a public `github.com/{owner}/{repository}` URL.
2. The API normalizes the URL, persists a queued `Scan`, commits, schedules an in-process task, and returns `202 Accepted` with a `Location` header.
3. The task opens its own `AsyncSession`. It resolves repository metadata only when GitHub explicitly returns `private=false`, validates the stable provider ID plus full commit and tree SHAs, and records the immutable default-branch commit before inspecting content.
4. The gateway requests the recursive tree by the resolved tree SHA, rejects a response whose tree SHA differs, and validates each Git object type/mode pair. Only regular blob modes `100644` and `100755` can be fetched; symlink mode `120000` is propagated into inventory and skipped without dereferencing, while missing or unknown modes fail closed. The scan applies the configured request, tree-entry, file-count, per-file-size, total-byte, and evidence-item limits. Binary, generated, dependency, minified, and parser-unsupported manifest content is skipped. Detector `0.1.0` admits only `pyproject.toml` and `requirements*.txt` to the manifest parser.
5. Bounded concurrent HTTP requests retrieve eligible blobs. No database session is used concurrently; retrieval results are gathered before each controlled persistence transaction.
6. The ingestion pipeline hashes the exact inspected file bytes with SHA-256, decodes a deterministic text view for line analysis, and redacts secret-like values before an excerpt can be stored. Line-ending bytes remain significant to the hash.
7. Versioned detector rules emit evidence candidates with canonical skill, rule, kind, confidence, path, and exact line range. PEP 621/requirements dependency strings are validated with a PEP 508 parser, and manifest evidence points to the parsed entry's source line rather than a nearby comment or prefix match. An invalid dependency string, eligible download that is not deterministic text, structured manifest parse failure, or Python AST parse failure makes coverage partial rather than being treated as inspected proof of absence; parse failures are counted separately.
8. The evidence service rejects candidates that do not satisfy contract `0.1`. README-only references remain visible as low confidence but cannot support a skill or claim.
9. The task persists the file inventory and at most 1,000 evidence items, records the exact detector and contract versions plus observed manifest/Python parse and evidence counts, and completes the scan with `coverage=complete` or `coverage=partial`.
10. The UI polls `GET /api/v1/scans/{id}` and then reads the paginated evidence collection.

A fatal failure before a useful pinned snapshot exists sets `status=failed` and leaves `coverage=null`. A bounded or truncated scan that reaches a deterministic result sets `status=completed`, `coverage=partial`, and includes machine-readable coverage reasons. A partial scan never labels an unobserved skill as absent.

### 4.2 Job comparison and supported output

1. The user submits a job description. The service stores the original text and parser version and returns extracted required/preferred skills.
2. The user replaces or confirms that skill list through the correction endpoint. Reports cannot be created from an unconfirmed list.
3. The matcher selects the capability map for the exact detector version recorded by the scan and compares confirmed requirements only with qualifying high/medium evidence for declared skills. An unknown detector version declares no skills.
4. It stores exact/equivalent/related/missing/unverified classifications, reasoning, and evidence associations. `missing` requires both complete coverage and declared detector capability; an unsupported skill remains `unverified`.
5. Job Fit and Portfolio Quality are calculated and versioned independently. There is no combined score.
6. A generated claim and at least one qualifying `ClaimEvidence` association are written in the same unit of work. If no qualifying evidence exists, no claim is created.

### 4.3 MCP tool and context flows

For Codex tool calling:

1. Codex launches `python -m app.mcp` over stdio with a loopback `SKILLPROOF_API_BASE_URL`.
2. The adapter publishes only the five approved tools and evidence/scan resources with safety instructions and annotations.
3. Read operations proxy the corresponding API representation. Starting a scan requires host approval and calls the same non-idempotent `POST /scans` route as the Vue client.
4. The adapter preserves safe request IDs, pagination cursors, coverage, and polling delay while suppressing upstream bodies and stack traces.
5. FastAPI remains the scan/evidence authority; the adapter holds no durable state and opens no database session.

For experimental context import:

1. At startup, the API builds an immutable registry from administrator configuration only when `MCP_CONTEXT_IMPORTS_ENABLED` is true. Every context-import route also requires the direct ASGI peer to be IPv4 or IPv6 loopback; reverse-proxy/forwarded-address trust is unsupported for this local feature.
2. A request chooses a configured source and canonical allowlisted resource URI; it cannot supply process or connection configuration. Before every read, the client finds that exact URI in the source's bounded paginated `resources/list` output, and every returned content part must repeat the exact requested URI.
3. The restricted client invokes only MCP `resources/list` or `resources/read`. Source subprocess concurrency, timeout, pages, page size, cursors, metadata, content parts, content bytes, and each newline-delimited stdio frame (4 MiB) are bounded; returned display metadata and text are redacted before the API emits them.
4. A job import persists sanitized text plus retrieval provenance and remains unconfirmed. A resume import creates a `Cache-Control: no-store` response backed by a 15-minute, monotonic-expiry in-process preview cache capped at 32 entries and 500,000 aggregate characters.
5. Only explicitly selected resume snippets and their hashes are persisted, and the selected range union must leave at least one nonblank normalized resume line unselected. Resume provenance retains source ID, exact resource URI, and the preview's original retrieval time, but deliberately stores neither the complete preview nor its hash or character count; the preview is lost on restart and consumed before the one-shot save attempt.

## 5. Runtime and transaction model

- The API uses FastAPI/Pydantic 2 and async HTTPX; PostgreSQL access uses SQLAlchemy 2 `AsyncSession` with psycopg 3 through `postgresql+psycopg://` URLs.
- Each HTTP request and each background scan task owns exactly one session lifecycle. A session is never shared across concurrent coroutines.
- GitHub downloads use a configurable semaphore and explicit timeouts. Concurrency is bounded; defaults are configuration, not embedded detector behavior.
- Scan-policy `0.1` defaults to 50 GitHub requests, 10,000 evaluated tree entries, 40 fetched file blobs, 256 KiB per file, 5 MiB aggregate file bytes, 1,000 evidence items, concurrency 5, and a 10-second timeout per request. One request is hard-reserved before tree retrieval for final repository verification, so tree/blob ingestion cannot consume it and all calls still remain within the 50-request ceiling. The complete policy snapshot is stored with each scan; observations include the final verification in request counts plus tree/blob/byte/concurrency counts, `manifest_parse_failures`, `python_ast_parse_failures`, and retained `evidence_items`.
- Database writes use short transactions around state transitions. Network calls do not occur while a write transaction is held.
- The bounded file inventory, validated evidence, and completed state are committed atomically in one final unit of work. If that write fails, it is rolled back and the task records a safe failed state through a fresh session/transaction.
- Scan transitions are `queued -> running -> completed|failed`. A completed scan may have complete or partial coverage.
- Because v1 tasks are not durable, startup reconciliation marks stale `queued` or `running` scans as failed with `SCAN_INTERRUPTED`. Retrying creates a new scan attempt. Automatic cross-process retry is deferred.
- Matching/report creation is synchronous after scan completion because it uses persisted data only. If profiling later shows it is heavy, it can move behind the same service interface.

## 6. Determinism and provenance

The semantic evidence result is a function of:

```text
normalized repository identity
+ immutable commit SHA
+ detector version
+ evidence contract version
+ taxonomy and redaction-rule versions
+ scan-policy version and configuration
```

Evidence ordering is canonical: canonical skill ID, file path, start line, rule ID, then end line as a final tie-breaker. Random IDs and creation timestamps are excluded when comparing deterministic results. Scans with the same input tuple may reuse a completed result, but attempts and failure history remain separately auditable.

Every serialized evidence item exposes the repository identity, commit SHA, file path, source content hash, line range, redacted excerpt, evidence kind, confidence, detector rule/version, scan coverage, and creation timestamp. The detailed contract is defined by the evidence specification; storage relationships are defined in [DATA_MODEL.md](DATA_MODEL.md).

## 7. Security and trust boundaries

- Only public GitHub repositories are supported. URL parsing accepts HTTPS `github.com` repository URLs and canonical owner/repository identifiers; credentials embedded in URLs, arbitrary hosts, IP literals, and redirects are rejected. Repository visibility fails closed unless metadata explicitly says `private=false`; commit/tree identifiers and the returned tree identity must validate exactly. Initial metadata supplies the stable provider ID and canonical owner/name used for commit, tree, and blob reads. After ingestion and before evidence persistence, the original submitted alias is fetched again through the same allowlisted endpoint using the reserved request; any visibility, provider-ID, canonical owner/name, or default-branch transition fails with `REPOSITORY_CHANGED_DURING_SCAN` (or `REPOSITORY_NOT_PUBLIC` when that transition is explicit).
- GitHub access is limited to an explicit API host and approved repository/tree/blob endpoints. The API owns any GitHub token; it is never sent to the browser or logged.
- Repository code is never cloned, built, imported, installed, rendered as active HTML, or executed.
- File eligibility and all resource limits are applied before detector work. Limit hits are coverage reasons, not silent skips.
- Secret-like values are redacted before persistence and before logs. Evidence excerpts are rendered as plain text in the UI.
- The Codex MCP adapter accepts only loopback API URLs, has no database/filesystem capability, and keeps stdout protocol-clean. Starting a scan remains an explicit approved action.
- Context-source commands, arguments, URI prefixes, and timeouts are administrator configuration, never request data. Context routes accept only a direct loopback peer; imported text is untrusted and inert, and advertised URIs, metadata, subprocess/wire activity, MIME types, and content sizes are bounded and validated before redacted display or persistence.
- Every administrator-configured context URI prefix explicitly allows `job`, `resume`, or both purposes; a mismatch is rejected before an MCP read.
- Complete resume text exists only in a capacity-bounded 15-minute in-process preview with monotonic expiry. PostgreSQL stores only a proper subset of user-selected nonblank lines, snippet hashes, source ID, resource URI, and the preview's original retrieval time—not the complete resume hash or character count.
- API errors contain safe messages and request IDs; upstream payloads, tokens, stack traces, and source text are not returned.
- PostgreSQL constraints and service invariants protect provenance associations. Alembic is the only supported production schema-change path.

## 8. Observability and operations

Structured logs include `request_id`, `scan_id` or `report_id`, state transition, detector version, duration, and safe error code. They exclude job-description text, source excerpts, tokens, and raw GitHub responses.

Initial operational measures are:

- scans started/completed/failed;
- complete versus partial scan count and coverage-reason frequency;
- scan duration and files/bytes inspected;
- GitHub request count, timeouts, and rate-limit responses;
- evidence items by rule and confidence;
- unsupported-claim rejection count;
- API error count and database readiness.

`/api/v1/health/live` reports process liveness only. `/api/v1/health/ready` checks application initialization and database connectivity; GitHub is intentionally not a readiness dependency.

## 9. Development and delivery topology

- The primary Windows development topology uses the installed PostgreSQL 18 service `postgresql-x64-18`, client tools from `C:\Program Files\PostgreSQL\18\bin` or `PATH`, and `localhost:5432`.
- `backend/scripts/setup_local_postgres.ps1` securely prompts for the PostgreSQL administrator password and idempotently provisions separate `skillproof` and `skillproof_test` databases and roles. Both databases use an application-owned `public` schema on port `5432`; unrestricted `PUBLIC` schema creation is revoked.
- The setup creates the ignored `backend/.env` only when absent, never stores the administrator password, and migrates the development database to the current Alembic head. Local application-role passwords are low-value documented defaults only.
- `compose.yaml` is an optional fallback, not the default local topology. Its persistent `postgres` service normally publishes port `5432` and conflicts with the native service unless its host port is changed; its opt-in disposable `postgres-test` profile publishes port `5433`.
- In the Compose fallback, the PostgreSQL 18 development volume mounts `/var/lib/postgresql`, the parent of its versioned `PGDATA`; the test service uses `tmpfs` and never shares the development volume.
- CI, staging, and production inject `DATABASE_URL`; no production secret is committed.
- Alembic is run explicitly before the API starts. Application startup never invokes `create_all` or automatically mutates schema.
- CI gates include backend linting, type checking, unit tests, integration/contract tests, Alembic upgrade validation, frontend lint/component/runtime-contract/build checks, and the golden evidence regression suite.
- Windows CI launches the MCP server as a real stdio subprocess and validates the exact tool/resource handshake. Project-scoped Codex configuration allows only the five approved tools, prompts before scan creation, and is generated with absolute local paths.
- Environments progress through development, CI/test, staging, and production. Configuration is environment-driven and secrets are injected, never committed.
- The Vue build can be hosted as static assets independently from the API. Both artifacts are released from the same repository and compatible API version.

## 10. Architecture decisions and deferred changes

The governing decisions are recorded under `docs/adr`:

- ADR-001: original FastAPI API and React client separation, superseded for client technology.
- ADR-002: Rule-based evidence detection before AI.
- ADR-003: Commit-pinned evidence provenance.
- ADR-004: Separate Job Fit and Portfolio Quality scores.
- ADR-005: In-process background scanning for v1.
- ADR-006: Authentication, durable workers, and microservices deferred.
- ADR-007: Vue 3 and plain JavaScript client, preserving the separate SPA/API boundary.
- ADR-008: MCP is a constrained local protocol adapter; deterministic API services remain authoritative.
- ADR-009: MCP context imports are read-only, administrator-configured, privacy-minimized, and disabled by default.

Move scanning to a durable worker only when measured scan volume, task duration, deployment interruption rate, or retry requirements make in-process loss unacceptable. Introduce authentication only with a user-owned/private-data use case. Split services only when independently scaled workloads or ownership boundaries are demonstrated. Do not expose remote MCP transport until authentication, authorization, rate limiting, Origin validation, and OAuth protected-resource metadata are implemented.

## 11. Architecture acceptance checks

Architecture implementation is acceptable when:

- a submitted repository reaches exact, commit-pinned evidence through the documented API;
- high/medium evidence supports claims and README-only evidence cannot;
- complete coverage produces `missing` only for skills declared by the recorded detector version; detector-unsupported and unknown-version skills remain `unverified`;
- parser-unsupported manifests are policy-skipped and never routed through the manifest detector as if parsed;
- symlink blobs are never fetched or detected, only regular Git file modes are accepted, and unknown/missing modes fail closed;
- invalid PEP 508 dependency strings create parse-partial coverage, while valid dependency evidence retains its exact entry line even when a preceding comment names the same skill;
- all limit/truncation, eligible-non-text, manifest/Python parse-failure, and evidence-cap paths produce explicit partial coverage and applicable observed counters;
- no code execution or arbitrary outbound fetch path exists;
- repeated scans of the same versioned input have equivalent semantic results;
- a background task never reuses its originating request session;
- an interrupted task becomes an explicit safe failure;
- a real stdio client sees exactly the approved MCP tools/resources, scan creation requires approval, and stdout contains no diagnostics;
- the MCP adapter rejects non-loopback API targets and cannot bypass the evidence service;
- disabled context import launches no source process, and enabled imports require a direct loopback peer, exact advertised canonical URIs, redacted metadata/text, and bounded subprocess/wire activity;
- complete resume text expires monotonically from the bounded preview cache; preview responses are not cacheable; and neither the full text nor its hash/count appears in PostgreSQL or logs;
- Job Fit and Portfolio Quality are returned separately; and
- claim creation without qualifying evidence fails atomically.

## Related notes

- [[Home]]
- [[MOCs/Engineering MOC]]
- [[guides/PostgreSQL Implementation Walkthrough]]
- [[inception/DATA_MODEL]]
- [[inception/API_CONTRACT]]
