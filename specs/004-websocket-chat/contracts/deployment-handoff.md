# Deployment handoff: agent `0.4.0` (WebSocket chat)

**For**: the deploy repo `~/Projects/deployEntrePatasETurnos` (Ingress `eptu-agent`, image contract
`specs/011-deploy-agent-chat/contracts/agent-image.md`).

## Required

1. **Origins per environment**: set `AGENT_WS_ALLOWED_ORIGINS` on the agent Deployment.
   - production: `https://www.entrepataseturnos.com` (also the default)
   - staging: its www origin (the same value the staging overlay patches into `cors-allow-origin`)
2. **Image pin**: `scripts/set-image.sh --name entrepataseturnos/agent` to the `0.4.0` build.

## Not required (verified against `k8s/base/agent/ingress.yaml`)

- **WebSocket upgrades**: ingress-nginx proxies them without an annotation.
- **Timeouts**: `proxy-read-timeout`/`proxy-send-timeout: 130` apply between frames, and the agent pings every 30 s.
- **Limits**: `limit-rpm: 30` counts handshakes and `limit-connections: 4` counts open sockets. A site tab holds one
  socket.
- **CORS**: `enable-cors`/`cors-allow-methods` are irrelevant to WebSockets (no preflight). The agent checks `Origin`
  itself.
- **Drain**: `terminationGracePeriodSeconds: 135` is unchanged; WebSocket and `POST` drains share the 125 s budget.

## Release gate

- `agent-https`, `agent-chat-auth`, `agent-chat-routed`, `agent-mcp-accepted`: unchanged; they keep using `POST`.
- Optional new check `agent-chat-ws`: open `wss://…/api/chat` with `Origin: <www origin>`, send
  `{"type":"auth","token":"invalid"}`, and expect close code `4401` within 10 s. That proves upgrade routing and
  first-frame auth without a real token.

## Image contract changes

- New optional environment variables: [data-model.md §6](../data-model.md).
- No new ports, files, users or exit codes.
