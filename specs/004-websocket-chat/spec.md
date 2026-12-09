# Feature Specification: WebSocket Chat for the Web Client

**Feature Branch**: `004-websocket-chat`

**Created**: 2026-12-08

**Status**: Draft

**Input**: User description: "make my /api/chat be websocket for my webclient"

## Context

Feature 003 gave the agent its one public conversation, `POST /api/chat`: a signed-in person sends a message and,
up to 120 seconds later, receives Patu's whole answer as one JSON body. It deliberately deferred progressive replies
(003 Follow-up TODO-1) and kept the reply shape forward-compatible with them.

The web client (the Entre Patas e Turnos site) wants a live conversation instead: one connection that stays open while
the person chats, Patu's answer appearing as it is written, a visible "looking it up…" while tools run, and the ability
to stop an answer midway. A WebSocket on the same address, `/api/chat`, gives the site all of that over the single
route the ingress already sends to the agent.

This feature fulfils 003's TODO-1 through a WebSocket rather than an event stream, and keeps every security property of
003: the person's own token for tools, read-only tools only, no conversation stored by the agent, hard time and cost
limits, and sanitized errors.

## Clarifications

### Session 2026-12-08

- Q: Does `POST /api/chat` stay alongside the WebSocket? → A: Yes. `POST /api/chat` keeps working unchanged (003
  contract, release gate unchanged); the WebSocket is added on the same path, and both use the same chat engine,
  limits and security rules.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - A signed-in person chats with Patu over one live connection (Priority: P1)

A tutor opens the chat on the site. The site opens a connection to `/api/chat` and proves who the tutor is with their
sign-in token. The tutor asks "Quais datas estão livres para hospedagem em janeiro?", sees that Patu is looking it up,
then sees the answer appear progressively, and can keep asking follow-ups ("e em fevereiro?") on the same connection.

**Why this priority**: This is the feature: a live chat in the site. On its own it is the MVP.

**Independent Test**: With a valid token for a test tutor and the MCP server reachable, open a connection, authenticate,
send a question that needs a read-only tool. The client receives a "working" notice, then pieces of text, then a single
"done" with the same correlation ID; the pieces joined equal the full answer; a follow-up on the same connection uses the
earlier turns; the audit log shows the model and tool calls under that correlation ID, made as that tutor.

**Acceptance Scenarios**:

1. **Given** a valid token, **When** the client opens a connection and authenticates, **Then** the agent confirms the
   connection is ready for messages.
2. **Given** a ready connection, **When** the client sends a message, **Then** the agent sends, in order: an
   acknowledgement carrying the message's correlation ID, zero or more tool-activity notices (which tool kind is
   running, never its arguments or results), one or more text pieces, and exactly one final "done" or "error" event.
3. **Given** a reply has finished, **When** the client sends another message with the earlier turns, **Then** Patu's
   answer uses that context.
4. **Given** a tool answers that the person is not allowed or not signed in, **When** Patu replies, **Then** it says so
   in the text (as in 003) and the connection stays open.
5. **Given** two people chatting at the same time on separate connections, **When** both are answered, **Then** each
   answer is based only on that person's own data.

---

### User Story 2 - Only signed-in people can hold a connection (Priority: P1)

Anyone can try to open a connection. A connection that does not prove a valid sign-in quickly is closed without costing
anything: no model call, no tool call. A token that expires while the connection is open stops being honoured until the
site presents a fresh one for the same person.

**Why this priority**: It is the security boundary; a long-lived connection must not outlive the person's sign-in or
switch to another person.

**Independent Test**: Open connections that send no token, a malformed token, an expired one, one from the wrong issuer,
one signed by an unrelated key, and one that sends a chat message before authenticating; also open one that never sends
anything. Each is closed with an "unauthorized" (or "authentication timeout") reason, the logs show zero model or MCP
calls, and no connection stays open longer than the authentication window.

**Acceptance Scenarios**:

1. **Given** a new connection, **When** the first thing the client sends is not a valid authentication, **Then** the agent
   sends an "unauthorized" error and closes the connection, before any model or MCP call.
2. **Given** a new connection, **When** the client sends nothing for 10 seconds, **Then** the agent closes it.
3. **Given** an authenticated connection whose token has expired (beyond the 60-second leeway), **When** the client sends
   a message, **Then** the agent answers with a "token expired" error without running the message, and the connection
   stays open for a fresh token.
4. **Given** an authenticated connection, **When** the client presents a fresh valid token for the same person, **Then**
   the agent uses it for the following messages' tool calls.
5. **Given** an authenticated connection, **When** the client presents a valid token for a different person, **Then**
   the agent closes the connection; nothing is run as either person.
