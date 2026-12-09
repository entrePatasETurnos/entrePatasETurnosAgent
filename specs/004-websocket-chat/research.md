# Research: WebSocket Chat for the Web Client

**Feature**: `004-websocket-chat` · **Date**: 2026-12-08 · **Spec**: [spec.md](spec.md)

Starting point: agent `0.3.0` (spec 003). Starlette `1.10` routes, served by uvicorn `0.56` with `http="h11"`;
`ChatService.answer()` runs the model ⇄ read-only-tool loop; the LLM port has only a non-streaming `complete()`.

## R1 — WebSocket server implementation

- **Decision**: Add the `wsproto` package and run uvicorn with `ws="wsproto"`, `ws_max_size=65536`,
  `ws_per_message_deflate=False`, `ws_ping_interval=30`, `ws_ping_timeout=30`. Starlette's `WebSocketRoute` serves
  `/api/chat` next to the existing `Route(..., methods=["POST"])`. Starlette matches HTTP and WebSocket requests
  separately, so the two routes do not conflict.
- **Rationale**: No WebSocket backend is installed today (`uv.lock` has neither `websockets` nor `wsproto`).
  Without one, uvicorn refuses upgrades. `wsproto` is the sans-IO companion of `h11`, which is already in use, and is
  maintained by python-hyper. It is small, has no compiled code and no further dependencies. uvicorn's wsproto
  protocol enforces the frame size limit (closing with `1009`), answers pings, and sends keep-alive pings whose missing
  pongs close the connection. That gives FR-019's 60-second detection of a vanished client (30 s interval + 30 s
  timeout) and keeps traffic flowing under the ingress's 130-second read timeout.
- **Compression off**: per-message deflate would compress the person's token, attacker-influenced text (tool results
  echoed by the model) and Patu's answer in one shared compression context. That is the CRIME/BREACH pattern. Chat
  frames are small, so compression buys nothing.
