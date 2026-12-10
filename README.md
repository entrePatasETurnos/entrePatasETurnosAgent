# entrePatasETurnosAgent
Agent for my Entre Patas e Turnos

> **Blank agent (branch `005-blank-agent`).** The connections work; the brain is empty, to be built
> as an exercise. **Do not merge this branch into `main`**: merging deploys to production and would
> replace the real assistant.

```bash
docker compose up --build    # chat page on http://localhost:3000, agent on ws://localhost:8000/api/chat, MCP on http://localhost:8001/mcp
```

It expects the `entrePatasETurnosMCP` folder next to this one.

**To test the agent**, open <http://localhost:3000> and sign in with Google. The page (`webclient/`)
gets the sign-in token and renews it for you, so there is no cookie to copy. This replaces the
`wscat` steps in the course PDF. It signs in to the real site, so answers can contain production
data. Port 3000 must be free: stop the site's `npm run dev` first.

| Layer | Folder | What it does | State |
|---|---|---|---|
| Door | `web/` | WebSocket, sign-in check, limits, stop | ready |
| **Brain** | **`chat/service.py`**, `chat/prompt.py` | decides what to answer and which tool to use | **blank: you build it** |
| Voice | `llm/` | talks to the model (`port.py` is the interface) | **blank: you build it** |
| Hands | `tools/` | MCP connection; `Toolbox.available()` and `Toolbox.call()` | ready, read-only tools |

The WebSocket protocol is in
[specs/004-websocket-chat/contracts/chat-websocket.md](specs/004-websocket-chat/contracts/chat-websocket.md).
`POST /api/chat` does not exist on this branch. The other specs and `docs/` describe the full agent
on `main`.

## Run with Docker

```bash
cp .env.example .env   # .env is never committed or baked in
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
