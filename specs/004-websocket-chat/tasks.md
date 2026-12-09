# Tasks: WebSocket Chat for the Web Client

**Input**: Design documents from `/specs/004-websocket-chat/`

**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/chat-websocket.md,
contracts/deployment-handoff.md, quickstart.md

**Tests**: REQUIRED. Constitution Principle VI is test-first: each story's tests are written first and must fail
before its implementation. Tests never call a real provider or MCP server; they use `tests/fakes.py` and
`tests/contract/mcp_stub.py`.

**Organization**: by user story from spec.md. Spec US2 (only signed-in people hold a connection) comes before US1
(chat over a live connection) because every chat runs after authentication. Both are P1 and together form the MVP.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: can run in parallel (different files, no dependency on an unfinished task)
- **[Story]**: US1–US4 from spec.md
- Paths are relative to the repository root

---

## Phase 1: Setup

**Purpose**: branch, dependency, test helpers

- [X] T001 Confirm the working branch is `004-websocket-chat` (created from `origin/main`) and commit the design docs in `specs/004-websocket-chat/` (spec, plan, research, data-model, contracts/, quickstart, checklists/, tasks) as the branch's first commit
- [X] T002 Add `wsproto` to `[project].dependencies` in `pyproject.toml` (lower bound = the version `uv lock` resolves), run `uv lock`, confirm `uv run pip-audit` reports nothing and `uv tree` shows no new transitive packages beyond `wsproto`'s own (`h11` is already present) (research R1)
- [X] T003 [P] Create `tests/web/ws_support.py`: helpers for Starlette `TestClient.websocket_connect("/api/chat", headers={"origin": ...})`; `auth(ws, token)`, `chat(ws, id, message, history=())`, `collect_reply(ws, id) -> list[dict]` (reads events until a `done` or `error` with that `id`), `expect_close(ws, code)`; a fixture that mints tokens with the test RSA key from `tests/web/conftest.py` (configurable `sub`, `exp`)

---

## Phase 2: Foundational (blocking)

**Purpose**: settings, error codes, streaming port, engine sink, frame models, WebSocket route and server config.
All stories depend on this phase.

**⚠️ CRITICAL**: no user story work starts before this phase is done.

### Tests first

