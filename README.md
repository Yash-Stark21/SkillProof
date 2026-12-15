# SkillProof

> No evidence, no claim.

SkillProof turns a public GitHub repository into an inspectable record of what its code demonstrates. It pins the repository to an immutable commit, applies deterministic detection rules without executing repository code, stores exact file and line provenance, and can compare that evidence with a user-confirmed job description.

The project is a local-development MVP built as a Vue 3 single-page application, a FastAPI modular monolith, PostgreSQL persistence, and an optional local Codex MCP adapter.

## Table of contents

- [What SkillProof does](#what-skillproof-does)
- [Current status](#current-status)
- [How a scan works](#how-a-scan-works)
- [Evidence, claims, and coverage](#evidence-claims-and-coverage)
- [Quick start on Windows](#quick-start-on-windows)
- [API examples](#api-examples)
- [HTTP API](#http-api)
- [Configuration](#configuration)
- [PostgreSQL and migrations](#postgresql-and-migrations)
- [Codex MCP integration](#codex-mcp-integration)
- [Testing](#testing)
- [Project structure](#project-structure)
- [Security and privacy](#security-and-privacy)
- [Known limitations](#known-limitations)
- [Documentation](#documentation)

## What SkillProof does

SkillProof supports an evidence-first workflow:

1. Submit an HTTPS URL for a public `github.com/owner/repository` repository.
2. Resolve the repository's default branch to one full commit SHA.
3. Inspect a bounded set of eligible text files through the GitHub REST API.
4. Detect Python, FastAPI, and Pytest signals with deterministic, versioned rules.
5. Store each result with its repository, commit, path, content hash, line range, confidence, rule, and redacted excerpt.
6. Review complete or partial scan coverage in the browser or API.
7. Optionally parse and confirm a job description, then create an evidence-backed comparison report.
8. Optionally expose the scan and evidence workflow to local Codex through five constrained MCP tools.

Repository code is never cloned, installed, imported, built, or executed.

## Current status

Phase 1 inception is complete. The repository now contains the core scan/evidence vertical slice plus backend job matching, reporting, and local MCP integrations.

| Capability | Status | Notes |
| --- | --- | --- |
| Public GitHub repository scan | Implemented | Commit-pinned, bounded, read-only GitHub REST ingestion |
| Evidence ledger | Implemented | Exact path, lines, hashes, redacted excerpt, confidence, and coverage |
| Browser scan journey | Implemented | Submit, poll, inspect coverage, and review evidence |
| Job parsing and confirmation | Implemented in API | Deterministic taxonomy parser with optimistic revision checks |
| Match report and claims | Implemented in API | Separate Job Fit and Portfolio Quality scores |
| Codex MCP adapter | Implemented | Five local stdio tools plus contract, scan, and evidence resources |
| MCP context imports | Experimental | Implemented, direct-loopback only, and disabled by default |
| Job/report browser screens | Not implemented | The current Vue UI covers repository scans and evidence only |
| Frontend-language detector | Not implemented | TypeScript, React, Vite, and Vitest remain unverified inputs |

## How a scan works

```mermaid
flowchart LR
    User["User"] --> Vue["Vue 3 SPA"]
    Codex["Local Codex"] --> MCP["SkillProof MCP adapter"]
    Vue -->|"JSON /api/v1"| API["FastAPI API"]
    MCP -->|"Loopback /api/v1"| API
    API --> PG["PostgreSQL 18"]
    API --> Task["In-process scan task"]
    Task -->|"Allowlisted REST reads"| GitHub["Public GitHub repository"]
    API -.->|"Feature-gated resources"| Context["Admin-approved local MCP source"]
```

The API persists a queued scan before scheduling work. The background task then:

1. validates that the repository is public;
2. resolves its stable GitHub identity, default branch, commit SHA, and tree SHA;
3. enumerates and classifies tree entries;
4. skips symlinks, binaries, generated output, dependencies, minified assets, and unsupported file types;
5. downloads eligible blobs with request, concurrency, file-count, and byte limits;
6. hashes the original bytes, parses deterministic text, and redacts secret-like values;
7. runs versioned detectors and builds a candidate evidence ledger;
8. re-verifies the repository identity; and
9. validates the completed ledger, then atomically persists the inventory, evidence, coverage, and completed state.

The frontend polls `GET /api/v1/scans/{id}`, honoring `Retry-After`, and follows opaque evidence cursors after completion.

## Evidence, claims, and coverage

### Detector scope

The accepted job taxonomy is Python, FastAPI, Pytest, TypeScript, React, Vite, and Vitest. Detector `0.1.0` can currently verify only:

| Skill | Strong signals |
| --- | --- |
| Python | Imports, selected typed functions, and selected module-level syntax |
| FastAPI | Parsed manifest dependencies, imports, and decorators on verified `FastAPI` or `APIRouter` instances |
| Pytest | Parsed manifest dependencies and `test_*` functions in test files |

Documentation mentions are returned as low-confidence evidence for inspection, but they are never claim-eligible. A completed scan marks evidence claim-eligible only when it has high or medium confidence and is not a documentation reference.

An evidence item looks like this:

```json
{
  "id": "4a47e339-b59b-4b4d-ad58-bfc56b4d47d2",
  "contract_version": "0.1",
  "canonical_skill_id": "fastapi",
  "rule_id": "fastapi.route_decorator",
  "detector_version": "0.1.0",
  "repository": "github:owner/repository",
  "commit_sha": "0123456789abcdef0123456789abcdef01234567",
  "path": "backend/app/main.py",
  "content_hash": "ef12e4c75a1dbc72c641ca357a9a983339b5557dc0fb14f17c58366e54231c0c",
  "start_line": 12,
  "end_line": 13,
  "redacted_excerpt": "@app.get(\"/health\")\nasync def health():",
  "evidence_kind": "route",
  "confidence": "high",
  "coverage_state": "complete",
  "created_at": "2026-07-15T10:30:04Z",
  "claim_eligible": true
}
```

The field semantics are defined in [Evidence Contract 0.1](docs/inception/EVIDENCE_CONTRACT.md). The repository's [golden corpus manifest schema](schemas/evidence-contract-v0.1.schema.json) uses the same frozen evidence vocabulary for detector fixtures.

### Complete versus partial coverage

Coverage is a statement about what the scanner was able to inspect, not a percentage score:

- `complete` means every file eligible under policy was deterministically inspected.
- `partial` means a relevant request, tree, file, byte, parser, or evidence limit prevented complete inspection.

Under partial coverage, missing evidence means **unverified**, not absent. A report uses `missing` only when the detector supports the skill, coverage is complete, and no qualifying evidence exists.

Scan policy `0.1` is frozen with these defaults:

| Limit | Value |
| --- | ---: |
| GitHub requests | 50 |
| Tree entries evaluated | 10,000 |
| File blobs fetched | 40 |
| Maximum bytes per file | 262,144 (256 KiB) |
| Maximum total file bytes | 5,242,880 (5 MiB) |
| Evidence items retained | 1,000 |
| Concurrent GitHub requests | 5 |
| Timeout per request | 10 seconds |

### Matching, scores, and claims

A report requires both a completed scan and an explicitly confirmed current revision of a job description.

- **Job Fit** compares confirmed requirements with qualifying evidence. Required and preferred skills receive 80% and 20% weights when both groups exist; if only one group exists, it receives 100%.
- **Portfolio Quality** does not read the job description. It assigns 30% to qualifying test evidence and 70% to implementation breadth across up to three distinct evidenced skills.
- The two scores remain separate; SkillProof does not combine them into one number.
- Each awarded skill produces an evidence-linked interview talking point. Unsupported claims are not created.

For example, qualifying FastAPI evidence for a required skill plus an unverified preferred React skill yields an 80.0 Job Fit score. If the repository independently contains qualifying test evidence and one implementation skill, its Portfolio Quality is 53.3. The different values answer different questions.

## Quick start on Windows

### Prerequisites

- Git
- Python 3.13 or 3.14; the backend requires `>=3.13,<3.15`
- Node.js 20 or newer; CI uses Node.js 22
- npm
- A PostgreSQL 18 server reachable at `localhost:5432` (the documented Windows service is `postgresql-x64-18`), or Docker Desktop for the optional database fallback
- PowerShell

Clone the repository:

```powershell
git clone https://github.com/Yash-Stark21/SkillProof.git
Set-Location SkillProof
```

### 1. Prepare the backend

Create the repository-local environment if it does not already exist. This example selects Python 3.13; use `-3.14` instead on a 3.14-only installation:

```powershell
py -3.13 -m venv backend\.venv
```

Install the backend and development dependencies without using global Python:

```powershell
Set-Location backend
.\.venv\Scripts\python.exe -c "import sys; print(sys.executable)"
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
Set-Location ..
```

### 2. Provision PostgreSQL

Choose either the native PostgreSQL service or the Compose fallback.

#### Native PostgreSQL 18 (primary)

The primary local database is the installed Windows PostgreSQL 18 service `postgresql-x64-18` on `localhost:5432`. The setup script requires PostgreSQL 18 client tools and an already-running server; it does not start or manage the Windows service.

From the repository root:

```powershell
powershell -ExecutionPolicy Bypass -File .\backend\scripts\setup_local_postgres.ps1
```

[`backend/scripts/setup_local_postgres.ps1`](backend/scripts/setup_local_postgres.ps1) securely prompts for the PostgreSQL administrator password. It creates the `skillproof` development database and isolated `skillproof_test` integration database, gives each application role ownership of its `public` schema, creates the ignored `backend/.env` when absent, and migrates the development schema to Alembic head.

Without `-Reset`, the script does not drop either database, but it does repair SkillProof-owned role passwords and attributes, database/schema ownership, memberships, and privileges. `-Reset` intentionally drops and recreates the two SkillProof databases. Do not place the PostgreSQL administrator password in a command, environment file, or repository.

#### Docker Compose (optional fallback)

Use `compose.yaml` if the native PostgreSQL service is not available. It runs PostgreSQL only; it does not package the API or frontend.

Its default development port is `5432` and conflicts with a running `postgresql-x64-18` service. This example keeps the native service running, publishes the container on `55432`, and waits for its health check:

```powershell
$env:SKILLPROOF_POSTGRES_PORT = "55432"
docker compose up -d --wait postgres
$env:DATABASE_URL = "postgresql+psycopg://skillproof:skillproof@localhost:55432/skillproof"
```

Keep `DATABASE_URL` set in every process that should use the Compose database. Step 3 applies the migration using whichever URL is active.

### 3. Start the API

```powershell
Set-Location backend
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m alembic current
.\.venv\Scripts\python.exe -m uvicorn app.main:app `
  --host 127.0.0.1 `
  --port 8000 `
  --reload `
  --loop app.core.event_loop:selector_event_loop
```

The explicit selector loop is required for the Windows async PostgreSQL runtime. Check the service from another terminal:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/v1/health/ready
```

Useful local URLs:

- Interactive API documentation: [`http://127.0.0.1:8000/docs`](http://127.0.0.1:8000/docs)
- ReDoc: [`http://127.0.0.1:8000/redoc`](http://127.0.0.1:8000/redoc)
- OpenAPI document: [`http://127.0.0.1:8000/openapi.json`](http://127.0.0.1:8000/openapi.json)

### 4. Start the frontend

From the repository root in another terminal:

```powershell
Set-Location frontend
npm ci
npm run dev
```

Open [`http://localhost:5173`](http://localhost:5173). Vite proxies `/api` to `http://localhost:8000` by default.

The **Complete example** and **Partial example** controls use bundled sample data, so the evidence UI can be explored even when the API or GitHub is unavailable.

## API examples

The examples below assume the API is running on `127.0.0.1:8000`.

### Scan a repository and list qualifying evidence

```powershell
$api = "http://127.0.0.1:8000/api/v1"

$scan = Invoke-RestMethod `
  -Method Post `
  -Uri "$api/scans" `
  -ContentType "application/json" `
  -Body (@{
    repository_url = "https://github.com/fastapi/fastapi"
  } | ConvertTo-Json)

do {
  Start-Sleep -Seconds 2
  $scan = Invoke-RestMethod "$api/scans/$($scan.id)"
  "$($scan.status): $($scan.phase)"
} while ($scan.status -in @("queued", "running"))

if ($scan.status -eq "failed") {
  throw "Scan failed: $($scan.error.code) - $($scan.error.message)"
}

$evidencePage = Invoke-RestMethod `
  "$api/scans/$($scan.id)/evidence?limit=100&confidence=high&claim_eligible=true"

$evidencePage.data |
  Select-Object canonical_skill_id, evidence_kind, path, start_line, end_line
```

`POST /scans` returns `202 Accepted` with `Location` and `Retry-After: 2` headers. Evidence supports:

- `limit` from 1 through 100;
- the opaque `cursor` returned by the previous page;
- `canonical_skill_id`;
- repeated `confidence=high&confidence=medium` values; and
- `claim_eligible=true|false`.

### Create a job comparison report

Run this after the scan example in the same PowerShell session; it reuses `$api` and the completed `$scan`. The parser's initial skill list is intentionally unconfirmed. Review it, then replace and confirm the list before creating a report:

```powershell
$jobText = @"
We require Python and FastAPI implementation experience.
Pytest experience is preferred for automated testing.
"@

$job = Invoke-RestMethod `
  -Method Post `
  -Uri "$api/job-descriptions" `
  -ContentType "application/json" `
  -Body (@{
    title = "Backend Engineer"
    company = "Example"
    text = $jobText
  } | ConvertTo-Json)

$confirmedJob = Invoke-RestMethod `
  -Method Patch `
  -Uri "$api/job-descriptions/$($job.id)/skills" `
  -ContentType "application/json" `
  -Body (@{
    expected_revision = $job.revision
    confirm = $true
    skills = @(
      @{
        canonical_skill_id = "python"
        requirement = "required"
        source_sentence = "We require Python and FastAPI implementation experience."
      },
      @{
        canonical_skill_id = "fastapi"
        requirement = "required"
        source_sentence = "We require Python and FastAPI implementation experience."
      },
      @{
        canonical_skill_id = "pytest"
        requirement = "preferred"
        source_sentence = "Pytest experience is preferred for automated testing."
      }
    )
  } | ConvertTo-Json -Depth 5)

$report = Invoke-RestMethod `
  -Method Post `
  -Uri "$api/reports" `
  -ContentType "application/json" `
  -Body (@{
    scan_id = $scan.id
    job_description_id = $confirmedJob.id
  } | ConvertTo-Json)

$report | Select-Object job_fit, portfolio_quality, skill_matches, generated_claims
```

The job description must contain 50 through 20,000 characters. `expected_revision` prevents one request from silently overwriting a newer correction.

## HTTP API

All application routes are versioned under `/api/v1`.

| Method | Route | Purpose |
| --- | --- | --- |
| `GET` | `/health/live` | Process liveness |
| `GET` | `/health/ready` | PostgreSQL readiness |
| `POST` | `/scans` | Create and schedule a public repository scan |
| `GET` | `/scans/{scan_id}` | Read status, phase, coverage, and safe errors |
| `GET` | `/scans/{scan_id}/evidence` | Page and filter completed evidence |
| `GET` | `/scans/{scan_id}/evidence/{evidence_id}` | Read one exact evidence item |
| `POST` | `/job-descriptions` | Parse and persist a job description |
| `GET` | `/job-descriptions/{id}` | Read parsed/corrected skills and revision |
| `PATCH` | `/job-descriptions/{id}/skills` | Atomically replace and confirm skills |
| `POST` | `/reports` | Create a synchronous deterministic report |
| `GET` | `/reports/{id}` | Read a stored report |

Experimental context-import routes are direct-loopback only and remain disabled until administrator-configured sources are enabled:

| Method | Route | Purpose |
| --- | --- | --- |
| `GET` | `/context-sources` | List approved sources |
| `GET` | `/context-sources/{source_id}/resources` | List bounded resources |
| `POST` | `/job-descriptions/import` | Import a job description from an approved resource |
| `POST` | `/resume-contexts/preview` | Create a no-store, short-lived resume preview |
| `POST` | `/resume-contexts/{preview_id}/snippets` | Persist selected resume line ranges |

Every response receives an `X-Request-ID`. Safe error bodies use:

```json
{
  "code": "VALIDATION_ERROR",
  "message": "The request contains invalid fields.",
  "request_id": "req_..."
}
```

## Configuration

| Variable | Default or purpose |
| --- | --- |
| `DATABASE_URL` | `postgresql+psycopg://skillproof:skillproof@localhost:5432/skillproof` |
| `TEST_DATABASE_URL` | Required for PostgreSQL integration tests, live acceptance, and E2E; database name must end in `_test` |
| `GITHUB_TOKEN` | Optional process environment variable for authenticated GitHub API reads; private repositories are still rejected |
| `MCP_CONTEXT_IMPORTS_ENABLED` | `false`; enables experimental local context imports |
| `MCP_CONTEXT_SOURCES_JSON` | `[]`; administrator-owned source commands, arguments, URI prefixes, and purposes |
| `SKILLPROOF_API_BASE_URL` | `http://127.0.0.1:8000/api/v1` for the MCP adapter; must be loopback |
| `VITE_API_BASE_URL` | `/api/v1` |
| `VITE_DEV_API_TARGET` | `http://localhost:8000` |
| `SKILLPROOF_POSTGRES_PORT` | Compose development host port, default `5432` |
| `SKILLPROOF_POSTGRES_TEST_PORT` | Compose test host port, default `5433` |

Backend settings are read from the process environment and the Git-ignored `backend/.env` file. Frontend settings can be copied from [`frontend/.env.example`](frontend/.env.example).

To use an optional GitHub token for the API process:

```powershell
$env:GITHUB_TOKEN = "<fine-grained-or-classic-token>"
Set-Location backend
.\.venv\Scripts\python.exe -m uvicorn app.main:app `
  --host 127.0.0.1 `
  --port 8000 `
  --loop app.core.event_loop:selector_event_loop
```

Do not commit tokens or reuse the low-value local PostgreSQL passwords outside local development.

## PostgreSQL and migrations

PostgreSQL is the system of record. The application does not call `create_all` and does not migrate during startup; Alembic is the only supported schema-change path.

The ordered migration history is:

1. `0001_evidence_ledger` — repositories, scans, file inventory, and evidence;
2. `0002_job_context_imports` — job descriptions, confirmed skills, context provenance, and resume snippets;
3. `0003_reports_and_claims` — reports, matches, scores, claims, and evidence links;
4. `0004_repo_identity` — stable GitHub identity reconciliation; and
5. `0005_context_privacy` — privacy-minimized resume import persistence.

Verify the current schema from `backend/`:

```powershell
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m alembic current
.\.venv\Scripts\python.exe -m alembic check
```

The expected head is `0005_context_privacy (head)`. See the [PostgreSQL implementation walkthrough](docs/guides/PostgreSQL%20Implementation%20Walkthrough.md) for native verification, integration databases, Compose, migration authoring, and guarded reset instructions.

## Codex MCP integration

SkillProof includes a stateless stdio adapter that lets local Codex use the same loopback HTTP API. It does not access PostgreSQL or the filesystem directly.

After the backend is installed and the API is running on loopback, generate the project-scoped configuration:

```powershell
powershell -ExecutionPolicy Bypass -File .\backend\scripts\setup_codex_mcp.ps1
```

The script refuses to overwrite an existing `.codex/config.toml`. Restart Codex after generating or changing the configuration.

The adapter publishes exactly five tools:

- `check_skillproof_health`
- `start_repository_scan`
- `get_scan_status`
- `list_scan_evidence`
- `get_evidence_item`

It also publishes the evidence contract, scan resources, and exact evidence resources under `skillproof://` URIs. Starting a scan is non-idempotent and is configured to require approval.

Run the protocol handshake from `backend/`:

```powershell
.\.venv\Scripts\python.exe -m pytest tests\integration\test_mcp_stdio.py -q
```

With the API running against an isolated `*_test` database, a complete live smoke is:

```powershell
.\.venv\Scripts\python.exe scripts\smoke_mcp.py https://github.com/fastapi/fastapi
```

The experimental context-import feature is a separate MCP role: SkillProof acts as a restricted client of administrator-approved local resource servers. It is not part of the five Codex-facing tools. See the [Codex MCP setup guide](docs/guides/Codex%20MCP%20Setup.md).

## Testing

The GitHub Actions workflow runs contract/golden checks, backend lint/types/tests, PostgreSQL integration tests, frontend quality gates, a Windows Playwright journey, and a Windows MCP stdio smoke.

### Contract and golden corpus

From the repository root:

```powershell
.\backend\.venv\Scripts\python.exe -B -m unittest discover `
  -s tests\contract `
  -p "test_*.py" `
  -v
```

### Backend quality gates

From `backend/`:

```powershell
.\.venv\Scripts\python.exe -m ruff check app tests
.\.venv\Scripts\python.exe -m mypy app
.\.venv\Scripts\python.exe -m pytest tests\unit tests\api
```

### PostgreSQL integration

From the repository root:

```powershell
$env:TEST_DATABASE_URL = `
  "postgresql+psycopg://skillproof_test:skillproof_test@localhost:5432/skillproof_test"

Set-Location backend
.\.venv\Scripts\python.exe -m pytest tests\integration -v
Remove-Item Env:TEST_DATABASE_URL
```

The integration fixture rejects the development database and SQLite. It requires a real PostgreSQL database whose name ends in `_test`.

### Frontend quality gates

From `frontend/`:

```powershell
npm run lint
npm run test
npm run build
```

Use `npm run test:watch` during development. The production bundle is written to `frontend/dist/`.

### Guarded browser E2E

The E2E backend serves the frozen `positive_fastapi` fixture through the production ingestion path and cannot make external GitHub requests.

First terminal, from the repository root:

```powershell
$env:SKILLPROOF_PLAYWRIGHT_E2E_TEST = "1"
$env:TEST_DATABASE_URL = `
  "postgresql+psycopg://skillproof_test:skillproof_test@localhost:5432/skillproof_test"

.\backend\.venv\Scripts\python.exe .\backend\scripts\run_playwright_e2e_test.py
```

Second terminal:

```powershell
Set-Location frontend
npx playwright install chromium
npm run test:e2e
```

## Project structure

```text
SkillProof/
├── backend/
│   ├── app/
│   │   ├── api/             # FastAPI routes, dependencies, and safe errors
│   │   ├── context/         # Restricted MCP resource clients
│   │   ├── core/            # Runtime settings and Windows event-loop factory
│   │   ├── db/              # SQLAlchemy models and persistence adapters
│   │   ├── detectors/       # Deterministic evidence rules
│   │   ├── domain/          # Policies, records, and service ports
│   │   ├── integrations/    # Strict GitHub REST gateway
│   │   ├── mcp/             # Codex-facing stdio adapter
│   │   ├── schemas/         # Pydantic request and response contracts
│   │   └── services/        # Scan, evidence, job, report, and context use cases
│   ├── migrations/          # Alembic history
│   ├── scripts/             # Setup, acceptance, and smoke helpers
│   └── tests/               # Unit, API, integration, fixtures, and snapshots
├── frontend/
│   ├── src/                 # Vue components, composable, API client, and styles
│   ├── tests/               # Vitest and Vue Test Utils
│   └── e2e/                 # Playwright repository journey
├── docs/                    # Obsidian-compatible product and engineering vault
├── schemas/                 # Published evidence JSON Schema
├── tests/
│   ├── contract/            # Dependency-free repository/document contracts
│   └── fixtures/golden/     # Positive, negative, partial, and redaction corpora
├── compose.yaml             # Optional PostgreSQL services
└── .github/workflows/ci.yml # Linux and Windows quality gates
```

## Security and privacy

- Only HTTPS public `github.com` repositories are accepted. Credentials, custom ports, queries, fragments, other hosts, private repositories, and redirects are rejected.
- GitHub access uses allowlisted REST endpoints. The original repository identity is checked again before evidence is committed.
- Repository content is untrusted data. It is never executed or rendered as HTML.
- Full repository files are not stored. PostgreSQL keeps inventory metadata, hashes, bounded redacted excerpts, and provenance.
- Secret-like private keys, tokens, JWTs, bearer credentials, database passwords, and sensitive assignments are redacted before excerpts are persisted.
- Full job description text is stored because it is required for correction and reporting.
- Experimental resume previews live only in a bounded in-process cache for up to 15 minutes. Only explicitly selected line ranges and their provenance are persisted; a whole resume cannot be selected.
- The general API currently has no user authentication. Bind it to `127.0.0.1` for this release and do not expose it directly to an untrusted network.
- Experimental context-import routes additionally require the direct ASGI peer to be IPv4 or IPv6 loopback and ignore forwarded-address claims.

## Known limitations

- The current detector verifies Python, FastAPI, and Pytest only. TypeScript, React, Vite, and Vitest job requirements always remain `unverified` under detector `0.1.0`.
- The Vue application exposes only scanning and evidence review. Job correction, reports, scores, and generated claims are API-only.
- Scan jobs run inside the API process and are not durable. On restart, queued or running scans are marked `SCAN_INTERRUPTED`; retrying creates a new scan.
- The API has no accounts, sessions, OAuth, private-repository access, or authorization model.
- There is no AI/LLM generation, embedding store, RAG pipeline, multi-repository portfolio, or document export.
- PostgreSQL is required; SQLite is not supported.
- The API has no CORS middleware. Use Vite's proxy in development and a same-origin reverse proxy for any future deployment.
- `compose.yaml` packages PostgreSQL only. The repository currently has no application Dockerfile, hosting manifest, or production deployment automation.
- A partial scan cannot prove that a skill is absent.

## Documentation

The project documentation is an Obsidian-compatible vault rooted at [`docs/`](docs/README.md). Open that directory as a vault or read it as ordinary UTF-8 Markdown.

Start with:

- [Documentation home](docs/Home.md)
- [Architecture](docs/inception/ARCHITECTURE.md)
- [API contract](docs/inception/API_CONTRACT.md)
- [Evidence contract](docs/inception/EVIDENCE_CONTRACT.md)
- [Data model](docs/inception/DATA_MODEL.md)
- [PostgreSQL implementation walkthrough](docs/guides/PostgreSQL%20Implementation%20Walkthrough.md)
- [Vue frontend walkthrough](docs/guides/Vue%20Frontend%20Walkthrough.md)
- [Codex MCP setup](docs/guides/Codex%20MCP%20Setup.md)
- [Architecture decision records](docs/adr/README.md)

## License

SkillProof is available under the [MIT License](LICENSE).
