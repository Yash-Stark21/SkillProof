---
title: "SkillProof MVP Requirements"
aliases:
  - "MVP Requirements"
  - "Phase 1 Requirements"
type: requirements
status: approved
phase: inception
owner: solo-developer
created: 2026-07-15
updated: 2026-07-26
tags:
  - skillproof
  - inception
  - requirements
  - product
---

# SkillProof MVP Requirements

| Field | Value |
| --- | --- |
| Status | Approved Phase 1 baseline |
| Requirement set | `1.2` |
| Evidence contract | `0.1` |
| Product model | Greenfield, single-user public-repository MVP |

## Requirement conventions

- **Must** statements are release-blocking unless explicitly deferred through the decision process.
- Acceptance criteria use stable IDs so backlog stories and tests can reference them directly.
- A **supported skill** is one backed by at least one valid high- or medium-confidence evidence item. README-only evidence is low confidence and never qualifies.
- A deterministic comparison excludes database IDs and timestamps but includes canonical skills, paths, line ranges, hashes, rule IDs, confidence, coverage, matches, score components, and claim-to-evidence links.

## Business requirements

### `BR-01` — Evidence for every supported skill

Every supported skill must expose repository evidence.

- `BR-01-AC1`: For every supported skill returned by a scan or report, at least one qualifying evidence item exposes the pinned commit SHA, file path, start and end lines, detector rule ID/version, content hash, evidence kind, confidence, and redacted excerpt.
- `BR-01-AC2`: A README-only mention may be displayed as low-confidence context but must not set the skill state to supported or contribute score.
- `BR-01-AC3`: Golden-fixture tests fail if expected evidence is absent or forbidden evidence is produced.

### `BR-02` — Evidence for every generated claim

Every generated claim must reference qualifying evidence.

- `BR-02-AC1`: Creating a claim with zero evidence links, only low-confidence links, invalid evidence, or evidence from another scan is rejected.
- `BR-02-AC2`: Every returned valid claim includes at least one link to a high- or medium-confidence evidence item.
- `BR-02-AC3`: Invalidating the final qualifying evidence link makes the claim invalid and prevents it from appearing as a usable output.

### `BR-03` — Reproducible repository analysis

Repository analysis must be reproducible at an immutable commit.

- `BR-03-AC1`: Before file discovery, a scan stores the resolved 40-character hexadecimal commit SHA for the repository's default branch.
- `BR-03-AC2`: Every file and evidence item in the scan references content retrieved at that stored commit, never a mutable branch name.
- `BR-03-AC3`: Repeating the same repository, commit, detector version, and scan configuration produces an identical deterministic result.

### `BR-04` — Honest incomplete coverage

Incomplete analysis must be reported as partial.

- `BR-04-AC1`: A scan affected by truncation, a configured limit, an eligible-file fetch failure, or rate limiting has `partial` coverage and at least one machine-readable reason.
- `BR-04-AC2`: A partial scan never turns an uninspected location into proof that a skill is missing; the affected result is reported as unverified.
- `BR-04-AC3`: The API and UI expose coverage and its reasons wherever scan findings or report results are shown.

### `BR-05` — Independent product scores

Job Fit and Portfolio Quality must remain separate.

- `BR-05-AC1`: Every report returns separately labeled Job Fit and Portfolio Quality values and component explanations.
- `BR-05-AC2`: Changing only job requirements can change Job Fit but cannot change Portfolio Quality.
- `BR-05-AC3`: Changing only repository-quality inputs can change Portfolio Quality but cannot change Job Fit for the same evidence-backed job-skill matches.

## Functional requirements

### `FR-01` — Submit a public GitHub repository

**Traces to:** `BR-03`, `BR-04`

The user must be able to start a scan by submitting one public GitHub repository URL.

- `FR-01-AC1`: `https://github.com/{owner}/{repository}`, with an optional trailing slash or `.git` suffix, is normalized to owner and repository when both path segments are present.
- `FR-01-AC2`: A non-HTTPS URL, a host other than `github.com`, credentials, query parameters, fragments, or a path other than exactly owner/repository is rejected before an outbound request.
- `FR-01-AC3`: An accepted submission returns `202 Accepted` with a scan ID, normalized repository identity, and initial status of `queued`.
- `FR-01-AC4`: A nonexistent, inaccessible, or not-explicitly-public repository returns a safe stable error and creates no completed scan or evidence; missing/malformed visibility metadata fails closed.

### `FR-02` — Run a commit-pinned repository scan

**Traces to:** `BR-03`, `BR-04`