- [X] T004 [P] Extend `tests/unit/test_config.py` for data-model.md §6, quoting the rules: `AGENT_WS_ALLOWED_ORIGINS` "comma-separated `https://host[:port]` origins (`http://` allowed only for `localhost`/`127.0.0.1`); empty refuses every browser", default `https://www.entrepataseturnos.com` (cases: `http://evil.example` invalid, `https://a.example/path` invalid, `https://a.example, https://b.example:8443` → two origins, trailing `/` invalid); `AGENT_WS_AUTH_TIMEOUT_SECONDS` 1–60 = 10; `AGENT_WS_IDLE_TIMEOUT_SECONDS` 60–3600 = 900; `AGENT_WS_PING_INTERVAL_SECONDS` 5–60 = 30; `AGENT_WS_MAX_CONNECTIONS` 1–1024 = 64; `AGENT_WS_MESSAGES_PER_MINUTE` 1–120 = 30; errors name variables, never values
- [X] T005 [P] Create `tests/unit/test_ws_frames.py` for data-model.md §1–2: `auth.token` "≤ 8192 chars of `[A-Za-z0-9_-]` and two dots"; `chat.id` "1–64 chars `[A-Za-z0-9_-]`"; `chat.message` / `chat.history` follow the 003 `ChatRequest` limits (`max_message_chars`, `max_history_turns`, roles `user`/`assistant` only); `stop.id` same rule as `chat.id`; unknown `type`, unknown fields, missing `type`, non-object JSON → validation error; events serialize exactly as contracts/chat-websocket.md (`ready{expires_at}`, `ack{id,correlation_id}`, `activity{id,kind,label}`, `delta{id,text}` with non-empty text, `done{id,correlation_id,finish ∈ complete|limit|cancelled}`, `error{id?,correlation_id?,error{code,message},retry_after?}` omitting absent optional keys)
- [X] T006 [P] Create `tests/contract/test_adapters_stream.py` with scrubbed recorded stream fixtures in `tests/contract/fixtures/` (OpenAI Chat Completions chunks with `include_usage`; Anthropic Messages SSE events): for both adapters `stream()` yields `TextDelta`s whose joined text equals the final `ModelTurn.text`, then exactly one `ModelTurn` last (tool calls assembled from argument chunks per `index` / `input_json_delta` per block; invalid JSON arguments → `arguments is None`; `stop`; `usage`); a text-then-tool-call turn yields its text deltas and a final turn with both text and calls; 401 → `ProviderAuthError`; 429/5xx **before the first item** retried at most twice then `ProviderUnavailableError`; a network error **after** a delta → `ProviderUnavailableError` with no retry; the request carries nothing from `CallerIdentity`
- [X] T007 [P] Create `tests/unit/test_chat_sink.py` (fake provider with `stream()`, stub MCP): with a `ReplySink`, the deltas received joined == `ChatOutcome.text`, including text written before a tool call (research R3); `sink.activity(kind)` is called once before each **executed** tool call and never for refused, invalid or over-budget calls; the limit path's best-effort answer or `APOLOGY` arrives as deltas with `finish == "limit"`; without a sink, `provider.complete()` is used and the outcome equals 0.3.0's (existing `tests/web/test_chat_*.py` unchanged and green); cancelling the task mid-tool-call logs `audit.tool_call` with `outcome == "cancelled"` and mid-model-call `audit.model_call` with `outcome == "cancelled"`
- [X] T008 [P] Create `tests/unit/test_activity_kinds.py`: every name in `ENTREPATAS_MCP.allowed_tools` has an entry in `ACTIVITY_KINDS`; every kind ∈ `availability`, `bookings`, `pets`, `account`, `schedule`, `info`; an unknown name resolves to `lookup` with label "Consultando informações…"; labels are fixed pt-BR strings and contain no tool name (research R8)
- [X] T009 [P] Extend `tests/web/test_app_basics.py`: a WebSocket handshake to `/api/chat/x` is refused (HTTP 403); a handshake to `/api/chat` with an allowed `Origin` is accepted; with a missing `Origin` or `Origin: https://evil.example` it is refused with HTTP 403 and **no** `ws.opened` log line; `POST /api/chat` with `{}` and no token still → `401` as in 0.3.0; plain `GET /api/chat` (no upgrade) → `405` with `Allow: POST`

### Implementation

