---
title: "SkillProof Phase 1 Traceability Matrix"
aliases:
  - "Traceability Matrix"
  - "Phase 1 Traceability"
type: traceability-matrix
status: approved
phase: inception
owner: solo-developer
created: 2026-07-15
updated: 2026-07-26
tags:
  - skillproof
  - inception
  - traceability
  - quality
---

# SkillProof Phase 1 Traceability Matrix

**Baseline:** Requirements `1.2`, evidence contract `0.1`, detector `0.1.0`, matcher `0.1.1`<br>
**Purpose:** Prove that each business requirement reaches an acceptance scenario, implementation story, fixture, and automated verification.

## 1. Traceability rule

Every release-blocking change must preserve this chain:

```text
business requirement
→ functional/non-functional requirement
→ backlog story
→ acceptance criteria
→ fixture or controlled test input
→ automated test
→ release evidence
```

A requirement is not covered merely because a document mentions it. Coverage requires an identified test input and an observable expected outcome. Phase 1 contract tests validate the frozen inputs; Sprint tests will validate production behavior against those inputs.

## 2. Business requirement chains

| Business requirement and acceptance | Detailed requirements | Delivery stories | Frozen input | Verification |
| --- | --- | --- | --- | --- |
| `BR-01-AC1` qualifying provenance; `BR-01-AC2` README never supports; `BR-01-AC3` expected/forbidden gate | `FR-03`, `FR-06`, `FR-09`; `NFR-03`, `NFR-04`, `NFR-07`, `NFR-08` | `US-03`, `US-04`, `US-08`, `US-09`, `US-11`, `US-18` | Golden fixtures plus MCP structured evidence payloads | `TC-GC-03` hashes, `TC-GC-04` ranges, `TC-GC-05` eligibility, `TC-GC-06` forbidden output; detector/API/MCP schema suites |
| `BR-02-AC1` reject unsupported claim; `BR-02-AC2` return evidence link; `BR-02-AC3` final-link invalidation | `FR-08`; `NFR-04`, `NFR-06`, `NFR-07` | `US-13` | `domain_scenarios.json`: unsupported claim and final qualifying evidence removal | `TC-DC-01`, `TC-DC-02`; Sprint service transaction and PostgreSQL invariant tests |
| `BR-03-AC1` pin commit; `BR-03-AC2` retrieve same snapshot; `BR-03-AC3` deterministic repeat | `FR-01`, `FR-02`, `FR-03`, `FR-09`; `NFR-01`, `NFR-02`, `NFR-04`, `NFR-08` | `US-01`, `US-02`, `US-03`, `US-04`, `US-17`, `US-18` | Repository metadata in all seven manifests; deterministic rerun domain scenario | `TC-GC-02`, `TC-GC-03`, `TC-GC-09`; public/private metadata, commit/tree identity, repository-alias reconciliation, GitHub gateway, and MCP exact-resource tests |
| `BR-04-AC1` partial with reason; `BR-04-AC2` no false absence; `BR-04-AC3` API/UI visibility | `FR-02`, `FR-04`, `FR-06`, `FR-09`, `FR-10`; `NFR-02`, `NFR-04`, `NFR-05`, `NFR-07`, `NFR-09` | `US-02`, `US-05`, `US-06`, `US-11`, `US-17`..`US-19` | `partial_scan`; eligible non-text, malformed manifest/Python, evidence-cap, detector-unsupported skill, and unknown detector-version cases; partial MCP payload; adversarial imported text | `TC-GC-07`, `TC-DC-04`; request/tree/file/byte/evidence/decode/parse/API/UI/MCP coverage tests; context source and prompt-injection tests |
| `BR-05-AC1` two scores; `BR-05-AC2` job-only change isolation; `BR-05-AC3` quality-only change isolation | `FR-05`, `FR-06`, `FR-07`, `FR-10`; `NFR-04`, `NFR-07`, `NFR-09` | `US-10`, `US-11`, `US-12`, `US-19` | `domain_scenarios.json`: independent product scores; confirmed imported job revision | `TC-DC-03`; scoring/report tests plus import-confirmation tests |

