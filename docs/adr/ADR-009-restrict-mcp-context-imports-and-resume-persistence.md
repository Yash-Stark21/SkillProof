---
title: "ADR-009: Restrict MCP context imports and resume persistence"
aliases:
  - "ADR-009"
  - "MCP context import privacy"
type: adr
status: accepted
adr_id: ADR-009
phase: implementation
owner: solo-developer
created: 2026-07-26
updated: 2026-07-26
tags: [skillproof, architecture, adr, mcp, privacy, security]
---

# ADR-009: Restrict MCP context imports and resume persistence

- **Status:** Accepted
- **Date:** 2026-07-26
- **Decision owners:** Product and technical lead
- **Related requirements:** FR-05, FR-10, NFR-03, NFR-05, NFR-09

## Context

SkillProof can benefit from user-approved job descriptions and resume context held by local tools, but external MCP content is neither trusted nor automatically authoritative. Allowing requests to choose a command, server URL, credential, or unrestricted resource URI would create command-execution and data-exfiltration paths. Persisting a complete resume would also exceed the minimum data needed for evidence-backed matching.

The job-description, correction, matching, and report flow remains authoritative. Imported material must not silently change a comparison, and the context-import capability must stay unavailable until its dependent product flow and adversarial tests are ready.

## Decision

Add a transport-neutral `ContextSource` port and one restricted local stdio MCP implementation:

- Sources are supplied only through administrator-controlled startup configuration and are immutable for the process lifetime. Every allowed URI prefix explicitly declares whether it may feed the `job` endpoint, the `resume` endpoint, or both; a purpose mismatch fails before launching a source read.
- Every context-import HTTP route requires the direct ASGI peer to be IPv4/IPv6 loopback. Forwarded client headers are not authorization input, trusted-proxy rewriting is unsupported, and the local server is run without proxy-header trust.
- The client uses only `resources/list` and `resources/read`. It does not call tools, prompts, sampling, elicitation, or arbitrary URLs.
- Requests supply only a configured `source_id`, an allowlisted `resource_uri`, and endpoint-specific selection fields. They cannot supply commands, arguments, server locations, credentials, or URI-prefix policy.
- Only text/plain, text/markdown, and application/json resources are accepted. Reads are bounded to 200,000 bytes, use a configured timeout no greater than 60 seconds, and enforce canonical scheme-aware URI prefixes. Prefix confusion, dot/backslash traversal, encoded traversal, and unsafe URI components are rejected before calling the source.
- Before each read, the exact URI must appear within at most 20 pages of the source's bounded `resources/list` output; repeated cursors fail. At most 16 returned content parts are accepted and every part must repeat the exact requested URI.
- Source concurrency is capped at four subprocesses. Newline-delimited stdio frames over 4,194,304 bytes are rejected before SDK parsing; resource pages, names, titles/descriptions, MIME strings, cursors, content parts, and content bytes are independently bounded. Source/resource display metadata is control-stripped and redacted before API serialization; child diagnostics are discarded.
- Imported text is untrusted data. It is redacted before display, hashing, or persistence and is never interpreted as an instruction or executed.

Imported job descriptions retain sanitized text under the existing 50–20,000-character rule. The system also stores source ID, resource URI, retrieval time, character count, and the SHA-256 of the sanitized text. Parsed skills remain unconfirmed until the user explicitly replaces or confirms the revision; an import cannot affect a report before that confirmation.

A resume preview is capped at 50,000 characters and kept only in a 15-minute in-process store capped at 32 entries and 500,000 aggregate characters. Expiry uses a monotonic clock, and the preview response carries `Cache-Control: no-store`. It is lost on restart and consumed before the one-shot selection save, including on validation/write failure. The database stores only explicitly selected, nonblank, one-based inclusive line ranges: at most 20 selections and 2,000 characters in aggregate, with at least one nonblank normalized resume line left unselected. This prevents one range or several ranges from persisting the entire resume, including short resumes below the character cap. Each stored snippet has its own SHA-256 and links to source ID, exact resource URI, and the preview's original retrieval time. Migration `0005_context_privacy` requires resume provenance to omit the full-preview hash and character count as well as the full text.

The feature is experimental, local-only, and disabled by default. Activation requires the job correction, matching, and report dependencies plus the adversarial release gates in the backlog. Public or remote context sources require a new decision.

## Consequences

### Positive

- Users can reuse approved local context without exposing an arbitrary MCP client surface.
- Job imports remain reviewable and subject to the same confirmation rule as pasted text.
- Resume persistence is minimized to user-selected excerpts with auditable hashes and provenance.
- Monotonic expiry, bounded process-local storage, no-store responses, and absence of durable full-document fingerprints make the privacy boundary explicit and testable.

### Costs and risks

- A process restart, cache-capacity rejection, or failed one-shot selection intentionally requires a fresh preview.
- URI-prefix checks and MIME/size limits can reject resources a user expected to import.
- Pattern redaction cannot recognize every sensitive value, so snippets still require user review.
- Stdio source processes are trusted administrator configuration and must be governed outside request input.

## Alternatives considered

- **Accept MCP connection details in each API request:** rejected because it permits command and network-target injection.
- **Expose MCP tools as well as resources:** rejected because importing text needs no model-controlled action loop.
- **Persist complete resumes:** rejected as unnecessary and privacy-expansive.
- **Store previews in PostgreSQL or Redis:** rejected; short-lived in-process loss is an intentional privacy property.
- **Enable the feature by default:** rejected until dependent services and adversarial gates pass.

## Validation

- Tests reject non-loopback/proxy peers, request-controlled commands, server URLs, credentials, prefix-confusable URIs, dot/backslash or encoded traversal, unadvertised/mismatched content URIs, and resources outside configured canonical URI prefixes.
- Tests cover oversized/redacted metadata, pagination/cursor cycles, excessive content parts, subprocess saturation, unsupported MIME types, oversized/blank resources, timeouts, source crashes, and safe errors.
- Prompt-injection strings remain inert plain text and cannot invoke a tool or alter policy.
- Controllable wall/monotonic clocks prove 15-minute expiry, cache capacity, `Cache-Control: no-store`, and one-shot consumption.
- Database and log assertions prove complete resume text/hash/count are never persisted or logged, full-cover range unions are rejected, and saved snippets retain redacted text, hashes, source ID/URI, and the preview's original retrieval time.
- Feature-disabled tests return a safe not-found-style error and launch no MCP process.

## Related notes

- [[Home]]
- [[MOCs/Engineering MOC]]
- [[adr/ADR-008-adopt-mcp-as-a-constrained-protocol-adapter]]
- [[inception/ARCHITECTURE]]
- [[inception/API_CONTRACT]]
- [[inception/DATA_MODEL]]
- [[inception/RISK_REGISTER]]