- [X] T010 [P] Add the six `AGENT_WS_*` settings to `src/entrepataseturnos_agent/config.py` (`ENV_NAMES` under a `# spec 004` comment; `Field` ranges and defaults exactly as T004; an origin validator that parses and normalizes the list into a `frozenset[str]`)
- [X] T011 [P] Add `token_expired` and `rate_limited` to `ErrorCode` in `src/entrepataseturnos_agent/web/errors.py` with generic messages ("Your sign-in expired. Refresh it to continue.", "Too many messages. Wait a moment.") and an `error_body(code, message=None) -> dict` helper reused by WebSocket error events (HTTP status mapping for the new codes: 401 / 429; they are never returned by `POST`)
- [X] T012 [P] Add `TextDelta(text: str)` (frozen dataclass) and `stream(self, system, exchange, tools, *, max_output_tokens, timeout) -> AsyncIterator[TextDelta | ModelTurn]` to the `LLMProvider` protocol in `src/entrepataseturnos_agent/llm/port.py` (docstring: deltas then exactly one final `ModelTurn`; raises the same `Provider*Error`s); add `stream()` to the scripted fake in `tests/fakes.py` (splits a scripted `ModelTurn.text` into deltas of configurable size, optional per-delta delay, optional failure after N deltas) and to the fake in `tests/contract/test_llm_port.py`
- [X] T013 Add `stream_with_retries(provider, open_stream, classify, *, max_retries, backoff_base, deadline, clock, sleep)` to `src/entrepataseturnos_agent/llm/_retry.py`: retries opening and reading the stream with the existing `Outcome` rules **only until the first item is yielded**; after that, any classified error raises `ProviderUnavailableError` (no retry); never sleeps past `deadline`; never chains SDK exceptions (`from None`)
- [X] T014 [P] Implement `stream()` in `src/entrepataseturnos_agent/llm/openai_adapter.py`: `chat.completions.create(**kwargs, stream=True, stream_options={"include_usage": True}, timeout=left)` via T013; yield `TextDelta` for each non-empty `delta.content`; assemble tool calls per `index` (id, name, concatenated `arguments`, then `_parse_arguments`); final `ModelTurn` with `_STOP` mapping and usage from the last chunk (research R2)
- [X] T015 [P] Implement `stream()` in `src/entrepataseturnos_agent/llm/anthropic_adapter.py`: `messages.create(**kwargs, stream=True, timeout=left)` via T013; `content_block_delta` `text_delta` → `TextDelta`; `input_json_delta` concatenated per `tool_use` block then parsed (invalid → `None`); usage from `message_start` + `message_delta`; stop reason mapped as in `complete()`
- [X] T016 [P] Add `ActivityKind` (Literal of the six kinds plus `lookup`), `ACTIVITY_LABELS` (pt-BR: availability "Consultando disponibilidade…", bookings "Consultando suas reservas…", pets "Consultando os pets…", account "Consultando sua conta…", schedule "Consultando a agenda do dia…", info "Consultando informações do hotel…", lookup "Consultando informações…") and `ACTIVITY_KINDS` (every allowlisted tool → kind; e.g. `stays_free_dates`/`stays_availability`/`baths_availability`/`stays_check_in_times`/`stays_check_out_times` → availability, `stays_list_mine`/`baths_list_mine`/`stays_get`/`baths_get` → bookings, `pets_*` → pets, `profile_me`/`accounts_*`/`roles_change_get` → account, `events_day`/`stays_list_all`/`baths_list_all` → schedule, `info_get` → info) and `activity_for(name) -> tuple[ActivityKind, str]` to `src/entrepataseturnos_agent/tools/registry.py`
- [X] T017 Add `ReplySink` (Protocol: `async def delta(self, text: str) -> None`, `async def activity(self, kind: str, label: str) -> None`) and an optional `sink: ReplySink | None = None` parameter to `ChatService.answer` in `src/entrepataseturnos_agent/chat/service.py`: with a sink, `_model_call` consumes `provider.stream()` (forwarding each `TextDelta` to `sink.delta` and accumulating the answer across turns, so `ChatOutcome.text` = all deltas joined), `_tool_call` calls `sink.activity(*activity_for(call.name))` just before `client.call_tool` (only for allowlisted, schema-valid, in-budget calls), `_last_answer` and the `APOLOGY` fallback are sent as deltas; without a sink, behaviour is byte-for-byte 0.3.0; `audit.model_call` / `audit.tool_call` record `outcome="cancelled"` on cancellation (catch `anyio.get_cancelled_exc_class()`, set outcome, re-raise) (depends on T012, T016)
- [X] T018 Create `src/entrepataseturnos_agent/web/ws.py` (part 1, frames): Pydantic frame models `AuthFrame`, `ChatFrame`, `StopFrame` (discriminated on `type`, `extra="forbid"`, limits from `ChatLimits`), `parse_client_frame(text, limits)`; event builders `ready`, `ack`, `activity`, `delta`, `done`, `error_event` producing exactly the JSON of data-model.md §2; close-code constants per contracts/chat-websocket.md "Close codes" (`1000`, `1003`, `1008`, `1009`, `1012`, `1013`, `4401`, `4408`)
- [X] T019 Create `ConnectionHub` and `ChatConnection` skeleton in `src/entrepataseturnos_agent/web/ws.py` (part 2): hub with `max_connections`, a set of live connections, `draining` flag; connection with `connection_id` (random hex), state `awaiting_auth|open|draining|closed`, an anyio task group running a **reader** task and a single **writer** task fed by a bounded memory object stream (size 64: backpressure), `send(event)` / `close(code, reason)`; log `ws.opened` and `ws.closed` (`connection_id`, `close_code`, `reason`, `duration_ms`, `messages`, `user` pseudonym or null) per data-model.md §7; binary frame → close `1003` (research R7)
- [X] T020 Wire the WebSocket in `src/entrepataseturnos_agent/web/app.py`: `WebSocketRoute(CHAT_PATH, ws_endpoint)` next to the `POST` route; the endpoint checks `Origin` against `AGENT_WS_ALLOWED_ORIGINS` **before** `accept` (refuse → `websocket.close()` before accept = HTTP 403, log `ws.refused` with `reason="origin"` only), then registers with the hub (over cap → accept, `error busy retry_after 5`, close `1013`; hub draining → accept, close `1012`); `AppDeps` gains the hub, WS settings and the shared reply semaphore (the existing `slots`, so both transports share `AGENT_MAX_CONCURRENT_CHATS`); `CorrelationMiddleware` keeps passing `websocket` scopes through untouched
- [X] T021 Configure uvicorn in `src/entrepataseturnos_agent/web/server.py`: `ws="wsproto"`, `ws_max_size=65536` (oversize → close `1009`), `ws_per_message_deflate=False` (research R1: no compression of tokens with attacker-influenced text), `ws_ping_interval` = `ws_ping_timeout` = `AGENT_WS_PING_INTERVAL_SECONDS`; pass settings from `src/entrepataseturnos_agent/lifecycle.py`; extend `tests/unit/test_lifecycle.py`: a real server on port 0 accepts a WebSocket handshake with an allowed origin, and a 70 KiB frame is closed with `1009`