- **Alternatives considered**: `websockets` (uvicorn's default, larger, a second protocol stack next to h11). Its
  behaviour is equivalent for this use, so the smaller dependency wins. An event stream (`text/event-stream`, 003's
  original TODO-1) was rejected because the user asked for a WebSocket, and the site needs client → server frames
  (stop, token refresh) on the same channel.

## R2 — Streaming model output through the provider port (constitution V)

- **Decision**: Add to `LLMProvider` an async generator,
  `stream(system, exchange, tools, *, max_output_tokens, timeout) -> AsyncIterator[TextDelta | ModelTurn]`. It yields
  `TextDelta(text)` items as the model writes, then exactly one final `ModelTurn` (full text, tool calls, stop reason,
  usage). OpenAI adapter: `chat.completions.create(stream=True, stream_options={"include_usage": True})`, with tool
  call arguments assembled from chunks per `index`. Anthropic adapter: `messages.create(stream=True)`, with text
  from `content_block_delta/text_delta` and tool input from `input_json_delta`, joined per block.
  `complete()` stays as is.
- **Retries**: the bounded backoff of `_retry.call_with_retries` applies **only until the first item is yielded**.
  After a delta has reached the person, a failure cannot be retried invisibly; it raises `ProviderUnavailableError`,
  which becomes an `unavailable` error event.
- **Rationale**: SDKs stay inside the adapters. The engine sees one project-defined event type, as the constitution
  requires for streaming. Keeping `complete()` means `POST /api/chat` does not change at all.
- **Alternatives considered**: replacing `complete()` with `stream()` for both transports (one code path, but it
  changes the POST path's provider calls and the 003 contract tests for no user benefit); faking streaming by
  splitting a finished answer (does not meet SC-001's "first words within 5 s").

## R3 — One engine, two transports

- **Decision**: `ChatService.answer(request, identity, stats, sink=None)`. With no sink (POST), behaviour is exactly
  0.3.0. With a `ReplySink` (WebSocket), model calls use `provider.stream()`, each `TextDelta` goes to
  `sink.delta(text)`, and before each executed tool call the engine calls `sink.activity(kind)`. The allowlist,
  schema checks, budgets, deadline, audit records and the shared `AGENT_MAX_CONCURRENT_CHATS` semaphore are the same.
- **Answer text in streaming mode**: a model turn can write text and then ask for tools ("Vou verificar…").
  That text has already been shown, so it stays part of the answer. The streamed answer is the concatenation of every
  delta sent (FR-010), and `ChatOutcome.text` in streaming mode equals that concatenation. The limit apology and the
  last best-effort answer are sent as deltas too.
- **Rationale**: FR-024 requires the same rules for both transports; a single loop makes that true by construction.
- **Alternatives considered**: a separate WebSocket engine (duplicated security logic); buffering a tool-calling
  turn's text and dropping it (hides progress and adds a "retract" event to the protocol).

## R4 — Authentication on a browser WebSocket

- **Decision**: The token travels in the first client frame, `{"type":"auth","token":"…"}`, which must arrive within
  `AGENT_WS_AUTH_TIMEOUT_SECONDS` (10). It is verified by the existing `JwtVerifier` (RS256, issuer, 60 s leeway,
  `sub`, no `aud`). The same frame type, sent later, refreshes the token and is accepted only for the same `sub`. Before
  each chat message the agent checks `identity.expires_at + 60 > now`. A token in the query string is never read.
- **Rationale**: Browsers cannot set `Authorization` on a WebSocket handshake. Query-string tokens land in ingress
  access logs and browser history. The `Sec-WebSocket-Protocol` header trick works, but it puts a credential in a
  header proxies treat as non-secret and couples auth to subprotocol negotiation. First-frame auth also keeps the 003
  rule "no cost before authentication": no model or MCP call can start before `ready`.
- **Alternatives considered**: a short-lived one-time ticket from the API (needs an API change and a shared store);
  cookie auth (the site uses Bearer tokens, and cookies would bring CSRF and cross-site WebSocket hijacking).

## R5 — Origin check (cross-site WebSocket hijacking)

- **Decision**: Before accepting, the agent compares the handshake's `Origin` exactly (scheme, host, port) with
  `AGENT_WS_ALLOWED_ORIGINS` (comma-separated, default `https://www.entrepataseturnos.com`). A missing or unlisted
  `Origin` gets `websocket.close` before `accept`, which uvicorn answers as HTTP `403`. Test clients send an
  `Origin` header.
- **Rationale**: Browsers do not apply CORS to WebSockets, and ingress-nginx's CORS annotations only add headers and
  answer preflights. They do not refuse a cross-origin upgrade. Since the token is not ambient, the residual risk is
  low. Deny-by-default (constitution I) still calls for the check, and it costs almost nothing. This is the one edge-like
  check the agent performs. TLS, rate limits and the HTTP body limit stay at the ingress.
- **Alternatives considered**: an ingress rule (`configuration-snippet` with `$http_origin`). Snippets are often
  disabled in ingress-nginx for security, and the rule would live in another repo, away from its tests.

## R6 — Graceful drain with open WebSockets

- **Finding**: uvicorn's `Server.shutdown()` calls `connection.shutdown()` on every connection. For a WebSocket that
  immediately sends close `1012` and cancels the app's receive side, which would cut every reply in progress and
  break FR-021 and SC-005.
- **Decision**: `AgentServer.shutdown()` runs an app-level drain **before** delegating to uvicorn:
  1. set `draining` (`/healthz` → 503) and close the listening sockets, so no new connection is accepted;
  2. `hub.begin_drain()`: idle connections get close `1012` ("restarting, reconnect") at once. Connections with a
     reply running get no new messages (`busy`); each closes with `1012` right after its final event;
  3. wait until the hub is empty or 125 s have passed, then close any rest with `1012` (their replies are cancelled
     and end with a `timeout` error event first when possible);
  4. call uvicorn's `shutdown()` with the remaining part of the 125 s for in-flight `POST` requests. These kept
     running during steps 1–3, because nothing touched HTTP connections.
- **Rationale**: Keeps the 125 s + 5 s preStop budget of the deploy repo (`terminationGracePeriodSeconds: 135`), with
  one drain budget shared by both transports.

## R7 — Connection runtime structure

- **Decision**: One `ChatConnection` per socket, running inside an anyio task group with three tasks:
  - **reader**: receives frames, parses them with strict Pydantic models, applies the per-connection rules;
  - **writer**: the only task that calls `websocket.send_text`. It drains a bounded memory stream of events, so a
    slow client applies backpressure to the reply instead of growing memory;
  - **idle/auth timer**.
  
  A running reply is a fourth task in its own cancel scope. `stop`, disconnect, deadline and drain all cancel that
  scope. The per-message correlation ID is set inside the reply task, so every log and audit line carries it (the
  ContextVar is task-local).
- **Rate and abuse limits**: a sliding 60 s window of chat frames (`AGENT_WS_MESSAGES_PER_MINUTE`, 30) answers excess
  with `rate_limited` plus `retry_after`. More than 5 invalid frames in 60 s closes with `1008`. `AGENT_WS_MAX_CONNECTIONS`
  (64) caps open sockets: an over-cap handshake is accepted, sent `busy`, and closed with `1013`, so the browser can
  tell "busy" from "refused".
- **Idle**: `AGENT_WS_IDLE_TIMEOUT_SECONDS` (900) counts only chat frames. Pings and auth frames do not reset it.

## R8 — Tool activity labels

- **Decision**: A version-controlled map in `tools/registry.py`, from allowed tool name to an activity kind:
  `availability`, `bookings`, `pets`, `account`, `schedule`, `info`. Each kind has a fixed pt-BR label, e.g.
  `availability` → "Consultando disponibilidade…". An unmapped tool is reported as `lookup` ("Consultando
  informações…"). A unit test requires every allowlisted tool to be mapped.
- **Rationale**: FR-011 forbids tool arguments, results and revealing internal names. A fixed vocabulary also gives
  the site stable keys to localize or icon.

## R9 — Close codes and error codes

- **Decision**: Errors about one message are `error` events using the 003 error shape, with new codes `token_expired`
  and `rate_limited`, and the connection stays open. Errors about the connection close it with a code the site can map
  to an action:
  `4401` unauthorized / auth timeout / different person (sign in again), `1008` protocol abuse, `1009` frame too large,
  `1003` binary frame, `1013` busy (retry later), `4408` idle (reconnect on the next user action), `1012` restart
  (reconnect now), `1000` normal.
- **Rationale**: Codes `4000–4999` are reserved for applications (RFC 6455 §7.4.2). `4401` and `4408` mirror the
  HTTP statuses the site already handles for `POST`.

## R10 — Ingress compatibility (deploy repo)

- **Finding**: ingress-nginx proxies WebSocket upgrades with no extra annotation. `proxy-read-timeout`/`send-timeout`
  `130` apply between frames, and the 30 s pings keep idle sockets alive. `limit-rpm 30` counts handshakes and
  `limit-connections 4` counts open sockets per client, both acceptable. `cors-allow-methods` only affects preflights,
  which WebSockets do not send. `proxy-body-size` does not apply to frames, which is why the agent enforces the
  64 KiB frame cap itself (R1).
- **Decision**: No ingress change is required. The deploy repo must set `AGENT_WS_ALLOWED_ORIGINS` per environment
  (staging's www origin), and may add a WebSocket gate check. See
  [contracts/deployment-handoff.md](contracts/deployment-handoff.md).