## 3. Functional delivery coverage

| Requirement | Primary story | Acceptance test family | Planned observable result |
| --- | --- | --- | --- |
| `FR-01` public GitHub submission | `US-01` | API validation/contract | Accepted URL returns `202` and queued scan; unsafe/malformed URLs make no outbound call. |
| `FR-02` commit-pinned scan | `US-02` | GitHub gateway integration | Tree/blob reads use one stored commit; only regular Git modes are fetched, symlinks are policy-skipped, and missing/unknown modes fail closed. |
| `FR-03` evidence extraction | `US-03`, `US-04`; `US-08`, `US-09` deferred detector targets | Golden detector and capability regression | Live detector `0.1.0` emits exact expected Python/FastAPI/Pytest evidence; PEP 508 confusables cannot become proof and provenance uses the parsed dependency line; frontend taxonomy skills remain unverified until their pack is implemented; unsupported manifest formats are policy-skipped. |
| `FR-04` honest coverage | `US-06`, `US-11` | Limit/failure and capability matrix | Every incomplete path is partial with a stable reason; complete coverage still cannot create a missing conclusion outside the recorded detector's capability. |
| `FR-05` job parsing/correction | `US-10` | Parser/API revision tests | Report input equals the explicitly confirmed immutable revision. |
| `FR-06` explainable matching | `US-11` | Matcher table tests | Each confirmed skill has one versioned result and reasoning; awarded results have evidence; unsupported and unknown-version skills are unverified under complete or partial coverage. |
| `FR-07` independent scores | `US-12` | Scoring examples/property tests | Only qualifying exact/equivalent matches score; changing one score's inputs cannot alter the other. |
| `FR-08` supported claims | `US-13` | Domain service/database tests | Unsupported creation rolls back; valid output exposes evidence; final-link invalidation removes usable status. |
| `FR-09` governed MCP scan/evidence access | `US-18` | Schema, adapter, subprocess, and Codex smoke tests | Exactly five annotated tools and approved resources proxy the loopback API without changing evidence authority. |
| `FR-10` restricted context import | `US-19` | Context-source purpose-policy, API, persistence, expiry, and adversarial tests | Only resources with an administrator-declared endpoint purpose import; jobs remain unconfirmed; full-cover resume selections are rejected and selected snippets retain original retrieval provenance. |

## 4. Non-functional control coverage

| Requirement | Design control | Story/test gate |
| --- | --- | --- |
| `NFR-01` untrusted code | Approved-host GitHub gateway; no clone/build/import/shell path; type/mode validation with symlinks never fetched | `US-02`; outbound-host, regular/symlink/unknown-mode, and subprocess-boundary tests; `SPK-01` |
| `NFR-02` bounded scanning | Versioned request/tree/blob/byte/evidence/concurrency/timeout policy with observed manifest/Python/evidence counters | `US-02`, `US-03`, `US-06`; one test per limit, non-text/parse failure, and `partial_scan` |
| `NFR-03` redaction | Redact before persistence/log/API; preserve provenance | `US-06`; `secret_redaction`, `TC-GC-08`, sanitized-log/API tests |
| `NFR-04` determinism/versioning | Record detector, policy, taxonomy, matcher, redaction, and scoring versions; map matcher capability from the recorded detector version | All domain stories; `TC-GC-09`, `TC-DC-04`, deterministic scan/report tests |
| `NFR-05` safe API errors | One error envelope and stable codes with sanitized request ID correlation | `US-01`, `US-04`, `US-06`; endpoint error matrix |
| `NFR-06` migrations | Alembic-only production schema change; empty-database upgrade in CI | `US-01`, `US-04`, `US-07`; model/migration drift tests |
| `NFR-07` automated controls | Blocking golden, unit, integration, contract, frontend, and E2E suites | `US-07`; CI pipeline and Sprint/release evidence |
| `NFR-08` constrained MCP protocol | Stateless loopback API adapter, strict surface, safe errors, stderr-only diagnostics | `US-18`, `US-20`; schema/annotation/error tests and real Windows stdio handshake |
| `NFR-09` context trust and privacy | Direct-loopback/no-proxy API, admin source/URI allowlists, exact advertised reads, bounded/redacted metadata/wire, monotonic capacity-bounded no-store preview | `US-19`; injection, URI/content-identity, process/page/part/size, crash, expiry/capacity, cache-header, and database/log non-persistence gates |

