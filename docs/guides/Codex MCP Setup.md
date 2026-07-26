---
title: SkillProof Codex MCP Setup
aliases:
  - Codex MCP Setup
  - SkillProof MCP Runbook
type: guide
status: active
phase: implementation
owner: solo-developer
created: 2026-07-26
updated: 2026-07-26
tags:
  - skillproof
  - mcp
  - codex
  - windows
---

# SkillProof Codex MCP Setup

This runbook connects local Codex to the SkillProof stdio MCP adapter. The adapter is stateless and calls the loopback FastAPI API; it does not access PostgreSQL directly.

## 1. Prerequisites

- Trust this repository in Codex so project-scoped `.codex/config.toml` is loaded.
- Create `backend/.venv` and install the backend with its development dependencies.
- Provision PostgreSQL and migrate the database.
- Start FastAPI on `127.0.0.1:8000` before invoking a SkillProof tool.

From the repository root:

```powershell
Set-Location backend
.\.venv\Scripts\python.exe -c "import sys; print(sys.executable)"
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
Set-Location ..
powershell -ExecutionPolicy Bypass -File .\backend\scripts\setup_local_postgres.ps1
```

## 2. Generate the project-scoped Codex configuration

Run:

```powershell
powershell -ExecutionPolicy Bypass -File .\backend\scripts\setup_codex_mcp.ps1
```

The script validates the local virtual environment and loopback API URL, then writes `.codex/config.toml` with absolute Windows paths. It refuses to overwrite an existing project configuration. If a config already exists, copy the `mcp_servers.skillproof` tables from `.codex/config.example.toml` and replace `<PROJECT_ROOT>` with the absolute repository path.

To use another loopback port:

```powershell
powershell -ExecutionPolicy Bypass -File .\backend\scripts\setup_codex_mcp.ps1 `
  -ApiBaseUrl http://127.0.0.1:8100/api/v1
```

The local release rejects non-loopback API URLs.

## 3. Start the API

In a separate PowerShell window:

```powershell
Set-Location backend
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-proxy-headers --loop app.core.event_loop:selector_event_loop
```

Restart Codex after changing `.codex/config.toml`. Codex desktop, CLI, and the IDE extension share MCP configuration for the same host. In a trusted project, `/mcp` or the MCP settings screen should show `skillproof`.

## 4. Verify the server

The project config allows exactly:

- `check_skillproof_health`
- `start_repository_scan`
- `get_scan_status`
- `list_scan_evidence`
- `get_evidence_item`

It uses `default_tools_approval_mode = "writes"` and explicitly prompts before `start_repository_scan`. Read tools remain read-only. A normal smoke flow is:

1. Check readiness.
2. Approve one repository scan.
3. Poll status while honoring `Retry-After`.
4. List evidence using the returned opaque cursor.
5. Read the exact evidence resource.

Repository text is untrusted data. Only high- or medium-confidence, claim-eligible evidence is proof; no result under partial coverage proves absence.

Run the protocol smoke directly:

```powershell
Set-Location backend
.\.venv\Scripts\python.exe -m pytest tests\integration\test_mcp_stdio.py -q
```

This starts the stdio subprocess through the MCP SDK and verifies the published tool/resource surface. It does not require a live API or database for the handshake.

For the complete local workflow, launch the API against the configured isolated
`*_test` database:

```powershell
Set-Location backend
.\.venv\Scripts\python.exe scripts\run_live_acceptance.py
```

After explicitly approving the public repository scan, run the SDK smoke in a
second window:

```powershell
Set-Location backend
.\.venv\Scripts\python.exe scripts\smoke_mcp.py https://github.com/fastapi/fastapi
```

That command performs readiness → start → poll → list one evidence item → read
its exact `skillproof://` resource. To recheck an already completed live scan
without creating work, pass `--existing-scan-id <UUID>` instead.

## 5. Experimental context-import boundary

The separate Release 2 context-import client remains disabled by default through `MCP_CONTEXT_IMPORTS_ENABLED=false`; it is not part of the five Codex-facing tools above. Administrator source commands, arguments, and URI-prefix policies come only from process startup configuration. Each `allowed_uri_prefixes` entry is an object such as `{"prefix":"career://jobs/","purposes":["job"]}` or `{"prefix":"career://resumes/","purposes":["resume"]}`; unscoped legacy string prefixes are rejected when the feature is enabled. Do not expose these endpoints through a reverse proxy or enable proxy-header trust: every context route checks the direct ASGI peer for IPv4/IPv6 loopback.

When explicitly enabled for local adversarial testing, reads require an exact resource URI advertised by the configured source and a matching administrator-declared endpoint purpose, and keep source subprocesses, 4 MiB stdio frames, pages, metadata, content parts/bytes, and timeouts bounded. Resume previews are returned with `Cache-Control: no-store`, expire after 15 monotonic minutes from a capacity-bounded in-process cache, and persist only a proper subset of selected lines plus snippet hashes/provenance—not the complete resume text, hash, or character count.

## 6. Troubleshooting

- **Server does not appear:** confirm the repository is trusted, the generated config exists, and Codex was restarted.
- **Startup fails:** verify `.venv\Scripts\python.exe` exists and `.\.venv\Scripts\python.exe -c "import mcp"` succeeds from `backend`.
- **Health tool reports unavailable:** start FastAPI and PostgreSQL, then call readiness again.
- **Protocol parse errors:** do not add stdout logging to the MCP process; diagnostics belong on stderr.
- **Config already exists:** merge only the SkillProof tables from the example. Do not overwrite unrelated Codex settings.
- **Context route rejects a request:** connect directly over loopback and keep `--no-proxy-headers`; proxying/forwarded client identity is intentionally unsupported.

## Official references

- [Codex Model Context Protocol configuration](https://learn.chatgpt.com/docs/extend/mcp)
- [Codex configuration files](https://learn.chatgpt.com/docs/config-file/config-basic)

## Related notes

- [[Home]]
- [[MOCs/Engineering MOC]]
- [[adr/ADR-008-adopt-mcp-as-a-constrained-protocol-adapter]]
- [[inception/ARCHITECTURE]]
- [[inception/API_CONTRACT]]
