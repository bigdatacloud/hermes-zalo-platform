# Comparison and adoption record

Inspected on 2026-09-04.

## cuongdev/hermes-zalo-plugin

Commit: `421398d3f2faa9b45533b6fd69db350e66e35d65` · License: MIT.

| Capability | Upstream | This repository | Decision |
|---|---|---|---|
| Transport | HTTP REST + SSE bridge | Correlated stdin/stdout sidecar | Keep sidecar: no listening port/token and simpler container lifecycle |
| Install/service | Cross-platform npm CLI, systemd/launchd/Task Scheduler | Embedded Hermes plugin deployment | Do not copy service manager; Hermes/s6 already supervises gateway |
| Media | Image/file/video/voice/sticker | Image/file/video/audio attachment | Adopted safe native attachment path; sticker deferred |
| Markdown styles | Yes | Yes | Adopted with MIT notice |
| Keepalive/reconnect | HTTP keepalive + WS retry + cookie relogin | Same bounded behavior | Adopted |
| Info-call protection | TTL cache, serialization, backoff | TTL cache, serialization, stale-cache fallback | Adopted |
| API surface | Generic 145-method passthrough | Explicit small operation allowlist | Reject passthrough; excessive account-management risk |
| Action permissions | Five permission groups | Operation allowlist by construction | Existing design is narrower and safer |
| SSE replay | 200-event ring | Direct child-process pipe | Not applicable; sidecar and adapter share lifecycle |
| ID safety | Converts IDs to strings after zca-js parsing | Patches websocket decoder before float64 loss | Existing implementation is stronger |
| Multi-profile routing | Adapter allowlists | Hermes core routes + adapter fail-closed allowlist | Existing implementation is stronger |

## Duonghn257/zalo_mcp

Commit: `1f10d7c3588f2db23cb9d029c91640e8bf17f338` · No LICENSE file found.

This is a Zalo **Official Account** MCP server, not a personal-account gateway. No source was copied. Useful design ideas retained independently:

- Keep OA secrets and rotating tokens outside model-visible tool results.
- Use string IDs.
- Add dry-run to all state-changing tools.
- Restrict local upload roots.
- Return structured API errors and redact sensitive log fields.
- Write MCP diagnostics to stderr only because stdout carries JSON-RPC.

OA support remains a separate optional component; enabling it requires an OA app, callback URL and OAuth grant.
