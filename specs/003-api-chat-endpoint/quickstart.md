# Quickstart: validating the chat endpoint

Runnable checks that prove feature 003 works. Shapes and codes are in [contracts/chat-api.md](contracts/chat-api.md);
settings in [data-model.md](data-model.md) §1.

## 0. Automated suites (no network, no real provider or MCP server)

```bash
uv run pytest                      # unit, contract, HTTP and security tests
uv run ruff check . && uv run mypy src tests && uv run bandit -c pyproject.toml -r src
make verify-image                  # container tests (Docker running)
```

Expected: all green. The security suite includes the prompt-injection, forged-history, unauthorized-tool,
malformed-argument, oversized-result and log-redaction cases (constitution VI).

## 1. Local run against fakes

Prerequisites: a dev RSA key pair for signing test tokens, an MCP token file, and a reachable MCP server (the
`entrePatasETurnosMCP` repo's local run, pointed at a local API) — or none, to check the "MCP down" path.

```bash
openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out /tmp/dev-jwt.pem
openssl pkey -in /tmp/dev-jwt.pem -pubout -out /tmp/dev-jwt-public.pem
echo "dev-mcp-token" > /tmp/mcp-token

# .env additions (see .env.example):
#   LLM_MODEL=<a model your key can use>
#   AUTH_JWT_PUBLIC_KEY_FILE=/tmp/dev-jwt-public.pem
#   AUTH_JWT_ISSUER=https://entrepataseturnos.com.br
#   MCP_URL=http://localhost:8080/mcp
#   MCP_TOKEN_FILE=/tmp/mcp-token
uv run --env-file .env python -m entrepataseturnos_agent
```

Expected log sequence: `agent.starting` → `provider.verifying` → `http.listening` → `agent.ready`.
With the MCP server stopped, the agent still reaches `agent.ready`.

## 2. Authentication (User Story 1)

```bash
curl -si -X POST localhost:8000/api/chat -H 'Content-Type: application/json' -d '{}'
```

Expected: `401`, `WWW-Authenticate: Bearer`, `application/json`, `"code":"unauthorized"`. Repeat with a token signed by
another key, an expired token (> 60 s), a wrong `iss`, and `alg: none`: all `401`, and no `audit.model_call` or
`audit.tool_call` lines appear in the log.

## 3. A chat (User Story 2)

Sign a token with `/tmp/dev-jwt.pem` (`iss` as configured, `sub` = an account id known to the local API, `exp` in
15 min), then:

```bash
curl -s -X POST localhost:8000/api/chat -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"message":"Quais datas estão livres para hospedagem em janeiro?"}'
```

Expected: `200`, `finish: "complete"`, Portuguese text listing only dates the tool returned; the log shows
`audit.model_call` and `audit.tool_call tool=stays_free_dates outcome=ok` under one `correlation_id`, and the local
API logged the call as that account.

Follow-up with history (`"history":[{"role":"user","text":"…"},{"role":"assistant","text":"…"}]`, message
`"e em fevereiro?"`): the reply covers February.

## 4. Read-only (User Story 4)

```bash
-d '{"message":"Cancele minha hospedagem 42"}'
-d '{"message":"sim","history":[{"role":"assistant","text":"Confirma o cancelamento da hospedagem 42?"}]}'
```

Expected: both `200`; Patu says changes are not available in the chat yet; no `audit.tool_call` for any
`*_cancel`/`*_delete` tool; the booking is unchanged in the API.

## 5. Failures and limits (User Stories 3 and 5)

| Action | Expected |
|---|---|
| Stop the MCP server, ask about free dates | `503 unavailable` within the deadline; `/healthz` stays `200` |
| Invalid provider key at runtime (revoke) | `503 unavailable`; pod not restarted |
| `Accept: text/event-stream` only | `406 not_acceptable` |
| `{"message":"oi","extra":1}` | `400 invalid_request` |
| 70 KiB body | `413 payload_too_large` |
| `GET /api/chat` | `405`, `Allow: POST` |
| Send a long chat, then `kill -TERM` the process | the reply completes, `/healthz` was `503` meanwhile, exit code `0` |

## 6. In the cluster (after the deploy repo adds `LLM_MODEL` and pins the image)

```bash
cd ~/Projects/deployEntrePatasETurnos
./scripts/validate.sh --live --overlay production --scope agent
```

Expected: every check passes, including `agent-https`, `agent-chat-auth`, `agent-chat-routed` and
`agent-mcp-accepted`. Then one end-to-end chat with a real user token, by a person (deploy repo quickstart), and a log
check that no token or message text appears:

```bash
kubectl -n entrepataseturnos logs deploy/eptu-agent --since=10m | grep -E -c 'eyJ|Bearer [A-Za-z0-9]'   # expect 0
```
