# Implementation Plan: WebSocket Chat for the Web Client

**Branch**: `004-websocket-chat` | **Date**: 2026-12-08 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/004-websocket-chat/spec.md`

## Summary

Add a WebSocket on `/api/chat`, next to the unchanged `POST /api/chat`, so the site gets a live chat. The token arrives
in the first frame, the answer streams as `delta` events with tool-activity notices, the person can stop an answer,
and releases drain cleanly. Technically:
- uvicorn gains the `wsproto` WebSocket backend;
- the LLM port gains a normalized `stream()`, implemented in both adapters;
- `ChatService` takes an optional sink, so both transports share one engine, allowlist and budget set;
- a new `web/ws.py` owns the connection protocol (auth, refresh, rate and abuse limits, idle, one reply at a time);
- `AgentServer.shutdown()` drains WebSockets before uvicorn's own shutdown, which would otherwise cut replies.

Release `0.4.0`.

## Technical Context

**Language/Version**: Python 3.12

**Primary Dependencies**: Starlette 1.10, uvicorn 0.56 (`h11` + **new** `wsproto` backend), anyio, Pydantic v2 /
pydantic-settings, PyJWT[crypto], `openai`, `anthropic`, `mcp` 2.3.0

**Storage**: N/A (in-memory per connection; nothing persisted)

**Testing**: pytest with fakes (no real provider/MCP): Starlette `TestClient.websocket_connect` for protocol tests,
a real uvicorn on an ephemeral port for drain/keep-alive tests, recorded and scrubbed stream fixtures for adapter
contract tests; ruff, mypy `--strict`, bandit, pip-audit; container tests (`-m container`)

**Target Platform**: Linux container (non-root), single replica behind ingress-nginx

**Project Type**: web service (single project)

**Performance Goals**: `ack` ≤ 1 s after a `chat` frame; first `delta` ≤ 5 s for 90% of typical questions; `stop`
honoured ≤ 2 s; vanished client detected ≤ 60 s

**Constraints**: per-reply deadline 110 s (≤ 120 s); drain ≤ 125 s shared with `POST`; frames ≤ 64 KiB; ≤ 64 open
sockets and ≤ 16 concurrent replies (shared with `POST`) by default; keep-alive below the ingress's 130 s read timeout

**Scale/Scope**: one site, single replica; tens of concurrent chats; ~6 new settings; 1 new module, 6 changed modules

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| Principle | Evaluation | Status |
|---|---|---|
| **I. Security by Default** | Deny-by-default: missing or unlisted `Origin` refused; nothing runs before a valid `auth` frame; the token is checked before each message; a refresh for another `sub` closes the socket. Fail closed on every parse or auth error. Tools stay read-only (no side effects, so no confirmation flow is needed). Threat model in spec. | ✅ |
| **II. Secrets & Credentials** | The person's token comes only in a frame (never URL or logs), is held as `SecretStr` in `CallerIdentity` for the connection's life, and is dropped on close. Per-message compression is disabled so the token never shares a compression context with attacker-influenced text (research R1). No new secrets. gitleaks unchanged. | ✅ |
| **III. Untrusted Content** | The same engine: history and tool results stay delimited untrusted text; the allowlist and schema checks are unchanged. Frames are parsed by strict Pydantic models (`extra="forbid"`). Hard limits per reply (003) plus per connection: message rate, invalid-frame budget, idle and auth timeouts, connection cap. Model deltas go to the client as text only, never interpreted. Prompt-injection suite re-run over the WebSocket. | ✅ |
| **IV. MCP Least Privilege** | No change to servers, allowlist, credentials or timeouts. The new activity map is keyed by allowlisted names and grants nothing. | ✅ |
| **V. Provider-Agnostic LLM** | `stream()` is added to the port with project types (`TextDelta`, final `ModelTurn`), implemented in **both** adapters, with bounded retries before the first item and explicit timeouts. Business logic imports no SDK. | ✅ |
| **VI. Test-First** | Tests are written first for: frame schemas, the connection state machine, each Rules/Close-codes row, adapter stream contract tests (both providers, fixtures), engine sink behaviour, drain ordering. Security tests: auth bypass attempts, origin, oversized/binary frames, injection over WebSocket, log redaction. CI gates unchanged. | ✅ |
| **VII. Safe Observability** | Correlation ID per message (set in the reply task), `connection_id` on connection events, audit per model/tool call (now with a `cancelled` outcome), `ws.*` events without text, tokens or payloads; generic error messages. | ✅ |
| **Stack & workflow** | New dependency `wsproto` justified in research R1 (maintained by python-hyper, pure Python, companion of `h11`, pip-audit clean). Own branch `004-websocket-chat` from `main`. The PR touches auth and prompt handling, so it needs a security-focused review. | ✅ |

**Post-design re-check** (after Phase 1): no violations. The contracts keep `POST` byte-for-byte compatible, and the
added settings are optional with safe defaults. Complexity Tracking is empty.

## Project Structure

### Documentation (this feature)

```text
specs/004-websocket-chat/
├── plan.md              # This file
├── research.md          # Phase 0: R1–R10
├── data-model.md        # Phase 1: frames, events, connection state, settings, logs
├── quickstart.md        # Phase 1: validation guide
├── contracts/
│   ├── chat-websocket.md      # the WebSocket protocol (site-facing)
│   └── deployment-handoff.md  # what the deploy repo must (and need not) change
├── checklists/requirements.md
└── tasks.md             # Phase 2 (/speckit-tasks)
```

### Source Code (repository root)

```text
src/entrepataseturnos_agent/
├── config.py               # + AGENT_WS_* settings (data-model §6)
├── lifecycle.py            # passes WS settings and the hub to the app/server
├── llm/
│   ├── port.py             # + TextDelta, LLMProvider.stream()
│   ├── _retry.py           # + retry-until-first-item helper for streams
│   ├── openai_adapter.py   # + stream() (chunks, tool-call assembly, usage)
│   └── anthropic_adapter.py# + stream() (content-block deltas, input_json_delta)
├── chat/
│   └── service.py          # + ReplySink, sink-aware model/tool steps, "cancelled" audit outcome
├── tools/
│   └── registry.py         # + ACTIVITY_KINDS map (tool → kind, pt-BR label)
└── web/
    ├── app.py              # + WebSocketRoute(/api/chat); shared reply semaphore
    ├── errors.py           # + token_expired, rate_limited codes
    ├── ws.py               # NEW: frame models, ChatConnection, ConnectionHub (cap, drain)
    └── server.py           # uvicorn ws="wsproto", 64 KiB, no deflate, pings; drain hub before shutdown

tests/
├── fakes.py                # fake provider gains stream()
├── contract/               # + test_adapters_stream.py (both providers, recorded chunks)
├── unit/                   # + test_ws_frames.py, test_activity_kinds.py, test_config (WS settings)
├── web/                    # + test_ws_auth.py, test_ws_flow.py, test_ws_limits.py, test_ws_stop.py, test_ws_drain.py
├── security/               # + WebSocket cases in prompt-injection, origin, redaction suites
└── container/              # + handshake through the built image
```

**Structure Decision**: single project, following the existing package layout. The WebSocket protocol lives in one new
module, `web/ws.py`, beside `web/app.py`. The conversation engine stays in `chat/service.py`, shared by both transports.

## Complexity Tracking

No constitution violations. Nothing to justify.
