# Contract: handoff to the deploy repository (`deployEntrePatasETurnos`)

What the deploy repo must change, and what it can rely on, when it pins the first `0.3.0` agent image. Its own
contracts: `specs/011-deploy-agent-chat/contracts/{agent-image,agent-release-gate,chat-route}.md`.

## Required before pinning `0.3.0`

1. **Add `LLM_MODEL`** to the `agent` container env in `k8s/base/agent/deployment.yaml` (or an overlay patch), with the
   OpenAI model chosen for production. Without it the pod exits `2` (`config.invalid`, `LLM_MODEL`) and the rollout
   fails. Add it to the `agent-image.md` settings table.
2. Nothing else: `AUTH_JWT_PUBLIC_KEY_FILE`, `AUTH_JWT_ISSUER`, `MCP_URL`, `MCP_TOKEN_FILE`, `AGENT_PORT`, the probes,
   `terminationGracePeriodSeconds: 135` and `preStop` 5 s already match this version.

## What the release gate can now pin (their tasks.md T021)

`agent-chat-routed` may check the agent's exact error body for an unauthenticated `POST /api/chat`:

```json
{ "error": { "code": "unauthorized", "message": "…" }, "correlation_id": "<32 hex>" }
```

i.e. `401`, `Content-Type: application/json`, `WWW-Authenticate: Bearer`, and `.error.code == "unauthorized"`.
`message` wording may change; `code` will not.

## `agent-image.md` items this version meets

| Item | Status in `0.3.0` |
|---|---|
| Port `0.0.0.0:8000`, `GET /healthz` without calling dependencies | met |
| `POST /api/chat`, RS256 auth, `401` before model/MCP | met |
| Request JSON ≤ 64 KiB; reply JSON | met (streaming reserved, Follow-up TODO-1) |
| Reply within 120 s; `503` when model/MCP unavailable | met |
| SIGTERM drain ≤ 125 s, exit 0 | met |
| MCP: token file per call, one re-read on `401`, `Host: eptu-mcp`, starts with MCP down | met |
| No conversation state; logs without tokens or message bodies | met |
| Publication: `sha-<40 hex>` on every push to `main`, `linux/amd64` | already met by feature 002 |

## Optional tuning (environment)

Limits in [container-interface-changes.md](container-interface-changes.md); defaults are sized for one replica with
1 CPU / 512 Mi and the ingress limits (30 rpm, 4 connections per client).
