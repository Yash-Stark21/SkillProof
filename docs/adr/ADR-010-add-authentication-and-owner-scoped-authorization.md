---
title: "ADR-010: Add authentication and owner-scoped authorization"
aliases:
  - "ADR-010"
  - "Authentication and owner-scoped authorization"
type: adr
status: accepted
adr_id: ADR-010
phase: implementation
owner: solo-developer
created: 2026-12-16
updated: 2026-12-16
tags: [skillproof, architecture, adr, auth, security]
---

# ADR-010: Add authentication and owner-scoped authorization

- **Status:** Accepted
- **Date:** 2026-12-16
- **Decision owners:** Product and technical lead
- **Related requirements:** BR-01 through BR-04, FR-01 through FR-10, NFR-03, NFR-05, NFR-06, NFR-08, NFR-09
- **Supersedes:** [[adr/ADR-006-defer-auth-workers-microservices]] (authentication deferral only; modular-monolith and in-process scanning boundaries remain governed by [[adr/ADR-005-in-process-v1-scanning]])

## Context

`ADR-006` deferred authentication while SkillProof operated solely as an unauthenticated public-repository workflow. With job descriptions, privacy-minimized resume context imports, and personalized match reports persisted in PostgreSQL, SkillProof now stores user-owned inputs and career claims that must be isolated per user while keeping the public repository-scanning demonstration accessible.

At the same time, SkillProof remains a single-developer FastAPI modular monolith backed by PostgreSQL 18. Authentication and authorization must therefore be explicit, explainable from HTTP request to database row, resistant to common session/JWT/IDOR failure modes, and free of Redis or external identity-provider operational overhead.

## Decision

Introduce a local account, token/session, and owner-scoped RBAC layer in SkillProof while preserving `ADR-006`'s single modular monolith and `ADR-005`'s in-process scan execution:

1. **Accounts and password hashing:**
   - Persist `users` in PostgreSQL (`0006_auth_layer`) with normalized lowercase `email`, Argon2id `password_hash`, `role` constrained to `'user'` or `'admin'`, and `is_active` flag.
   - Public registration (`POST /api/v1/auth/register`) always assigns `role='user'` and rejects unexpected fields (`extra="forbid"`). Login executes constant-time dummy Argon2id verification on unknown emails and returns a generic `401 INVALID_CREDENTIALS`.
2. **Short-lived JWT access tokens + PostgreSQL rotating refresh sessions:**
   - Access tokens are `HS256` JWTs (default 15-minute TTL) signed with `AUTH_JWT_SECRET` (minimum 32 UTF-8 bytes) carrying `sub`, `sid`, `fid`, `role`, `type="access"`, `iss`, `aud`, `iat`, `nbf`, `exp`, and `jti`.
   - Refresh tokens are high-entropy opaque secrets (`secrets.token_urlsafe(32)`) stored only as `SHA-256` digests in `user_sessions` (default 7-day TTL) with `family_id` and `replaced_by_session_id`.
   - `POST /api/v1/auth/refresh` locks the session row (`SELECT ... FOR UPDATE`), issues a successor row in the same `family_id`, and revokes the consumed row. Presenting an already-revoked refresh token revokes the entire `family_id` and fails with `401 AUTH_SESSION_REVOKED`.
   - Protected-route authentication validates the JWT signature/claims **and** checks that `sid` is unrevoked, unexpired, and belongs to an active user in PostgreSQL, giving immediate logout and deactivation enforcement.