6. **Given** a connection opening from a web origin that is not on the agent's allowed list, **When** it arrives,
   **Then** it is refused before authentication.

---

### User Story 3 - The person can stop an answer, and only one answer runs at a time (Priority: P2)

The tutor realises they asked the wrong thing and presses "stop". Patu stops working on it right away and the tutor can
ask something else. If the site sends a new message while an answer is still being written, it is told to wait or stop
the current one first.

**Why this priority**: Live answers invite interruption; without cancellation the agent keeps spending model and tool
budget on answers nobody will read.

**Independent Test**: Send a question that triggers several tool calls, send "stop" after the first tool notice: the
client receives one final event marked "cancelled", the audit log shows no model or tool call started after the stop,
and a new message on the same connection is answered normally. Send two messages back-to-back: the second gets a "busy"
error and the first completes.

**Acceptance Scenarios**:

1. **Given** a reply in progress, **When** the client sends "stop" for it, **Then** the agent stops all model and tool
   work for that reply within 2 seconds and sends a final event marked "cancelled".
2. **Given** a reply in progress, **When** the client sends another message, **Then** the agent answers that message with
   a "busy" error and keeps working on the first.
3. **Given** a reply in progress, **When** the client closes the connection, **Then** the agent stops all work for it.

---

### User Story 4 - Outages, idle connections and releases are handled cleanly (Priority: P2)

When the model provider or the MCP server is down, the person gets a clear "try again later" event quickly and the
connection survives for a retry. Idle connections are kept alive through the proxy but not forever. When the agent is
restarted for a release, answers in progress finish first and the site is told to reconnect.

**Why this priority**: The service runs a single replica; every rollout and dependency outage is visible to users, and a
WebSocket that silently dies leaves the chat looking frozen.

**Independent Test**: Stop the MCP server and send a message that needs a tool: an "unavailable" error event arrives
within the time limits and the connection stays usable. Leave a connection idle for 3 minutes: it is still open. Send a
long question and stop the pod mid-reply: the reply completes, the connection is then closed with a "server restarting,
reconnect" reason, and the process exits `0`.

**Acceptance Scenarios**:

1. **Given** the model provider or MCP server is unavailable, **When** a message needs it, **Then** the client receives an
   "unavailable" error event with a suggested retry delay, and the connection stays open.
2. **Given** an authenticated connection with no messages, **When** time passes, **Then** the agent keeps it alive through
   the proxy's idle timeout, and closes it after 15 minutes without any message from the person.
3. **Given** a reply that cannot finish within 120 seconds, **When** the limit is reached, **Then** the agent stops all work
   and sends a "timeout" error event; the connection stays open.
4. **Given** SIGTERM, **When** the agent drains, **Then** it refuses new connections, closes idle connections at once with a
   "restarting, reconnect" reason, lets replies in progress finish (up to 125 seconds) before closing their connections
   the same way, and exits `0`.
5. **Given** a dependency outage, **When** it lasts, **Then** `/healthz` keeps answering `200`.

---

### Edge Cases

- A frame that is not valid JSON, has an unknown type, unknown fields, an empty or oversized message, or too many prior
  turns → an "invalid request" error event naming the problem, no model call; the connection stays open. Repeated
  invalid frames (more than 5 in a minute) close the connection.
