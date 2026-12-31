# Contract: WebSocket `/api/chat`

**Producer**: this repository (agent image `0.4.0`+) · **Consumers**: the Entre Patas e Turnos site, through
ingress-nginx at `wss://api.entrepataseturnos.com/api/chat`.

`POST /api/chat` and `GET|HEAD /healthz` are unchanged: see
[003 chat-api.md](../../003-api-chat-endpoint/contracts/chat-api.md). Its "Reserved: streaming" section is fulfilled by
this WebSocket instead of `text/event-stream`. A `POST` that accepts only `text/event-stream` still gets `406`.

## Handshake

- `GET /api/chat` with `Upgrade: websocket`. No subprotocol, no extensions: per-message compression is declined.
- `Origin` must equal one of `AGENT_WS_ALLOWED_ORIGINS` (exact scheme, host, port). A missing or unlisted origin is
  refused with HTTP `403`. A handshake on any other path is refused with HTTP `403`.
- **Never** put the token in the URL; it is ignored.
- Over capacity: accepted, then `error` `busy` (`retry_after: 5`) and close `1013`. Process draining: close `1012`.

## Frames

Text frames only, each one JSON object of at most 64 KiB. Fields and rules: [data-model.md §1–2](../data-model.md).

### Typical exchange

```jsonc
// client → server, within 10 s of opening
{"type": "auth", "token": "<API access token>"}
// server → client
{"type": "ready", "expires_at": 1796745600}

// client → server
{"type": "chat", "id": "m1", "message": "Quais datas estão livres para hospedagem em janeiro?",
 "history": [{"role": "user", "text": "Oi!"}, {"role": "assistant", "text": "Olá! Sou o Patu."}]}
// server → client
{"type": "ack", "id": "m1", "correlation_id": "4f1c2a9d0b8e4f6a9c3d2e1f0a9b8c7d"}
{"type": "activity", "id": "m1", "kind": "availability", "label": "Consultando disponibilidade…"}
{"type": "delta", "id": "m1", "text": "Em janeiro há vagas "}
{"type": "delta", "id": "m1", "text": "de 6 a 12 e de 20 a 27…"}
{"type": "done", "id": "m1", "correlation_id": "4f1c2a9d0b8e4f6a9c3d2e1f0a9b8c7d", "finish": "complete"}
```

The client appends `{"role":"user","text":<message>}` and `{"role":"assistant","text":<joined deltas>}` to its history
and sends that history with the next `chat`.

### Session (optional)

`chat` accepts `"session_id"`: 1–64 characters of `A–Z a–z 0–9 _ -`, for example a UUID. Create one per conversation
and send the same one with each of its messages, also after a reconnect. The agent then remembers a small state between
messages (the chosen dog and the last text), in memory only: it is lost on a restart, so keep sending `history`.
Without `session_id`, the agent keeps nothing. A session belongs to the token's person; the ID never identifies them.
Agents older than this field answer `invalid_request` to it, so deploy the agent before the client.

### Stop

`{"type": "stop", "id": "m1"}` → within 2 s, `{"type":"done","id":"m1",...,"finish":"cancelled"}`. The deltas already
sent are the partial answer, and the client decides whether to keep it in history.

### Token refresh

Send `{"type":"auth","token":"<new token>"}` at any time, typically shortly before `expires_at`. Same person → a new
`ready`. Different person or invalid token → close `4401`. A `chat` sent after `exp + 60 s` without a refresh gets
`error` `token_expired` and is not run.

## Rules

| Rule | Value | Outcome when broken |
|---|---|---|
| First frame is `auth` | within `AGENT_WS_AUTH_TIMEOUT_SECONDS` (10 s) | `error` `unauthorized`, close `4401` |
| One reply at a time | — | `error` `busy` for the new `chat` (not run) |
| Message rate | `AGENT_WS_MESSAGES_PER_MINUTE` (30) per connection | `error` `rate_limited`, `retry_after` |
| Invalid frames | ≤ 5 per 60 s | each: `error` `invalid_request`; the 6th: close `1008` |
| Frame size | ≤ 64 KiB | close `1009` |
| Binary frames | not allowed | close `1003` |
| Idle | `AGENT_WS_IDLE_TIMEOUT_SECONDS` (900 s) without a `chat` | close `4408` |
| Reply deadline | `AGENT_REQUEST_DEADLINE_SECONDS` (110 s) | `error` `timeout` |
| Keep-alive | server pings every 30 s; no pong in 30 s | connection dropped, reply cancelled |

## Errors (events; the connection stays open)

`error.code` ∈ `invalid_request`, `token_expired`, `busy`, `rate_limited`, `unavailable` (`retry_after: 30`),
`timeout`, `internal`. Same `{code, message}` shape and generic messages as 003. They never contain stack traces,
paths, tokens or system instructions.

## Close codes

| Code | Meaning | What the site should do |
|---|---|---|
| `1000` | normal close | nothing |
| `1003` | binary frame | fix the client |
| `1008` | protocol abuse (repeated invalid frames) | fix the client |
| `1009` | frame too large | fix the client |
| `1012` | agent restarting (release) | reconnect now (with backoff and jitter) |
| `1013` | agent busy | reconnect after `retry_after` |
| `4401` | not authenticated, auth timeout, or a different person's token | get a fresh sign-in token, reconnect |
| `4408` | idle too long | reconnect on the person's next action |

## Behaviour guarantees

- Tools run as the token's person; only read-only tools exist (unchanged from 003).
- `activity` never reveals tool arguments, results or internal names; the joined `delta`s are Patu's answer, and
  text written before a tool call is part of it.
- `stop`, client close or a vanished client stops all model and tool work for the reply.
- During a release, a running reply finishes (up to 125 s) before the connection is closed with `1012`.
