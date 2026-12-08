# Contract delta: container interface `0.2.0` → `0.3.0`

Changes to [`specs/001-docker-image/contracts/container-interface.md`](../../001-docker-image/contracts/container-interface.md).
That file is updated during implementation to describe `0.3.0`; this delta records what changes and why.

## Breaking: new required settings

| Variable | Required | Values | Default |
|---|---|---|---|
| `LLM_MODEL` | **yes** | model id valid for the configured provider key (checked at startup) | — |
| `AUTH_JWT_PUBLIC_KEY_FILE` | **yes** | path to a PEM RSA public key (≥ 2048 bits) | — |
| `AUTH_JWT_ISSUER` | **yes** | exact `iss` of API access tokens | — |
| `MCP_URL` | **yes** | `http(s)://host[:port]/path` of the MCP endpoint | — |
| `MCP_TOKEN_FILE` | **yes** | path of the projected service-account token (read per call, may not exist at startup) | — |

Missing or invalid → `config.invalid` naming the variables, exit `2` (unchanged mechanism).

## New optional settings

`AGENT_MAX_MESSAGE_CHARS` (4000), `AGENT_MAX_HISTORY_TURNS` (50), `AGENT_MAX_TOOL_CALLS` (8),
`AGENT_TOOL_TIMEOUT_SECONDS` (20), `AGENT_TOOL_RESULT_MAX_BYTES` (32768), `AGENT_MODEL_TIMEOUT_SECONDS` (60),
`AGENT_REQUEST_DEADLINE_SECONDS` (110, max 115), `AGENT_MAX_OUTPUT_TOKENS` (1024), `AGENT_MAX_CONCURRENT_CHATS` (16).
Ranges in [data-model.md](../data-model.md) §1.

## HTTP

- New `POST /api/chat` ([chat-api.md](chat-api.md)).
- `/healthz`: during credential verification the port is not yet open (was: `503`); `200` while serving; `503` while
  draining.
- Exposed port unchanged: `8000/tcp`.

## Signals and exit

- SIGTERM/SIGINT: stop accepting connections, `/healthz` → `503`, finish in-flight chats for up to **125 s**, exit `0`
  (was: exit within 10 s). Container tests' 10 s bound applies only when idle.

## Exit codes

Unchanged. Code `2` now also covers an unreadable/invalid public key file and an unknown `LLM_MODEL`.

## Log events

Added: `auth.rejected`, `chat.completed`, `chat.failed`, `audit.model_call`, `audit.tool_call`,
`tools.catalog_drift`. Events of a chat carry that chat's `correlation_id`; lifecycle events keep the process one.
Never logged: message text, history, tool arguments or results, any token or key.