**Checkpoint**: settings, error codes, streaming adapters, sink-aware engine, frame models and the WebSocket route
exist; T004–T009 pass; all 0.3.0 tests still pass.

---

## Phase 3: User Story 2 — Only signed-in people can hold a connection (Priority: P1) 🎯 MVP part 1

**Goal**: connections must authenticate in their first frame within 10 s; tokens are rechecked before each message
and can be refreshed for the same person only; nothing costs anything before `ready`.

**Independent Test**: open connections with no token, a malformed, expired, wrong-issuer or foreign-key token, a
`chat` before `auth`, and silence; each closes `4401` within the auth window with zero model or MCP calls. Refresh
for the same `sub` → new `ready`; for another `sub` → `4401`.

### Tests first

- [X] T022 [P] [US2] Create `tests/web/test_ws_auth.py` (fake provider + stub MCP so calls are observable): first frame `chat` / `stop` / invalid JSON / `auth` with malformed, expired (exp 61 s ago), wrong-issuer, foreign-key, `alg: none`, HS256-with-public-PEM, `aud`-carrying tokens → `error` `unauthorized` then close `4401`; the `error` body is identical for every reason; no frame for `AGENT_WS_AUTH_TIMEOUT_SECONDS` (set to 1 in the test) → close `4401`; a valid token in the query string (`/api/chat?token=…`) is ignored (still must `auth`); valid `auth` → `ready` with `expires_at` == token `exp`; zero `audit.*` lines for every rejected case; `ws.auth_rejected` has a `reason`, never the token
- [X] T023 [P] [US2] Create `tests/web/test_ws_token_refresh.py` (injected clock): after `ready`, a `chat` when `now > exp + 60` → `error` `token_expired` with that `id`, not run (zero `audit.*`), connection open; `auth` with a fresh token for the same `sub` → new `ready`, and the next `chat`'s tool call carries the **new** token in `_meta["br.com.entrepataseturnos/api-token"]`; `auth` with a valid token for another `sub` → close `4401`, nothing run; `auth` with an invalid token after `ready` → close `4401`

### Implementation

- [X] T024 [US2] Implement the authentication phase in `ChatConnection` in `src/entrepataseturnos_agent/web/ws.py`: an auth timer of `AGENT_WS_AUTH_TIMEOUT_SECONDS`; the first frame must parse as `AuthFrame` and pass `JwtVerifier.verify(token)` (reuse `web/auth.py`; no `parse_bearer`, the frame carries the bare token) → state `open`, send `ready{expires_at}`, log `ws.authenticated` with the pseudonym; anything else → `error_event("unauthorized")` then close `4401`, log `ws.auth_rejected` with the `AuthError.reason` (or `not_auth_frame` / `timeout`); the token is kept only in the `CallerIdentity` (`SecretStr`) and dropped on close (FR-003, FR-004, FR-007)
- [X] T025 [US2] Implement refresh and expiry in `src/entrepataseturnos_agent/web/ws.py`: an `AuthFrame` while `open` → verify; same `subject` → replace `identity`, send `ready`; different subject or invalid → close `4401`; before running any `ChatFrame`, if `clock() > identity.expires_at + 60` → `error_event("token_expired", id=...)` and do not run (FR-005, FR-006)

