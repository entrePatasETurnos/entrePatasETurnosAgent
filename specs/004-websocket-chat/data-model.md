# Data Model: WebSocket Chat for the Web Client

**Feature**: `004-websocket-chat` · **Spec**: [spec.md](spec.md) · **Research**: [research.md](research.md)

Everything here lives in memory for at most one connection. Nothing is persisted. 003 types (`ChatRequest`,
`HistoryTurn`, `CallerIdentity`, `ChatStats`, `ChatOutcome`, the error shape) are reused unchanged unless stated.

## 1. Client frames (strict: unknown fields or types → `invalid_request`)

Every frame is a UTF-8 JSON text frame of at most 64 KiB, with a `type` discriminator.

| `type` | Fields | Rules |
|---|---|---|
| `auth` | `token: str` | Same syntax as the 003 bearer token (≤ 8192 chars of `[A-Za-z0-9_-]` and two dots). First frame: must arrive within the auth timeout. Later: refresh, same `sub` only. |
| `chat` | `id: str`, `message: str`, `history: list[HistoryTurn] = []` | `id`: 1–64 chars `[A-Za-z0-9_-]`, chosen by the client, unique among this connection's recent messages. `message`/`history`: exactly the 003 `ChatRequest` rules (`AGENT_MAX_MESSAGE_CHARS`, `AGENT_MAX_HISTORY_TURNS`, roles `user`/`assistant`). |
| `stop` | `id: str` | Refers to a `chat.id`. Unknown or finished → ignored. |

## 2. Server events

| `type` | Fields | When |
|---|---|---|
| `ready` | `expires_at: int` (token `exp`, Unix seconds) | After a valid first `auth` and after each accepted refresh. |
| `ack` | `id`, `correlation_id` | First event of a reply, within 1 s of the `chat` frame. |
| `activity` | `id`, `kind`, `label` | Before each executed tool call. `kind` ∈ `availability`, `bookings`, `pets`, `account`, `schedule`, `info`, `lookup`; `label` is the fixed pt-BR text. |
| `delta` | `id`, `text` | A piece of Patu's answer (non-empty). |
| `done` | `id`, `correlation_id`, `finish` | Final success event. `finish` ∈ `complete`, `limit`, `cancelled`. |
| `error` | `id?`, `correlation_id?`, `error: {code, message}`, `retry_after?: int` | Final event of a reply that failed, or the answer to a frame that was not run. `id`/`correlation_id` present when tied to a `chat`. |

Invariants per `chat.id`: either one `error` and nothing else (frame not run: invalid, busy, rate limited,
token expired), or `ack`, then any mix of `activity` and `delta`, then exactly one `done` or `error`. Joined `delta.text`
values = the answer.

### Error codes (003 set plus two)

`invalid_request`, `unauthorized`, `token_expired` (new), `busy`, `rate_limited` (new, with `retry_after`),
`unavailable` (with `retry_after: 30`), `timeout`, `internal`. Messages are the generic 003 texts.

## 3. ChatConnection (one per socket)

| Field | Type | Notes |
|---|---|---|
| `connection_id` | str (random hex) | Logs only; never sent to the model or MCP. |
| `state` | `awaiting_auth` → `open` → `draining` → `closed` | See §4. |
| `identity` | `CallerIdentity \| None` | Set by `auth`; replaced on refresh (same `subject`). Token held as `SecretStr`. |
| `running` | `RunningReply \| None` | At most one. |
| `recent_chat_times` | deque[float] | Sliding 60 s window for the message rate limit. |
| `recent_invalid_times` | deque[float] | More than 5 in 60 s → close `1008`. |
| `last_chat_at` | float | Idle timer basis (chat frames only). |
| `opened_at`, `messages` | float, int | For the `ws.closed` log line. |
| `outbox` | bounded memory stream of events | Single writer task sends to the socket. |

**RunningReply**: `id`, `correlation_id`, `cancel_scope`, `stats: ChatStats`, `started_at`.

## 4. Connection state machine

```text
             handshake (Origin ok, under cap)
                      │ accept
                      ▼
              ┌──────────────┐  bad/no auth, 10 s timeout   ┌────────┐
              │awaiting_auth │ ─────────────────────────────▶│ closed │ 4401
              └──────┬───────┘                               └────────┘
                 auth ok → ready
                      ▼
              ┌──────────────┐  refresh for other sub → 4401
              │     open     │  idle 15 min → 4408 · abuse → 1008
              │ (0..1 reply) │  frame > 64 KiB → 1009 · binary → 1003
              └──────┬───────┘  client close / vanished (60 s) → cancel reply
                SIGTERM
                      ▼
              ┌──────────────┐  no reply running → close 1012 at once
              │   draining   │  reply running → finish it, then close 1012
              └──────────────┘  drain budget (125 s) spent → cancel, close 1012
```

Rejected before `accept`: `Origin` missing or not allowed (HTTP 403), unknown path (403). Accepted then closed:
over `AGENT_WS_MAX_CONNECTIONS` (`busy` event, `1013`), process draining (`1012`).

## 5. Engine additions

- **`TextDelta(text: str)`**: a project-defined streaming item from the LLM port (`llm/port.py`).
- **`LLMProvider.stream(...) -> AsyncIterator[TextDelta | ModelTurn]`**: yields deltas and then exactly one final
  `ModelTurn`. Retries only before the first item.
- **`ReplySink` (Protocol)**: `async delta(text)`, `async activity(kind)`. Passed to
  `ChatService.answer(..., sink=...)`; `None` keeps the 0.3.0 behaviour for `POST`.
- **`ACTIVITY_KINDS: Mapping[str, ActivityKind]`** in `tools/registry.py`: every allowlisted tool → kind.

## 6. Settings (new; all optional with defaults)

| Variable | Default | Bounds |
|---|---|---|
| `AGENT_WS_ALLOWED_ORIGINS` | `https://www.entrepataseturnos.com` | comma-separated `https://host[:port]` origins (`http://` allowed only for `localhost`/`127.0.0.1`); empty refuses every browser |
| `AGENT_WS_AUTH_TIMEOUT_SECONDS` | `10` | 1–60 |
| `AGENT_WS_IDLE_TIMEOUT_SECONDS` | `900` | 60–3600 |
| `AGENT_WS_PING_INTERVAL_SECONDS` | `30` | 5–60 (also the pong timeout; must stay below the ingress's 130 s) |
| `AGENT_WS_MAX_CONNECTIONS` | `64` | 1–1024 |
| `AGENT_WS_MESSAGES_PER_MINUTE` | `30` | 1–120 |

Replies from both transports share `AGENT_MAX_CONCURRENT_CHATS` and `AGENT_REQUEST_DEADLINE_SECONDS`.

## 7. Log records (no text, tokens, arguments or results)

- `ws.opened`: `connection_id`, `origin_allowed`.
- `ws.authenticated` / `ws.auth_rejected`: `connection_id`, `user` (pseudonym) or `reason`.
- `ws.closed`: `connection_id`, `close_code`, `reason`, `duration_ms`, `messages`, `user`.
- Per message: `chat.completed` / `chat.failed` / `chat.cancelled` with `transport: "ws"`, `connection_id`,
  `correlation_id`, counters as in 003; `audit.model_call` / `audit.tool_call` as in 003 (outcome `cancelled` when
  stopped).
