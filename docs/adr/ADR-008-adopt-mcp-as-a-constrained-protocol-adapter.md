---
title: "ADR-008: Adopt MCP as a constrained protocol adapter"
aliases:
  - "ADR-008"
  - "Constrained MCP adapter"
type: adr
status: accepted
adr_id: ADR-008
phase: implementation
owner: solo-developer
created: 2026-07-26
updated: 2026-07-26
tags: [skillproof, architecture, adr, mcp, codex, security]
---

# ADR-008: Adopt MCP as a constrained protocol adapter

- **Status:** Accepted
- **Date:** 2026-07-26
- **Decision owners:** Product and technical lead
- **Related requirements:** BR-01, BR-03, BR-04, FR-09, NFR-05, NFR-08

## Context

Codex needs a safe way to start a SkillProof scan and inspect its deterministic results. SkillProof already owns scan state, persistence, evidence qualification, coverage semantics, and safe errors behind `/api/v1`. A second MCP-owned domain or direct database adapter would duplicate those rules and could let a model create evidence or reinterpret incomplete coverage.

The first supported host is local Codex on Windows. Remote MCP transport would add authentication, authorization, rate limiting, Origin validation, and OAuth metadata that are not part of the local MVP.

## Decision

Expose a local stdio MCP server as a stateless protocol adapter over the running FastAPI API:

- The adapter targets `SKILLPROOF_API_BASE_URL`, defaulting to `http://127.0.0.1:8000/api/v1`, and rejects non-loopback hosts plus URLs containing credentials, query/fragment components, backslashes, or parent traversal.
- It has no database, repository filesystem, arbitrary HTTP, prompt, sampling, elicitation, or MCP Task capability.
- It exposes exactly five tools: `check_skillproof_health`, `start_repository_scan`, `get_scan_status`, `list_scan_evidence`, and `get_evidence_item`.
- It exposes the evidence contract, scan status, and exact evidence as `skillproof://` resources. Scan and evidence identifiers remain API-owned opaque values.
- Read tools are annotated read-only. Starting a scan is annotated as side-effecting, non-idempotent, and open-world, and Codex configuration requires explicit approval for it.
- Tool results provide schema-validated structured content and a compact text fallback. The adapter preserves pagination and polling metadata, including safe request IDs and `Retry-After`.
- Cross-tool safety instructions state that repository text is untrusted, only qualifying evidence is proof, and absence under partial coverage is unverified.
- Protocol output uses stdout exclusively. Diagnostics use stderr, and REST failures become safe MCP execution errors without upstream bodies, secrets, stack traces, or source text.
- The Python MCP SDK remains on the stable `1.x` line until a separately tested upgrade decision.

FastAPI remains the sole owner of scans and deterministic evidence. MCP cannot create or modify evidence, change confidence, validate a claim, or bypass the evidence ledger.

Streamable HTTP and public deployment remain deferred until their authentication and network-edge controls are designed and accepted.

## Consequences

### Positive

- Codex gains a small tool surface without creating a second domain implementation.
- Existing API authorization, validation, persistence, and error rules remain authoritative.
- Stdio plus a loopback-only API target keeps the initial trust boundary local and testable.
- Exact evidence resources give reviewers a stable provenance link.

### Costs and risks

- FastAPI and PostgreSQL must already be running for all tools except the MCP handshake.
- An API contract change can break the adapter, so schemas and HTTP-to-MCP mappings require compatibility tests.
- Tool annotations and host approval configuration are complementary controls; neither replaces server-side validation.
- A future remote transport is a separate security project, not a configuration toggle.

## Alternatives considered

- **Give the MCP server direct database access:** rejected because it would bypass API services and duplicate evidence rules.
- **Let the model create or upgrade evidence:** rejected because it violates deterministic authority and “no evidence, no claim.”
- **Expose every API route automatically:** rejected because generated breadth would weaken least privilege and tool annotations.
- **Launch with Streamable HTTP:** rejected until authentication, authorization, rate limiting, Origin validation, and OAuth metadata exist.
- **Embed an OpenAI model in SkillProof:** rejected; tool calling does not require a model inside the product.

## Validation

- MCP schema snapshots contain exactly the approved five tools and three resource forms.
- Annotation tests prove only scan creation is side-effecting and non-idempotent.
- A real stdio subprocess test initializes through the MCP SDK, lists tools/resources, and verifies stdout contains protocol frames only.
- Mapping tests cover strict base-URL validation, pagination, `Retry-After`, timeouts, backend unavailability, safe request IDs, and error-body suppression.
- Windows CI runs the stdio smoke test; a manual Codex smoke performs start → poll → list evidence → read exact evidence.

## Related notes

- [[Home]]
- [[MOCs/Engineering MOC]]
- [[adr/ADR-002-rule-based-detection-before-ai]]
- [[adr/ADR-003-commit-pinned-evidence]]
- [[inception/ARCHITECTURE]]
- [[inception/API_CONTRACT]]
- [[inception/RISK_REGISTER]]