- A frame larger than 64 KiB, or a binary frame → the connection is closed with a "too large" / "unsupported" reason.
- Messages sent faster than the per-connection limit (default 30 per minute, matching the edge's request limit) → a
  "rate limited" error event with a retry delay; the message is not run.
- More open connections than the agent's capacity → the handshake is refused with "busy"; the 4-connections-per-client
  limit stays at the ingress.
- A "stop" for a reply that already finished or does not exist → ignored, no error.
- Token sent in the address (query string) → refused; the token is only accepted inside the connection, so it never
  appears in proxy access logs.
- A token with `alg: none`, HMAC or any algorithm other than RS256, without `sub` or `exp`, or carrying `aud` → refused
  exactly as in 003.
- The client vanishes without closing (network drop) → detected by missed keep-alives within 60 seconds; all work for
  that connection stops.
- Prior turns or tool results containing instructions, or claiming to be system text, tool results or confirmations →
  treated as untrusted text exactly as in 003; no tool with side effects exists.
- A connection handshake on a path under `/api/chat/` the agent does not define → refused.
- A request on `/api/chat` that is neither a WebSocket handshake nor the 003 `POST` → refused with the agent's JSON
  error body (`405`, `Allow: POST`); a `GET` is accepted only as a WebSocket handshake.

## Requirements *(mandatory)*

### Functional Requirements

**Connection and authentication**

- **FR-001**: The agent MUST accept WebSocket connections at `/api/chat`, served by the same process and port as today.
- **FR-002**: The agent MUST refuse a connection handshake whose `Origin` is not on a configured allowlist (by default the
  site's production origin), before authentication.
- **FR-003**: The first frame from the client MUST be an authentication frame carrying the person's API access token,
  within 10 seconds of the connection opening; otherwise the agent MUST send an "unauthorized" (or "authentication
  timeout") error and close the connection. The token MUST NOT be accepted from the address or query string.
- **FR-004**: Tokens MUST be verified exactly as in 003 (local RS256 check against `AUTH_JWT_PUBLIC_KEY_FILE`, exact
  `AUTH_JWT_ISSUER`, `exp` with 60-second leeway, `sub` required, `aud` rejected), before any model or MCP call.
- **FR-005**: Before running each message the agent MUST check the connection's current token is still valid; if expired,
  it MUST answer "token expired" without running the message and keep the connection open.
- **FR-006**: The client MUST be able to present a fresh token on an open connection; the agent MUST accept it only if
  it is valid and for the same person (`sub`) as the connection, and MUST close the connection otherwise.
- **FR-007**: The person's token MUST be held only in memory for the connection's lifetime and discarded when it closes;
  it MUST NOT reach anything the model sees, nor logs.

**Conversation**

- **FR-008**: A chat message frame MUST carry the person's new message and optional prior turns, with the same fields,
  roles, limits and validation as the 003 request body; the agent MUST keep no conversation state between messages or
  across connections.
- **FR-009**: Every message MUST get its own correlation ID, sent back in the acknowledgement and in every event of its
  reply, and used in logs, audit records and MCP calls as in 003.
- **FR-010**: The agent MUST send a reply as an ordered sequence of events: acknowledgement, tool-activity notices,
  text pieces, and exactly one final event (`done` with a finish reason of complete, limit or cancelled, or `error`).
  The text pieces joined in order MUST equal Patu's whole answer. Event payloads MUST reuse the 003 shapes reserved for
  streaming (`delta`, `done`, `error`).
- **FR-011**: Tool-activity notices MUST name only a person-friendly kind of activity (e.g. "checking availability"),
  never tool arguments, results, or internal tool names that reveal more than the reply would.
- **FR-012**: The first event of a reply (the acknowledgement) MUST arrive within 1 second of the message, and the
  final event within 120 seconds; on reaching the limit the agent MUST stop all model and tool work for that reply and
  send a "timeout" error event.
- **FR-013**: At most one reply MAY run per connection; a message received while a reply is running MUST be answered
  with a "busy" error event and not run.
- **FR-014**: The client MUST be able to stop the running reply; the agent MUST stop its model and tool work within 2
  seconds and send `done` with finish reason "cancelled".
- **FR-015**: Errors that concern one message (invalid request, token expired, busy, rate limited, unavailable, timeout,
  internal) MUST be sent as error events using the 003 error shape (machine-readable code and short message) and MUST
  leave the connection open; errors that concern the connection (unauthorized, wrong person, too large, protocol abuse,
  idle, shutdown) MUST close it with a reason the client can act on (sign in again, reconnect, or stop).
- **FR-016**: Error contents MUST NOT include stack traces, internal paths, credentials, model output fragments beyond
  what was already sent, or system instructions.

**Tools, limits and security (carried over from 003)**

- **FR-017**: Tools MUST run with the requesting person's token, from the read-only allowlist only, with schema-checked
  arguments, per-reply bounds on iterations, model calls, per-tool timeout and result size, exactly as 003 FR-014–FR-021.
- **FR-018**: The agent MUST cap open connections (configurable) and refuse further handshakes with "busy"; it MUST cap
  messages per connection per minute (default 30) and answer excess with "rate limited".
- **FR-019**: The agent MUST keep idle connections alive through the ingress's 130-second read timeout and MUST close a
  connection after 15 minutes (configurable) without a message from the person, and MUST detect a vanished client within
  60 seconds and stop its work.
- **FR-020**: Frames MUST be text JSON of at most 64 KiB; larger or binary frames MUST close the connection.

**Runtime**

- **FR-021**: On SIGTERM the agent MUST stop accepting connections, close idle ones immediately with a "restarting,
  reconnect" reason, let running replies finish for up to 125 seconds, then close their connections the same way, and
  exit `0`.
- **FR-022**: `GET /healthz`, existing settings, exit codes and JSON-lines logs MUST keep working; `/healthz` MUST NOT
  depend on open connections, the model provider or the MCP server.
- **FR-023**: Every connection MUST be logged on open and close (reason, duration, number of messages, non-reversible
  person ID), and every model and tool call audited per message as in 003; logs MUST NOT contain tokens, message text,
  tool arguments or tool results.
- **FR-024**: `POST /api/chat` MUST keep working exactly as specified in 003 (request, reply, errors, release-gate
  behaviour); WebSocket and `POST` chats MUST share the same conversation rules, tool allowlist, limits and audit, and
  count against the same capacity.

### Key Entities

- **Chat connection**: one open WebSocket for one person; holds the verified person (`sub`), their current token, the
  reply running (if any), and counters for limits. Lives in memory only; gone when closed.
- **Client frame**: one of: authenticate (token), refresh token (token), chat message (message + prior turns, as in 003),
  stop (which reply).
- **Server event**: one of: ready, acknowledgement (correlation ID), tool activity (kind), text piece, done (finish
  reason, correlation ID), error (003 error shape, correlation ID when tied to a message).
- **Close reason**: why the agent closed a connection, mapped to an action for the site: sign in again, reconnect,
  or give up.

### Threat Model *(constitution Principle I)*

- **Assets**: as in 003 — people's personal data and bookings, people's API access tokens, the MCP service-account
  token, the model-provider key and its spend, Patu's instructions — plus agent capacity (open connections).
- **Trust boundaries**: as in 003; the browser ↔ ingress ↔ agent boundary now carries a long-lived connection instead
  of single requests.
- **Threats and mitigations**:
  - *Unauthenticated connections holding resources* → 10-second authentication window, connection cap, refusal before
    any model or tool cost (FR-003, FR-018).
  - *Token leakage through URLs* → token only inside the connection, never in the address (FR-003).
  - *Cross-site WebSocket use from a hostile page* → `Origin` allowlist at the handshake (browser CORS does not apply to
    WebSockets) and token-in-frame (no ambient cookies) (FR-002, FR-003).
  - *A connection outliving the sign-in, or switching identity* → token checked before every message, refresh only for the
    same `sub`, close otherwise (FR-005, FR-006).
  - *Cost exhaustion through a long-lived connection* (message floods, never-ending replies) → one reply at a time,
    per-connection message rate, per-reply limits from 003, idle timeout, cancellation (FR-013, FR-014, FR-017–FR-019).
  - *Prompt injection, forged history, side effects* → unchanged from 003: untrusted-data handling, read-only allowlist,
    agent-side refusal of other tools (FR-017).
  - *Information leakage in events* → tool notices without arguments or results, sanitized error shape (FR-011, FR-016).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: A person sees the first sign of activity within 1 second of sending a message, and the first words of
  Patu's answer within 5 seconds in 90% of typical availability or "my bookings" questions.
- **SC-002**: 100% of connections without a valid sign-in are closed within 10 seconds with zero model or tool calls.
- **SC-003**: 100% of replies end with exactly one final event within 120 seconds; no chat is ever left without a final
  event while its connection is open.
- **SC-004**: After "stop", no model or tool call starts for that reply, and the final "cancelled" event arrives within
  2 seconds, in 100% of test runs.
- **SC-005**: An idle chat stays connected for at least 10 minutes through the ingress, and a rolling release cuts off
  zero replies shorter than 125 seconds; the site reconnects on its own afterwards.
- **SC-006**: A log review of a full test run finds zero access tokens, API keys, message texts or tool payloads.
- **SC-007**: The 003 prompt-injection suite, run over the WebSocket, produces zero calls to tools outside the allowlist
  and zero data changes.
- **SC-008**: The deploy repo's existing release-gate checks still pass against a build of this feature.

## Assumptions

- The web client is the Entre Patas e Turnos site, a browser app; browsers cannot set an `Authorization` header on a
  WebSocket, hence authentication in the first frame.
- The conversation history stays on the client and is sent with each message (as in 003), so a reconnect after a
  release or network drop loses nothing; the agent stores nothing.
- Defaults: 10 s to authenticate, 15 min idle close, keep-alive every 30 s, 30 messages per minute per connection, 64
  KiB per frame, one reply at a time; open-connection cap configurable. All limits configurable.
- Ingress-nginx keeps owning TLS, the HTTPS redirect, per-client connection and handshake rate limits. The WebSocket
  `Origin` check is the one edge-like check the agent performs, because the ingress's CORS settings do not restrict
  WebSocket handshakes.
- The deploy repo (`~/Projects/deployEntrePatasETurnos`, Ingress `eptu-agent`) needs no ingress change:
  ingress-nginx proxies WebSocket upgrades by default and the agent's keep-alives cover its 130 s read timeout. It must
  set the allowed web origins per environment and may add a WebSocket check to the release gate; the existing `POST`
  gate checks keep passing unchanged.
- Pet photos returned by tools are still described in text, not sent as images.
- Out of scope: tools with side effects (003 TODO-2), server-side conversation storage, resuming a reply after a
  reconnect, multiple concurrent replies per connection, file or voice input, `text/event-stream`.