## 5. Phase 1 test catalog

The dependency-free contract suite under `tests/contract` owns these Phase 1 checks:

| Test ID | Input | Assertion |
| --- | --- | --- |
| `TC-GC-01` | Golden-corpus root | Exactly the seven frozen fixture IDs are present and each has one manifest. |
| `TC-GC-02` | Every manifest | Contract version, live/future detector status and matching version (`0.1.0`/`0.2.0-dev`), repository identity, commit SHA, coverage, required fields, enums, and path safety are valid. |
| `TC-GC-03` | Manifest file inventory | Every listed file exists and its SHA-256 equals the frozen value; no unlisted source file exists. |
| `TC-GC-04` | Expected and forbidden ranges | Inclusive one-based ranges exist and reproduce the declared excerpt. |
| `TC-GC-05` | Expected evidence | High/medium is claim-eligible; low/documentation-only evidence is not. |
| `TC-GC-06` | Forbidden evidence | Every forbidden assertion has an exact source location and is absent from expected evidence. |
| `TC-GC-07` | Coverage metadata | Complete coverage has no reason; partial coverage has a non-empty reason and propagates to every evidence item. |
| `TC-GC-08` | Secret fixture | Persistable redacted excerpts contain typed placeholders and no raw synthetic secret. |
| `TC-GC-09` | Deterministic rerun scenario | Removing runtime IDs/timestamps produces identical canonical semantic output. |
| `TC-DC-01` | Unsupported-claim scenario | No claim with zero or non-qualifying evidence is accepted. |
| `TC-DC-02` | Evidence-removal scenario | Removing the final qualifying evidence invalidates the dependent claim. |
| `TC-DC-03` | Independent-score scenarios | Changing only job inputs changes only Job Fit; changing only quality inputs changes only Portfolio Quality. |
| `TC-DC-04` | Detector-capability matcher matrix | Under detector `0.1.0`, absent TypeScript/React/Vite/Vitest are `unverified` even for complete coverage, supported absent skills may be `missing`, and an unknown detector version fails closed. |
| `TC-MCP-01` | MCP schema snapshot | Exactly five tools and the approved contract/scan/evidence resources are published with expected annotations and schemas. |
| `TC-MCP-02` | HTTP adapter matrix | Pagination, polling delay, request ID, timeouts, backend unavailability, and safe REST-to-MCP errors retain no upstream body or secret. |
| `TC-MCP-03` | Real Windows stdio subprocess | SDK initialization and listing succeed and stdout remains protocol-only. |
| `TC-CTX-01` | Administrator source and adversarial resource matrix | Non-loopback/proxy peers and request-controlled connection fields are rejected; only exact advertised canonical URIs are read; metadata, subprocesses, pages/cursors/parts/bytes, MIME/timeouts/crashes are bounded and safe; prompt text remains inert. |
| `TC-CTX-02` | Resume preview and PostgreSQL assertions | Preview is no-store, capacity-bounded, expires monotonically, and is consumed/lost on restart; selections cannot cover every nonblank line; only selected redacted snippets, snippet hashes, source URI/ID, and original preview retrieval time persist; complete resume text/hash/count are absent. |

## 6. Release evidence

Sprint 1 must attach test output for `US-01` through `US-07`, the migration check, and the repository-to-evidence demonstration to its review record. MCP Release 1 additionally attaches `TC-MCP-01` through `TC-MCP-03` plus the Codex smoke. Enabling Release 2 requires `TC-CTX-01`, `TC-CTX-02`, and the dependent job/matching/report results. A failed mapped test reopens its requirement and blocks release; it cannot be waived by changing only this matrix.

## Related notes

- [[Home]]
- [[MOCs/Delivery MOC]]
- [[inception/REQUIREMENTS]]
- [[inception/EVIDENCE_CONTRACT]]