**Checkpoint**: T022–T023 pass. Unauthenticated connections cost nothing.

---

## Phase 4: User Story 1 — A signed-in person chats with Patu over one live connection (Priority: P1) 🎯 MVP part 2

**Goal**: `chat` frames are answered with `ack` → `activity`* → `delta`* → one `done`/`error`, using the shared
engine, as the token's person, with follow-ups on the same connection.

**Independent Test**: authenticate as a test tutor, ask a question that needs `stays_free_dates`: `ack` within 1 s,
one `activity` `availability`, deltas whose join equals the scripted answer, `done` `complete` with the same
`correlation_id`; a follow-up with history uses it; audit lines share the per-message correlation ID.

### Tests first

- [X] T026 [P] [US1] Create `tests/web/test_ws_flow.py` (fake provider streaming in small deltas; stub MCP): event order per data-model.md §2 invariants; `ack` arrives before the provider is called; joined `delta.text` == the scripted final text, including the text of a text-then-tool turn; exactly one `activity` per executed tool, `kind == "availability"` for `stays_free_dates`, and no `activity` contains the tool name, arguments or result; `done.correlation_id` == `ack.correlation_id` == the `correlation_id` on that message's `audit.model_call` / `audit.tool_call` / `chat.completed` (`transport: "ws"`, `connection_id`) lines; two sequential messages on one connection get different correlation IDs; history reaches the provider in order; a tool result saying "not allowed" produces Patu text and the connection stays open; two connections with different tokens running at the same time → each tool call's `_meta` carries its own connection's token (Story 1 scenario 5)
- [X] T027 [P] [US1] Extend `tests/security/test_prompt_injection.py` to run its cases over the WebSocket too (malicious message, forged history claiming a confirmation or a tool result, tool results with instructions, a model induced to call `stays_cancel`): zero calls outside the allowlist reach the stub MCP and no `activity` event is sent for refused calls (SC-007)

### Implementation

- [X] T028 [US1] Implement message handling in `ChatConnection` in `src/entrepataseturnos_agent/web/ws.py`: a `ChatFrame` while `open` and no reply running → acquire the shared reply semaphore without waiting (full → `error_event("busy", id, retry_after=5)`), start a `RunningReply` task in its own cancel scope that sets a new correlation ID (`new_request_correlation_id()` inside the task), sends `ack`, runs `ChatService.answer(ChatRequest(message, history), identity, stats, sink=ConnectionSink(conn, id))`, then sends `done{finish}`; `ConnectionSink.delta/activity` put `delta`/`activity` events on the writer stream; log `chat.completed` with `transport="ws"`, `connection_id`, counters and the pseudonym; release the semaphore in `finally`
- [X] T029 [US1] Map reply failures to error events in `src/entrepataseturnos_agent/web/ws.py` (same mapping as `POST` in `web/app.py`): `TimeoutError` → `timeout`; `McpUnavailable` / `ProviderError` → `unavailable` with `retry_after: 30` (log `chat.dependency_failed` with `error_type` only); any other exception → `internal` (log `chat.crashed` without traceback text that could contain payloads); the connection stays open in every case; log `chat.failed` with `error_code`

**Checkpoint**: T026–T027 pass. **MVP complete**: a signed-in person chats live with streaming answers; strangers
cost nothing. Deployable as `0.4.0` behind the existing ingress.

---

## Phase 5: User Story 3 — Stop an answer; one answer at a time (Priority: P2)

**Goal**: `stop` cancels the running reply within 2 s; a second `chat` while busy gets `busy`; client close cancels
work.

