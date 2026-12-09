# Contract: `POST /api/chat` and `GET /healthz`

**Producer**: this repository (agent image `0.3.0`+) · **Consumers**: the Entre Patas e Turnos site/app (through
ingress-nginx at `https://api.entrepataseturnos.com/api/chat`), the deploy repo's release gate, the kubelet (`/healthz`).

The agent speaks plain HTTP/1.1 on `AGENT_HOST:AGENT_PORT` (default `0.0.0.0:8000`). TLS, CORS (including `OPTIONS`
preflight), rate limits, the 64 KiB edge body limit and proxy timeouts belong to ingress-nginx and are not handled here.

## `POST /api/chat`

### Processing order (normative)

1. **Authenticate** (before reading the body). Failure → `401`.
2. **Negotiate**: if `Accept` admits only `text/event-stream` → `406`.
3. **Read and validate the body** (≤ 64 KiB, `application/json` content). Failure → `413` / `400`.
4. **Admit** (≤ `AGENT_MAX_CONCURRENT_CHATS` in flight). Over capacity → `503 busy`.
5. **Run** the conversation with read-only tools; reply `200` or fail `503`.

### Request

Headers: `Authorization: Bearer <API access token>` (required), `Content-Type: application/json`,
`Accept: application/json` (optional; absent or `*/*` means JSON).

```json
{
  "message": "Quais datas estão livres para hospedagem em janeiro?",
  "history": [
    { "role": "user", "text": "Oi!" },
    { "role": "assistant", "text": "Olá! Sou o Patu. Como posso ajudar?" }
  ]
}
```

| Field | Rules |
|---|---|
| `message` | required string, 1–4000 characters (configurable), not blank |
| `history` | optional array, ≤ 50 items (configurable), oldest first |
| `history[].role` | `"user"` or `"assistant"` only |
| `history[].text` | string, 1–4000 characters |
| any other field | rejected (`400 invalid_request`) |

History is the client's record of earlier visible turns; it is treated as untrusted text. It never carries tool calls,
tool results, system text or confirmations.

### Authentication

`Authorization` must be exactly `Bearer <token>` (scheme case-insensitive, one space, token ≤ 8192 characters of
`[A-Za-z0-9_-]` and two dots). The token must be RS256-signed by the key at `AUTH_JWT_PUBLIC_KEY_FILE`, with `iss` equal
to `AUTH_JWT_ISSUER`, `exp` not more than 60 s in the past, and a `sub`. A token carrying `aud` is rejected.

### Success — `200 application/json`

```json
{
  "reply": { "role": "assistant", "text": "Em janeiro há vagas de 6 a 12 e de 20 a 27…" },
  "finish": "complete",
  "correlation_id": "4f1c2a9d0b8e4f6a9c3d2e1f0a9b8c7d"
}
```

`finish`: `complete` (normal) or `limit` (tool-call budget exhausted; the text is a best-effort answer or an apology).
Header `X-Correlation-Id` carries the same value. The client appends `{"role":"user","text":<message>}` and
`{"role":"assistant","text":<reply.text>}` to its history for the next request.

### Errors — always `application/json`

```json
{ "error": { "code": "unauthorized", "message": "A valid sign-in token is required." },
  "correlation_id": "4f1c2a9d0b8e4f6a9c3d2e1f0a9b8c7d" }
```

| Status | `error.code` | When | Extra headers |
|---|---|---|---|
| 400 | `invalid_request` | body not JSON, wrong shape, limits exceeded, unknown fields | |
| 401 | `unauthorized` | any authentication failure (same body for every reason) | `WWW-Authenticate: Bearer` |
| 404 | `not_found` | a path under `/api/chat/` the agent does not define, or any other unknown path | |
| 405 | `method_not_allowed` | a method other than `POST` on `/api/chat` | `Allow: POST` |
| 406 | `not_acceptable` | the client accepts only `text/event-stream` (streaming not available yet) | |
| 413 | `payload_too_large` | body over 64 KiB | |
| 503 | `busy` | too many chats in flight | `Retry-After: 5` |
| 503 | `unavailable` | the model provider or the MCP server is unavailable or refused the agent | `Retry-After: 30` |
| 503 | `timeout` | the reply could not be produced within the request deadline | |
| 500 | `internal` | unexpected error (no details) | |

`401` is decided before the body is read: the release gate's `POST {}` without a token must get `401`, not `400`.
Messages are generic; they never contain stack traces, paths, tokens, model output or system instructions.

### Behaviour guarantees

- Tools run as the token's person (their API permissions). Only read-only tools exist in this version; a request to
  change something gets an explanation, not a change.
- No conversation state is kept between requests.
- The reply (success or error) is complete within 120 s (deadline 110 s by default).
- If the client disconnects, model and tool work for that request stops.

### Reserved: streaming (Follow-up TODO-1, not in this version)

> **Delivered in 0.4.0 over a WebSocket on the same path**: see
> [specs/004-websocket-chat/contracts/chat-websocket.md](../../004-websocket-chat/contracts/chat-websocket.md).
> `text/event-stream` is still not offered: a `POST` that accepts only it keeps getting `406`.

A future version will answer with `text/event-stream` **only** when the request's `Accept` prefers it. Events will
reuse these payloads: `delta` `{"text": "…"}`, `done` `{"finish": "…", "correlation_id": "…"}`, `error`
`{"error": {...}, "correlation_id": "…"}`. Clients that accept JSON will keep receiving the JSON reply above.

## `GET /healthz` (in-cluster only)

| Process state | Status | Body |
|---|---|---|
| serving | `200` | `{"status":"ok"}` |
| draining after SIGTERM | `503` | `{"status":"unavailable"}` |
| verifying credentials (before the listener opens) | connection refused | — |

Also answers `HEAD`. Never calls the model provider or the MCP server. Not logged.
