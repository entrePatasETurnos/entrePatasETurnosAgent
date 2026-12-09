# Quickstart: validate the WebSocket chat

**Feature**: `004-websocket-chat` · Protocol: [contracts/chat-websocket.md](contracts/chat-websocket.md)

## Prerequisites

- The 003 local setup (`specs/003-api-chat-endpoint/quickstart.md`): `uv sync`, a test RSA key pair, a minted test
  token for a tutor, `MCP_URL` and `MCP_TOKEN_FILE` pointing at a local `entrePatasETurnosMCP` (or the test stub).
- A WebSocket CLI client. `uvx websockets` (the `websockets` package's interactive client) works and does not become
  a project dependency.

## 1. Automated suites

```sh
uv run pytest tests/web/test_ws_*.py tests/security tests/contract   # fakes only, no real provider or MCP
uv run ruff check . && uv run mypy && uv run bandit -r src && uv run pip-audit
```

Expected: all green. The WebSocket suites cover every row of the contract's "Rules" and "Close codes" tables, the
prompt-injection suite over the WebSocket (SC-007), and log redaction (SC-006).

## 2. Run the agent

```sh
AGENT_WS_ALLOWED_ORIGINS=http://localhost:3000 uv run entrepataseturnos-agent
```

## 3. Manual scenarios

The commands below send `Origin: http://localhost:3000`. The `websockets` client sets it from `--origin` in
recent versions; otherwise use any client that can set headers.

| # | Do | Expect |
|---|---|---|
| 1 | Connect with `Origin: https://evil.example` | HTTP `403`, no `ws.opened` log line |
| 2 | Connect, send nothing | close `4401` after 10 s; logs show no model or MCP call |
| 3 | Connect, send `{"type":"auth","token":"x.y.z"}` | close `4401` |
| 4 | Connect, auth with the test token | `ready` with `expires_at` |
| 5 | Send `{"type":"chat","id":"m1","message":"Quais datas estão livres para hospedagem em janeiro?"}` | `ack` within 1 s, `activity` `availability`, `delta`s, `done` `complete` |
| 6 | Send a long question, then `{"type":"stop","id":"m2"}` | `done` `cancelled` within 2 s; no `audit.*` line starts after the stop |
| 7 | Send two `chat` frames back to back | the second gets `error` `busy`; the first completes |
| 8 | Stop the MCP server, ask something that needs a tool | `error` `unavailable` with `retry_after`; the socket stays open; `/healthz` stays `200` |
| 9 | Ask a long question, then `kill -TERM` the agent | the reply finishes, then close `1012`; process exits `0` |
| 10 | `curl -s -X POST localhost:8000/api/chat -d '{}'` | `401` exactly as in 0.3.0 (gate unchanged) |

## 4. Log review (SC-006)

```sh
uv run entrepataseturnos-agent 2>&1 | tee /tmp/agent.log   # run scenarios 1–9, then:
grep -E 'eyJ|Quais datas|stays_free_dates.*\{' /tmp/agent.log   # expect: no output
```
