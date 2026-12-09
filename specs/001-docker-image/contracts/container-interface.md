# Contract: Container Interface

The public interface of `entrepataseturnos/entrepataseturnos-agent`, version **0.4.0**. Changes to
this contract require a version bump of the image (MAJOR for removals or behaviour changes).
What changed from 0.2.0 and why: `specs/003-api-chat-endpoint/contracts/container-interface-changes.md`.
What 0.4.0 adds (the chat WebSocket): `specs/004-websocket-chat/` (data-model.md §6–7, contracts/).

## Invocation

```text
docker run [--env-file .env] [-e VAR=value ...] \
  -v <dir with jwt-public.pem>:/etc/eptu/auth:ro -v <dir with token>:/var/run/secrets/mcp:ro \
  --read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges \
  entrepataseturnos/entrepataseturnos-agent:<version>
```

- Entrypoint: `python -m entrepataseturnos_agent` (exec form). No arguments are required.
- Run-as: UID/GID `10001`. The image MUST work with a read-only root filesystem.
- Exposed ports: `8000/tcp` (plain HTTP/1.1: `POST /api/chat` and `GET /healthz`). Since `0.2.0`.
- Files read (mount read-only): the API's token-signing public key (`AUTH_JWT_PUBLIC_KEY_FILE`, read once
  at startup) and the MCP service token (`MCP_TOKEN_FILE`, read on every MCP request; may be absent at
  startup). Since `0.3.0`.

## Environment variables

| Variable | Required | Values | Default |
|----------|----------|--------|---------|
| `LLM_PROVIDER` | no | `openai`, `anthropic` | `openai` |
| `OPENAI_API_KEY` | when `LLM_PROVIDER=openai` | secret | — |
| `ANTHROPIC_API_KEY` | when `LLM_PROVIDER=anthropic` | secret | — |
| `AGENT_VERIFY_CREDENTIALS` | no | `true`, `false` | `true` |
| `LOG_LEVEL` | no | `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL` | `INFO` |
| `AGENT_PORT` | no | `0`–`65535` | `8000` |
| `AGENT_HOST` | no | bind address | `0.0.0.0` |
| `LLM_MODEL` | **yes** (0.3.0) | model id valid for the provider key (checked at startup unless verification is off) | — |
| `AUTH_JWT_PUBLIC_KEY_FILE` | **yes** (0.3.0) | path to a PEM RSA public key, ≥ 2048 bits | — |
| `AUTH_JWT_ISSUER` | **yes** (0.3.0) | exact `iss` of the API's access tokens | — |
| `MCP_URL` | **yes** (0.3.0) | `http(s)://host[:port]/path` of the MCP endpoint | — |
| `MCP_TOKEN_FILE` | **yes** (0.3.0) | path of the projected service-account token | — |
| `AGENT_MAX_MESSAGE_CHARS` | no | `1`–`16000` | `4000` |
| `AGENT_MAX_HISTORY_TURNS` | no | `0`–`200` | `50` |
| `AGENT_MAX_TOOL_CALLS` | no | `0`–`20` | `8` |
| `AGENT_TOOL_TIMEOUT_SECONDS` | no | `1`–`60` | `20` |
| `AGENT_TOOL_RESULT_MAX_BYTES` | no | `1024`–`262144` | `32768` |
| `AGENT_MODEL_TIMEOUT_SECONDS` | no | `5`–`110` | `60` |
| `AGENT_REQUEST_DEADLINE_SECONDS` | no | `10`–`115` | `110` |
| `AGENT_MAX_OUTPUT_TOKENS` | no | `64`–`8192` | `1024` |
| `AGENT_MAX_CONCURRENT_CHATS` | no | `1`–`256` (shared by `POST` and WebSocket replies) | `16` |
| `AGENT_WS_ALLOWED_ORIGINS` | no (0.4.0) | comma-separated `https://host[:port]` (`http://` only for `localhost`/`127.0.0.1`); empty refuses every browser | `https://www.entrepataseturnos.com` |
| `AGENT_WS_AUTH_TIMEOUT_SECONDS` | no (0.4.0) | `1`–`60` | `10` |
| `AGENT_WS_IDLE_TIMEOUT_SECONDS` | no (0.4.0) | `60`–`3600` | `900` |
| `AGENT_WS_PING_INTERVAL_SECONDS` | no (0.4.0) | `5`–`60` (also the pong timeout; keep below the ingress read timeout) | `30` |
| `AGENT_WS_MAX_CONNECTIONS` | no (0.4.0) | `1`–`1024` | `64` |
| `AGENT_WS_MESSAGES_PER_MINUTE` | no (0.4.0) | `1`–`120` | `30` |

No variable is ever echoed by value in output.

## HTTP

The listener opens on `AGENT_HOST:AGENT_PORT` **after** the configuration is validated and the
credentials verified (since 0.3.0; it opened before verification in 0.2.0). TLS, CORS, rate limits and
edge timeouts belong to the ingress in front of the agent.

- `POST /api/chat`: see `specs/003-api-chat-endpoint/contracts/chat-api.md`.
- WebSocket `/api/chat` (since 0.4.0): see `specs/004-websocket-chat/contracts/chat-websocket.md`. The
  handshake's `Origin` must be in `AGENT_WS_ALLOWED_ORIGINS` (else HTTP `403`); frames ≤ 64 KiB, no
  compression, server pings every `AGENT_WS_PING_INTERVAL_SECONDS`.