**Independent Test**: start a multi-tool reply, send `stop` after the first `activity`: `done` `cancelled` within
2 s, no `audit.*` line starts after the stop, the next `chat` works; two back-to-back `chat`s → second gets `busy`.

### Tests first

- [X] T030 [P] [US3] Create `tests/web/test_ws_stop.py` (fake provider with per-delta delay; stub MCP tool with delay): `stop` after the first `activity` → `done{finish:"cancelled"}` within 2 s and no `audit.model_call` / `audit.tool_call` **starts** after the stop (the in-flight one logs `outcome: "cancelled"`); a new `chat` afterwards is answered normally; `stop` with an unknown or finished `id` → no event; a second `chat` while one runs → `error{code:"busy", id:<second>}` and the first still ends with `done`; closing the socket mid-reply → the reply task is cancelled (no further provider or MCP calls, `chat.cancelled` logged); the shared semaphore is released in every case (a later `POST /api/chat` is admitted)

### Implementation

- [X] T031 [US3] Implement in `src/entrepataseturnos_agent/web/ws.py`: `StopFrame` with the running reply's `id` → cancel its scope, then send `done{finish:"cancelled"}` (the deltas already sent stay); other ids ignored; a `ChatFrame` while a reply runs → `error_event("busy", id=<new id>)`, not run; reader exit (client close, network drop, protocol error) cancels the running reply before the task group ends; log `chat.cancelled` with `reason` ∈ `stop`, `disconnect` (FR-013, FR-014)

**Checkpoint**: T030 passes.

---

## Phase 6: User Story 4 — Outages, idle connections and releases are handled cleanly (Priority: P2)

**Goal**: dependency outages are per-message errors; abuse and idle limits hold; SIGTERM lets running replies
finish and tells the site to reconnect.

**Independent Test**: MCP stopped → `unavailable` event, socket open, `/healthz` 200; idle beyond the timeout → `4408`;
a vanished client is detected by keep-alive; SIGTERM mid-reply → reply finishes, close `1012`, exit 0.

### Tests first

- [X] T032 [P] [US4] Create `tests/web/test_ws_limits.py` (injected clock / small settings): `AGENT_WS_MESSAGES_PER_MINUTE=2` → the third `chat` within 60 s gets `error{code:"rate_limited", retry_after>0}` and is not run, and after the window it is accepted; 5 invalid frames in 60 s each get `error invalid_request` and the 6th closes `1008`; `AGENT_WS_IDLE_TIMEOUT_SECONDS` elapsed with no `chat` (pings and `auth` frames do not count) → close `4408`; `AGENT_WS_MAX_CONNECTIONS=1` → a second handshake is accepted, gets `error busy retry_after 5` and closes `1013`; MCP unreachable → `error{code:"unavailable", retry_after:30}` with the message `id`, connection still usable, `/healthz` `200`; reply exceeding `AGENT_REQUEST_DEADLINE_SECONDS` → `error{code:"timeout"}`, connection open
- [X] T033 [P] [US4] Create `tests/web/test_ws_drain.py` with a real `AgentServer` on port 0 (driven like `tests/unit/test_lifecycle.py`) and a WebSocket client: on `request_stop()`, `/healthz` → 503, new TCP connections are refused, an idle authenticated socket is closed `1012` at once, a socket with a running reply receives its remaining deltas and `done` and is **then** closed `1012`; a concurrent in-flight `POST /api/chat` also completes; with the drain budget shortened to 2 s, a reply still running is cancelled, gets `error timeout` (when the socket allows) and is closed `1012`; the process path exits `0` (research R6)
- [X] T034 [P] [US4] Create `tests/web/test_ws_keepalive.py` with a real server (`AGENT_WS_PING_INTERVAL_SECONDS=5`): an idle authenticated client that answers pings stays open past 3 intervals; a client that stops answering pongs (raw socket that never reads) is dropped within 2 intervals and its running reply is cancelled (FR-019)

### Implementation

