# entrePatasETurnosAgent
Agent for my Entre Patas e Turnos

The agent is **Patu**, the assistant of the entre Patas e Turnos site. The site sends
`POST /api/chat` with the signed-in person's API access token; the agent checks the token
locally, then answers with a model that may look things up through the
[entrePatasETurnosMCP](https://github.com/entrePatasETurnos/entrePatasETurnosMCP) server's **read-only** tools, always
as that person. Changes (booking, cancelling, …) are not available in the chat yet. The contract is
[specs/003-api-chat-endpoint/contracts/chat-api.md](specs/003-api-chat-endpoint/contracts/chat-api.md).

For a live chat, the site opens a **WebSocket** on the same `/api/chat`: it signs in with the first
frame, Patu's answer arrives as it is written (with "looking it up…" notices), and the person can stop
it midway. Protocol: [specs/004-websocket-chat/contracts/chat-websocket.md](specs/004-websocket-chat/contracts/chat-websocket.md).

## Run with Docker

```bash
cp .env.example .env   # add your OPENAI_API_KEY and LLM_MODEL; .env is never committed or baked in
mkdir -p .local        # the API's public key and an MCP token file, mounted read-only by make run
cp /path/to/jwt-public.pem .local/jwt-public.pem && echo dev-token > .local/token
make build
make run
```

The image is published as `entrepataseturnos/entrepataseturnos-agent`. See
[docs/docker.md](docs/docker.md) for configuration, exit codes, verification, publishing and
key rotation.

## Continuous integration and delivery

Every pull request is checked, tested, built and scanned; every merge to `main` also publishes
the image and requests a deployment. See [docs/ci.md](docs/ci.md), including the repository
variables and secrets to configure.