The system must inspect repository content at one immutable commit through approved GitHub API endpoints.

- `FR-02-AC1`: The scan resolves the default branch head once, validates full commit and tree SHAs, stores the commit SHA, requests the tree by the resolved tree SHA, rejects a mismatched returned tree identity, validates every Git object type/mode pair, and retrieves only regular-file blobs in modes `100644` or `100755`.
- `FR-02-AC2`: The scan status follows `queued` → `running` → `completed` or `failed`; a completed scan additionally exposes `complete` or `partial` coverage.
- `FR-02-AC3`: Repository source is neither cloned nor executed. Symlink blobs (`120000`) are inventoried as `symlink_file` and never fetched; binary, dependency, generated, minified, and parser-unsupported manifest files are also skipped according to the versioned scan policy. Missing/unknown modes fail the scan closed. Detector `0.1.0` recognizes only `pyproject.toml` and `requirements*.txt` as eligible manifests.
- `FR-02-AC4`: The scan records detector version, scan-policy version, start/end timestamps, and every coverage reason needed to reproduce or explain the result.

### `FR-03` — Extract and inspect skill evidence

**Traces to:** `BR-01`, `BR-03`

The accepted job taxonomy contains Python, FastAPI, Pytest, TypeScript, React, Vite, and Vitest. Live detector `0.1.0` must produce inspectable evidence only for its declared Python, FastAPI, and Pytest capability; the remaining taxonomy entries stay valid job inputs but are not detectable in this release.

- `FR-03-AC1`: Each evidence item conforms to evidence contract `0.1`: canonical skill ID, rule ID/version, repository identity, commit SHA, path, content hash, one-based inclusive start/end lines, redacted excerpt, evidence kind, confidence, coverage, and creation timestamp.
- `FR-03-AC2`: `start_line` is at least 1, `end_line` is not less than `start_line`, and both identify the excerpt's source lines in the hashed file content.
- `FR-03-AC3`: Detector `0.1.0` parses PEP 621 `pyproject.toml` and `requirements*.txt` entries with a declared PEP 508 parser and binds provenance to the exact parsed dependency string line. Invalid dependency strings or an unsupported dependency table inside an eligible `pyproject.toml` produce `eligible_manifest_parse_failed` and no high evidence; manifest file formats without an active parser are classified as policy-unsupported rather than silently treated as inspected. Python imports, FastAPI routes, and Pytest tests may produce high/medium evidence, while documentation-only mentions produce at most low confidence.
- `FR-03-AC4`: Evidence can be retrieved for a scan and filtered by canonical skill and confidence without changing its stored provenance.
- `FR-03-AC5`: Detector capability is versioned independently from the accepted taxonomy. Detector `0.1.0` declares exactly `python`, `fastapi`, and `pytest`; an unknown detector version fails closed to no declared skills.
- `FR-03-AC6`: TypeScript, React, Vite, and Vitest remain accepted taxonomy values but receive `unverified`, never `missing`, when no qualifying evidence exists under detector `0.1.0`, even if scan coverage is complete.

### `FR-04` — Report complete or partial coverage

**Traces to:** `BR-04`

The system must distinguish a complete scan from one that could not inspect all eligible content.

- `FR-04-AC1`: Coverage has exactly two values: `complete` and `partial`.
- `FR-04-AC2`: Hitting a request, tree-entry, file, file-size, aggregate-byte, evidence-item, or timeout limit; receiving a truncated tree; an eligible-file fetch failure; eligible downloaded content that is not deterministic text; a structured-manifest or Python AST parse failure; or GitHub rate limiting sets coverage to `partial`.
- `FR-04-AC3`: Every partial scan includes one or more stable reason codes and the observed limit, parse failure, or external condition; no partial scan has an empty reason list.
- `FR-04-AC4`: Matching uses `unverified` rather than `missing` when incomplete coverage could contain evidence for the job skill or when the exact detector version does not declare that skill.

### `FR-05` — Parse and correct a job description

**Traces to:** `BR-05`

The user must be able to submit a job description, review extracted skills, and confirm a corrected set before reporting.

- `FR-05-AC1`: A job description between 50 and 20,000 Unicode characters is accepted; blank, shorter, or longer input is rejected with a field error.
- `FR-05-AC2`: Every extracted item contains a canonical skill ID, `required` or `preferred` classification, source sentence, and parser version.
- `FR-05-AC3`: Before report creation, the user can add a canonical skill, remove an extracted skill, and change its required/preferred classification.
- `FR-05-AC4`: Corrections create a confirmed revision; report generation uses exactly that immutable revision and does not silently rerun or override it.
- `FR-05-AC5`: A report request with no confirmed job skills is rejected.