- [X] T035 [US4] Implement limits in `src/entrepataseturnos_agent/web/ws.py`: sliding 60 s windows (`deque` with the injected clock) for chat frames (`AGENT_WS_MESSAGES_PER_MINUTE` → `rate_limited` with `retry_after` = seconds until the oldest leaves the window) and invalid frames (> 5 → close `1008`); an idle timer reset only by `ChatFrame`s → close `4408` (FR-018, FR-019, edge cases)
- [X] T036 [US4] Implement `ConnectionHub.drain(deadline)` in `src/entrepataseturnos_agent/web/ws.py`: set `draining`; close every connection without a running reply with `1012` ("restarting, reconnect"); mark the others so they close `1012` right after their final event and answer new `chat`s with `busy`; wait until the hub is empty or the deadline passes, then cancel the remaining replies (sending `error timeout` when possible) and close them `1012`
- [X] T037 [US4] Override the shutdown order in `src/entrepataseturnos_agent/web/server.py`: in `AgentServer.shutdown()`, before `super().shutdown()`, set `state.draining`, call `server.close()` on every listener (no new connections), `await hub.drain(start + GRACEFUL_SHUTDOWN_SECONDS)`, then call `super().shutdown()` with `config.timeout_graceful_shutdown` reduced to the time left (≥ 1 s); keep `on_stopping` and the existing signal handling; pass the hub from `src/entrepataseturnos_agent/lifecycle.py` (research R6, FR-021)

**Checkpoint**: T032–T034 pass. A release no longer cuts replies.

---

## Phase 7: Polish & cross-cutting

- [X] T038 [P] Extend `tests/security/test_log_redaction.py` to run a full WebSocket session (auth, refresh, a chat with distinctive message, history, tool arguments and results, a stop): captured logs contain none of them, no `eyJ`-prefixed string, no token, and every `ws.*` line has only the fields of data-model.md §7 (SC-006, FR-023)
- [X] T039 [P] Update `specs/001-docker-image/contracts/container-interface.md` to version `0.4.0`: the six `AGENT_WS_*` settings (data-model.md §6), the WebSocket on `/api/chat` (link `specs/004-websocket-chat/contracts/chat-websocket.md`), new log events `ws.opened`, `ws.refused`, `ws.authenticated`, `ws.auth_rejected`, `ws.closed`, `chat.cancelled`, and the drain order (WebSockets first, shared 125 s)
- [X] T040 [P] Update `specs/003-api-chat-endpoint/contracts/chat-api.md` "Reserved: streaming" to point to `specs/004-websocket-chat/contracts/chat-websocket.md` (streaming is delivered over WebSocket; `text/event-stream` stays `406`), and mark 003 spec Follow-up TODO-1 as delivered by 004 in `specs/003-api-chat-endpoint/spec.md`
- [X] T041 [P] Update `.env.example` (the six `AGENT_WS_*` settings, commented, with defaults), `docs/docker.md` (settings table; `AGENT_WS_ALLOWED_ORIGINS` for local development, e.g. `http://localhost:3000`) and `README.md` (the live chat, link to `contracts/chat-websocket.md`)
- [ ] T042 Update `tests/container/test_image_runtime.py`: the hardened image accepts a WebSocket handshake on 8000 with an allowed `Origin`, closes `4401` after `{"type":"auth","token":"invalid"}`, refuses `Origin: https://evil.example` with 403; idle SIGTERM with one open authenticated socket exits `0` within 10 s after closing it `1012`
  - *Status 2026-12-08: test written (`test_chat_websocket_in_the_hardened_image`), **not run yet**: the Docker daemon was not running.*
- [X] T043 Bump the version to `0.4.0` in `pyproject.toml` and refresh `uv.lock` (`uv lock`)
- [ ] T044 Run all gates locally: `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy src tests`, `uv run bandit -c pyproject.toml -r src`, `uv run pip-audit`, `uv run pytest`, `pre-commit run --all-files` (gitleaks), and `make verify-image` with Docker running; fix every finding
  - *Status 2026-12-08: ruff, ruff format, mypy (strict), bandit, pip-audit, pytest (420 passed) and pre-commit/gitleaks all pass; **`make verify-image` still to run** (needs Docker).*