- `GET /healthz` (also `HEAD`): never contacts the model provider or the MCP server; not logged.

| State | `/healthz` |
|-------|------------|
| VERIFYING | connection refused |
| SERVING | `200 {"status":"ok"}` |
| DRAINING (after SIGTERM/SIGINT) | `503 {"status":"unavailable"}` |

Any other path returns the agent's JSON `404`; other methods on `/api/chat` return `405` with `Allow: POST`
(a `GET` is accepted only as a WebSocket handshake).
The agent starts and stays ready while the MCP server is unreachable.

## Exit codes

| Code | Meaning |
|------|---------|
| 0 | Graceful stop after SIGTERM/SIGINT |
| 1 | Unexpected internal error, or the HTTP port could not be bound |
| 2 | Configuration invalid or required setting missing (also: unreadable/invalid public key, unknown `LLM_MODEL`) |
| 3 | Provider rejected the credentials |
| 4 | Provider unreachable after retries |

## Signals

- `SIGTERM` (the `STOPSIGNAL`) and `SIGINT`: stop accepting connections, `/healthz` → `503`, let chats in
  flight finish for up to **125 s**, then exit 0. When idle the process exits within 10 s.
- WebSockets drain first (since 0.4.0), inside the same 125 s: idle sockets are closed at once with `1012`
  ("restarting, reconnect"); a socket with a reply running gets the rest of that reply, then `1012`; replies
  still running when the budget is spent end with an `error` `timeout` event and `1012`.

## Output (stdout, JSON Lines)

Every line is one JSON object with at least:

```json
{"ts": "2026-12-07T12:00:00.000Z", "level": "INFO", "event": "agent.ready",
 "correlation_id": "…", "version": "0.4.0"}
```

Lifecycle events, in order:

| Event | Level | Extra fields |
|-------|-------|--------------|
| `agent.starting` | INFO | — |
| `config.invalid` | ERROR | `missing` / `invalid`: list of env-var **names** |
| `http.listening` | INFO | `port` |
| `http.bind_failed` | ERROR | `port` |
| `provider.verifying` | INFO | `provider` |
| `provider.verify_skipped` | WARNING | `provider` |
| `provider.auth_failed` | ERROR | `provider` |
| `provider.unavailable` | ERROR | `provider`, `attempts` |
| `agent.ready` | INFO | `provider` |
| `agent.stopping` | INFO | `signal` |
| `agent.stopped` | INFO | — |
| `agent.crashed` | CRITICAL | `error_type` (class name only) |

Chat events (since 0.3.0), each with that chat's own `correlation_id` (also returned as `X-Correlation-Id`):

| Event | Level | Extra fields |
|-------|-------|--------------|
| `auth.rejected` | INFO | `reason` |
| `audit.model_call` | INFO | `provider`, `model`, `outcome`, `latency_ms`, `input_tokens`, `output_tokens` |
| `audit.tool_call` | INFO | `server`, `tool`, `outcome`, `latency_ms`, `result_bytes`, `truncated` |
| `chat.completed` | INFO | `status`, `finish`, `latency_ms`, `model_calls`, `tool_calls`, `user` (pseudonym) |
| `chat.failed` | INFO | `status`, `error_code`, `latency_ms`, `model_calls`, `tool_calls`, `user` |
| `chat.abandoned` | INFO | as `chat.failed`, when the client went away |
| `chat.cancelled` | INFO | WebSocket only (0.4.0): `reason` (`stop`, `disconnect`), counters, `user` |
| `tools.catalog_drift` | WARNING | tool names only: `not_listed`, `not_read_only`, `bad_schema` |
| `tools.catalog_refresh_failed` | WARNING | `error_type` |

WebSocket replies (since 0.4.0) log the same `audit.*` events and `chat.completed` / `chat.failed` with
`transport: "ws"` and `connection_id` instead of `status`; each message has its own `correlation_id`
(also sent in its `ack` and final event). Connection events carry no `correlation_id` of their own:

| Event | Level | Extra fields |
|-------|-------|--------------|
| `ws.refused` | INFO | `reason` (`origin`, `busy`, `draining`) |
| `ws.opened` | INFO | `connection_id` |
| `ws.authenticated` | INFO | `connection_id`, `user` (pseudonym); again on each token refresh |
| `ws.auth_rejected` | INFO | `connection_id`, `reason` |
| `ws.closed` | INFO | `connection_id`, `close_code`, `reason`, `duration_ms`, `messages`, `user` |
| `chat.dependency_failed` | WARNING | `error_type` |

Guarantees: no secret values, no stack traces, and no environment dumps in output. Never logged: message
text, history, tool arguments or results, any token or key; people appear only as a per-process pseudonym.

## Image metadata

- Tags: `<version>` (never overwritten) and `latest`.
- Platforms: `linux/amd64`, `linux/arm64`.
- OCI labels: `org.opencontainers.image.title`, `.version`, `.revision`, `.source`, `.created`.
- Attestations: SBOM and provenance.