### `FR-06` — Produce explainable skill matches

**Traces to:** `BR-01`, `BR-04`, `BR-05`

The system must explain the relationship between every confirmed job skill and repository evidence.

- `FR-06-AC1`: Each confirmed job skill receives exactly one result: `exact`, `equivalent`, `related`, `missing`, or `unverified`.
- `FR-06-AC2`: `exact` and approved `equivalent` results require linked qualifying evidence; `related` is explanatory only and contributes no Job Fit points.
- `FR-06-AC3`: Each result exposes its normalized terms, taxonomy/matcher version, reason, score contribution, and evidence links when evidence is required.
- `FR-06-AC4`: `missing` is permitted only when coverage is complete and the exact detector version declares the skill; partial coverage, an unsupported skill, or an unknown detector version produces `unverified`.

### `FR-07` — Calculate separate, versioned scores

**Traces to:** `BR-05`

The system must calculate Job Fit and Portfolio Quality independently and explain every awarded point.

- `FR-07-AC1`: When required and preferred skills both exist, Job Fit is `80% × required coverage + 20% × preferred coverage`; when only one class exists, that class supplies 100% of Job Fit.
- `FR-07-AC2`: Coverage counts only exact or approved-equivalent matches backed by qualifying evidence. Related, missing, unverified, and low-confidence results contribute zero.
- `FR-07-AC3`: Both scores are in the inclusive range `0.0`–`100.0`, use a recorded scoring version, and expose their component inputs and weights.
- `FR-07-AC4`: Job Fit reads only the confirmed job-skill revision and evidence-backed match results. Portfolio Quality reads only repository-quality signals and never reads job-description content or classifications.
- `FR-07-AC5`: Recalculation with identical inputs and scoring version produces identical score values and component explanations.

### `FR-08` — Enforce evidence-backed career claims

**Traces to:** `BR-02`, `BR-03`

The system must permit resume and interview claims only when qualifying scan evidence supports them.

- `FR-08-AC1`: A claim records its type, text, scan, generation-rule version, validity state, and one or more evidence links.
- `FR-08-AC2`: The service rejects creation when the evidence list is empty, evidence is low confidence, evidence belongs to another scan, or evidence has been invalidated.
- `FR-08-AC3`: Every claim returned as valid exposes the supporting evidence so a user can navigate to commit, path, lines, and excerpt.
- `FR-08-AC4`: Removing or invalidating the final qualifying evidence link invalidates the claim before the next read or export; an invalid claim is never presented as usable.

### `FR-09` — Expose governed scan and evidence operations through MCP

**Traces to:** `BR-01`, `BR-03`, `BR-04`

Codex must be able to use the repository-to-evidence workflow without bypassing the authoritative API or deterministic evidence rules.

- `FR-09-AC1`: The local stdio server exposes exactly `check_skillproof_health`, `start_repository_scan`, `get_scan_status`, `list_scan_evidence`, and `get_evidence_item`; no database, filesystem, arbitrary HTTP, prompt, sampling, elicitation, or MCP Task capability is published.
- `FR-09-AC2`: Tool results contain schema-validated structured content plus a compact text fallback and preserve opaque cursors, safe request IDs, coverage, and `Retry-After` polling guidance.
- `FR-09-AC3`: `start_repository_scan` is side-effecting, non-idempotent, open-world, and requires explicit host approval. The other four tools are read-only.
- `FR-09-AC4`: The adapter exposes `skillproof://contracts/evidence/0.1`, `skillproof://scans/{scan_id}`, and `skillproof://scans/{scan_id}/evidence/{evidence_id}` resources backed by the same API representations.
- `FR-09-AC5`: MCP cannot create evidence, change confidence, validate a claim, or reinterpret absence under partial coverage as missing.

### `FR-10` — Import approved job and resume context through restricted sources

**Traces to:** `BR-04`, `BR-05`

The user must be able to import bounded text from administrator-configured local MCP resources while retaining explicit confirmation and privacy controls.