3. **Public vs. authenticated endpoint boundary and owner-scoped RBAC:**
   - `GET /api/v1/health/*` remain public.
   - `POST/GET /api/v1/scans*` remain usable anonymously (`owner_user_id = NULL`). When a caller supplies a valid bearer token, the created scan is bound to `principal.user_id` and readable only by the owner or `admin`. Sending a malformed/expired/revoked `Authorization` header fails closed with `401`.
   - `POST/GET/PATCH /api/v1/job-descriptions*`, `POST/GET /api/v1/reports*`, and all `ADR-009` context-import endpoints require authentication (`401 AUTH_REQUIRED` when absent). Context-import routes retain `require_loopback_peer` ahead of authentication.
   - In-memory `ResumePreviewStore` entries are bound to `owner_user_id` (capped at 8 per user), and one-shot `consume()` verifies ownership before removing the entry so another user cannot burn an owner's preview.
   - Cross-owner object lookups return `404 RESOURCE_NOT_FOUND` (or `404 RESUME_PREVIEW_EXPIRED`) before checking revision/readiness preconditions (`409`) to prevent existence oracles.
4. **Abuse controls and MCP adapter:**
   - `/auth/register`, `/auth/login`, and `/auth/refresh` apply a bounded in-memory sliding-window rate limiter returning `429 RATE_LIMITED` with `Retry-After`.
   - The local stdio MCP client (`ADR-008`) accepts an optional `SKILLPROOF_API_TOKEN`, forwards `Authorization: Bearer <token>` on `/scans*` requests (omitting it on `health/ready`), and maps `401`/`403` into safe error codes without leaking tokens.

## Consequences

### Positive

- User-owned job descriptions, reports, context imports, resume previews, and authenticated scans are isolated per owner with instant session revocation.
- Anonymous public repository scanning and the existing Vue 3 demonstration remain uninterrupted.
- Every step from FastAPI dependency injection to PyJWT verification, `user_sessions` validation, central `authz` policy, and PostgreSQL `owner_user_id` foreign keys is self-contained and easy to audit.

### Costs and risks

- Every authenticated API request executes one indexed primary-key join against `user_sessions` and `users`; a future multi-service split can replace this with short-TTL caching or Redis if measured load requires it.
- Legacy `NULL`-owned rows on protected tables from pre-`0006` databases are visible only to `admin` accounts.
- `AUTH_JWT_SECRET` rotation invalidates outstanding access tokens immediately; refresh sessions remain valid until expiry or revocation.

## Alternatives considered

- **Pure stateless JWT without a database session table:** rejected because logout and refresh-token replay revocation cannot take effect immediately without server-side session state.
- **Opaque cookie-only sessions without bearer JWT:** deferred for primary API auth because the local stdio MCP adapter and REST API clients authenticate naturally with `Authorization: Bearer` headers without browser cookie jars.
- **GitHub OAuth 2.0 and private-repository scopes:** remains deferred until private-repository scanning is an accepted requirement.
- **Multi-tenant organizations/workspaces:** rejected for v1 as unnecessary complexity while SkillProof serves individual developers and portfolio reviewers.

## Validation

- Unit tests cover Argon2id hashing/dummy timing, HS256 JWT validation/algorithm pinning, refresh rotation and replay family revocation, owner/admin authorization truth tables, sliding-window rate limiting, and MCP optional bearer token handling.
- API contract tests cover all `/api/v1/auth/*` endpoints, `extra="forbid"` mass-assignment rejection, `Cache-Control: no-store`, `401` fail-closed behavior on `/scans`, `404` anti-enumeration before `409` checks, and `403 CONTEXT_IMPORT_LOCAL_ONLY` precedence.
- PostgreSQL integration tests verify migration `0006_auth_layer` upgrade and data-aware downgrade guards, row-level locking on refresh rotation, and end-to-end isolation.

## Related notes

- [[Home]]
- [[MOCs/Engineering MOC]]
- [[adr/ADR-005-in-process-v1-scanning]]
- [[adr/ADR-006-defer-auth-workers-microservices]]
- [[adr/ADR-008-adopt-mcp-as-a-constrained-protocol-adapter]]
- [[adr/ADR-009-restrict-mcp-context-imports-and-resume-persistence]]
- [[inception/API_CONTRACT]]
- [[inception/DATA_MODEL]]
- [[inception/DECISION_LOG]]
- [[inception/RISK_REGISTER]]