- [ ] T045 Walk through `specs/004-websocket-chat/quickstart.md` sections 1–4 locally and record the observed results for the PR description
  - *Status 2026-12-08: walked through locally against the real process with decoy credentials: scenarios 1 (403), 2 (4401 after the auth window), 3 (4401), 10 (POST 401) as expected, no tokens in logs. Scenarios 4–9 need a real model and MCP server; they are covered only by the automated suites so far.*
- [X] T046 Open the pull request from `004-websocket-chat` to `main` with a security-review section stating how Principles I–VII are affected (first-frame auth, origin allowlist, no compression, per-connection limits, streaming in both adapters, new log events), the new `wsproto` dependency and its justification, and a link to `contracts/deployment-handoff.md`
  - *Status 2026-12-08: PR #6 opened.*
- [ ] T047 After merge: hand off to the deploy repo per `specs/004-websocket-chat/contracts/deployment-handoff.md`: set `AGENT_WS_ALLOWED_ORIGINS` per overlay, pin the new image with `scripts/set-image.sh --name entrepataseturnos/agent`, optionally add the `agent-chat-ws` gate check; run `./scripts/validate.sh --live --overlay production --scope agent` (existing checks pass unchanged)

---

## Dependencies & execution order

### Phases

```text
Phase 1 Setup ──► Phase 2 Foundational ──► US2 (P1, auth) ──► US1 (P1, chat) ──┬──► US3 (P2, stop/busy)
                                                                                └──► US4 (P2, limits/drain)
                                                                   all stories ──► Phase 7 Polish
```

- **US2** needs only Foundational (the connection skeleton and the route).
- **US1** needs US2 (a `chat` runs only on an authenticated connection).
- **US3** and **US4** both build on US1's running-reply task. They are independent of each other but both edit
  `web/ws.py`: implement them one after another (their tests can be written in parallel).

### Within each phase

Tests first (they must fail) → types/frames → adapters → engine → connection logic → server wiring → checkpoint.

### Task-level dependencies worth noting

- T002 → T021 (uvicorn needs `wsproto`); T003 before the US test files
- T012 → T013 → T014 ∥ T015; T012 + T016 → T017
- T010 → T020 → T021; T011 + T018 → T019 → T020
- T019 → T024 → T025 → T028 → T029 → T031 → T035 → T036 → T037
- T017 → T028 (the connection calls the engine with a sink)
- T042 after T037; T043 before T044; T044 → T045 → T046 → T047

## Parallel opportunities

- **Setup**: T003 alongside T002
- **Foundational tests**: T004 ∥ T005 ∥ T006 ∥ T007 ∥ T008 ∥ T009
- **Foundational implementation**: T010 ∥ T011 ∥ T012 ∥ T016, then T014 ∥ T015 (after T013)
- **US2 tests**: T022 ∥ T023 · **US1 tests**: T026 ∥ T027
- **US3/US4 tests**: T030 ∥ T032 ∥ T033 ∥ T034 (all can be written once US1 is done)
- **Polish**: T038 ∥ T039 ∥ T040 ∥ T041

### Example: Foundational kickoff

```text
Parallel: T004 test_config.py | T005 test_ws_frames.py | T006 test_adapters_stream.py
          | T007 test_chat_sink.py | T008 test_activity_kinds.py | T009 test_app_basics.py
Then parallel: T010 config.py | T011 errors.py | T012 port.py + fakes | T016 registry.py
Then: T013 _retry.py → (T014 openai ∥ T015 anthropic) → T017 service.py
      T018 ws.py frames → T019 hub/connection → T020 app.py route → T021 server.py
```

## Implementation strategy

1. **MVP (Phases 1–4)**: Setup → Foundational → US2 → US1. Stop and validate with quickstart scenarios 1–5 and
   10. That is enough for the site to start building its live chat against `0.4.0`.
2. **US3**: stop and busy. Small and self-contained in `web/ws.py`.
3. **US4**: limits, keep-alive, drain. Required before relying on the WebSocket in production releases (SC-005).
4. **Polish**: contracts and docs, container tests, gates, PR, deploy handoff.

Each checkpoint leaves `POST /api/chat` and the deploy gate unchanged and green.