- `FR-10-AC1`: When the experimental feature is enabled, only a direct IPv4/IPv6 loopback peer can list configured sources and their allowlisted resources; forwarded client headers/trusted proxies are not supported. When disabled, the API returns `FEATURE_DISABLED` without launching a source process.
- `FR-10-AC2`: Requests provide only a configured source ID, resource URI, and endpoint-specific fields. They cannot provide a command, arguments, server URL, credentials, environment, allowed URI prefixes, or import purpose. Every administrator-configured prefix explicitly allows `job`, `resume`, or both; endpoint use outside that policy is rejected before a source read.
- `FR-10-AC3`: A job import accepts only redacted text between 50 and 20,000 Unicode characters, persists source ID, resource URI, retrieval time, character count, and SHA-256, and returns an unconfirmed parsed revision.
- `FR-10-AC4`: A resume preview contains at most 50,000 redacted Unicode characters, is returned with `Cache-Control: no-store`, remains only in a cache capped at 32 entries/500,000 aggregate characters, expires after 15 monotonic minutes, and is never persisted in full.
- `FR-10-AC5`: The user may persist at most 20 explicitly selected one-based inclusive line ranges totaling at most 2,000 characters, but their union must not cover every nonblank normalized resume line. Only redacted snippets, snippet hashes, source ID, resource URI, and the preview's original retrieval time are stored. The full-preview hash/count are not persisted, and the preview is consumed before the one-shot save attempt.
- `FR-10-AC6`: Imported content cannot affect a report until the user explicitly confirms the corrected job-skill revision. General activation remains blocked until job correction, matching/report dependencies, and adversarial tests pass.

## Non-functional requirements

### `NFR-01` — Treat repository code as untrusted data

- `NFR-01-AC1`: Scan code contains no repository clone, checkout, build, import, evaluation, shell, or subprocess execution path.
- `NFR-01-AC2`: Repository retrieval permits HTTPS requests only to approved GitHub API/content hosts and does not follow redirects to an unapproved host.
- `NFR-01-AC3`: Automated boundary tests prove that submitted repository content is read as bytes/text only and cannot invoke local processes.
- `NFR-01-AC4`: Tree-mode tests prove that only regular modes `100644`/`100755` reach blob retrieval, symlink mode `120000` cannot forge evidence, and missing or unknown modes fail closed.

### `NFR-02` — Enforce bounded scanning

Default per-scan limits are 50 GitHub requests, 10,000 tree entries evaluated, 40 file blobs fetched, 256 KiB per file, 5 MiB aggregate downloaded file content, 1,000 retained evidence items, concurrency 5, and a 10-second timeout per outbound request.

- `NFR-02-AC1`: Reaching any limit stops further work governed by that limit and records partial coverage with the corresponding reason code.
- `NFR-02-AC2`: A file larger than 256 KiB is not downloaded or persisted as evidence content.
- `NFR-02-AC3`: At no point are more than five GitHub requests in flight for one scan.
- `NFR-02-AC4`: Limits are configuration values recorded with the scan-policy version; changing a default requires a version change and regression tests.
- `NFR-02-AC5`: Observations include request/tree/blob/byte/concurrency counts plus `manifest_parse_failures`, `python_ast_parse_failures`, and retained `evidence_items`; non-text, parse-failure, and evidence-cap partial reasons are never inferred solely from a missing result.

### `NFR-03` — Redact secret-like values

- `NFR-03-AC1`: Redaction runs before excerpts or external response bodies reach persistence, structured logs, API responses, or UI state.
- `NFR-03-AC2`: The redaction suite covers private-key blocks, GitHub tokens, AWS access-key patterns, and values assigned to names containing `password`, `passwd`, `token`, `api_key`, or `client_secret`.
- `NFR-03-AC3`: A detected value is replaced with the deterministic typed placeholder `[REDACTED:<TYPE>]` defined by evidence contract `0.1` (for example, `[REDACTED:GITHUB_TOKEN]` or `[REDACTED:PASSWORD]`) while path and line provenance remain available.
- `NFR-03-AC4`: The secret-redaction golden fixture produces no original secret value in database, log-capture, or API assertions.

### `NFR-04` — Keep detection and scoring deterministic and versioned

- `NFR-04-AC1`: Every scan records detector, taxonomy, scan-policy, and redaction-rule versions; every report records matcher and scoring versions.
- `NFR-04-AC2`: Two executions with identical pinned content, configuration, and versions produce byte-equivalent canonical result documents after IDs and timestamps are removed.
- `NFR-04-AC3`: A behavior-changing detector, matcher, redaction, or scoring rule change requires a version change and updated golden expectations.

### `NFR-05` — Return a consistent safe API error contract

- `NFR-05-AC1`: Every non-2xx API response uses `{ "code": string, "message": string, "details"?: object, "request_id": string }`.
- `NFR-05-AC2`: Validation details identify fields without echoing secret-like input; unexpected errors return a safe generic message and never a stack trace.
- `NFR-05-AC3`: Stable error codes, rather than message text, distinguish invalid input, inaccessible repository, rate limit, external timeout, invariant violation, not found, and internal failure.
- `NFR-05-AC4`: The same request ID is present in the response and corresponding sanitized structured log.

### `NFR-06` — Manage schema through versioned migrations

- `NFR-06-AC1`: Every persistent schema change is represented by an ordered Alembic migration committed with the consuming change; application startup performs no ad hoc schema creation in production.
- `NFR-06-AC2`: CI creates an empty PostgreSQL database and applies all migrations through `head` successfully.
- `NFR-06-AC3`: CI fails when model metadata introduces an unrepresented schema difference.

### `NFR-07` — Automate critical domain verification

- `NFR-07-AC1`: CI runs unit tests for detector rules, scoring, coverage, redaction, and claim validation; integration tests for GitHub failure handling and PostgreSQL invariants; API contract tests; frontend component tests; and one repository-to-evidence end-to-end flow.
- `NFR-07-AC2`: The release pipeline fails on any expected-evidence, forbidden-evidence, unsupported-claim, deterministic-repeat, score-independence, partial-coverage, or secret-redaction test failure.
- `NFR-07-AC3`: New detector behavior is not accepted without a positive fixture, a confusable negative fixture, exact expected paths/lines, and forbidden-evidence assertions.

### `NFR-08` — Constrain the local MCP protocol boundary

- `NFR-08-AC1`: The stdio adapter is stateless and database-free, accepts only a loopback HTTP API base URL, writes protocol frames only to stdout, and writes diagnostics only to stderr.
- `NFR-08-AC2`: REST failures become safe MCP execution errors without upstream bodies, stack traces, source text, or secrets; safe API request IDs are retained when present.
- `NFR-08-AC3`: CI verifies tool/resource schema snapshots, annotations, pagination, polling, timeouts, backend unavailability, error mapping, secret non-disclosure, and a real Windows stdio subprocess handshake.
- `NFR-08-AC4`: Streamable HTTP or public MCP deployment is rejected until authentication, authorization, rate limiting, Origin validation, and OAuth protected-resource metadata are implemented and reviewed.

### `NFR-09` — Treat imported context as untrusted, privacy-sensitive data

- `NFR-09-AC1`: The restricted client invokes only MCP `resources/list` and `resources/read` against immutable administrator configuration; imported text is never executed or treated as an instruction.
- `NFR-09-AC2`: Resource reads enforce canonical scheme-aware URI prefixes; reject prefix confusion, dot/backslash traversal, and encoded traversal; require the exact requested URI to be advertised within 20 bounded pages and repeated by every returned content part; accept only text/plain/text/markdown/application/json MIME types; and enforce bounded pages, metadata, cursors, parts, four subprocesses, 4,194,304-byte stdio frames, a 200,000-byte content limit, and a positive timeout no greater than 60 seconds.
- `NFR-09-AC3`: Source/resource display metadata and imported text are bounded and redacted before display, hashing, persistence, or logging. Tests prove complete resume text and its full-preview hash/count never enter PostgreSQL or logs.
- `NFR-09-AC4`: Adversarial tests cover prompt injection, URI-prefix escape, unadvertised/mismatched URIs, oversized metadata/content, repeated cursors, excessive pages/parts, unsupported/blank content, subprocess saturation, source timeout/crash, monotonic preview expiry/capacity/restart, one-shot consumption, direct-loopback enforcement, `no-store`, and feature-disabled behavior.

## Traceability summary

| Business requirement | Functional requirements | Primary quality controls |
| --- | --- | --- |
| `BR-01` | `FR-03`, `FR-06`, `FR-09` | `NFR-03`, `NFR-04`, `NFR-07`, `NFR-08` |
| `BR-02` | `FR-08` | `NFR-04`, `NFR-06`, `NFR-07` |
| `BR-03` | `FR-01`, `FR-02`, `FR-03`, `FR-09` | `NFR-01`, `NFR-02`, `NFR-04`, `NFR-08` |
| `BR-04` | `FR-02`, `FR-04`, `FR-06`, `FR-09`, `FR-10` | `NFR-02`, `NFR-05`, `NFR-07`, `NFR-09` |
| `BR-05` | `FR-05`, `FR-06`, `FR-07`, `FR-10` | `NFR-04`, `NFR-07`, `NFR-09` |

## Related notes

- [[Home]]
- [[MOCs/Product MOC]]
- [[inception/PRODUCT_CHARTER]]
- [[inception/TRACEABILITY_MATRIX]]
