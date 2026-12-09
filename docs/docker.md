# Running the agent with Docker

Image: `entrepataseturnos/entrepataseturnos-agent`. The full interface (environment variables,
exit codes, signals, log events) is in
[specs/001-docker-image/contracts/container-interface.md](../specs/001-docker-image/contracts/container-interface.md).

## Prerequisites

- Docker Desktop or Docker Engine, with `buildx`
- [uv](https://docs.astral.sh/uv/) (for tests and quality checks)
- Optional: `trivy` and `gitleaks` installed locally. Without them, `make` runs their
  official container images instead.

## 1. Configure secrets

```bash
cp .env.example .env     # then edit .env: OPENAI_API_KEY (or ANTHROPIC_API_KEY) and LLM_MODEL
mkdir -p .local          # git-ignored: files `make run` mounts read-only
cp /path/to/jwt-public.pem .local/jwt-public.pem   # the API's token-signing PUBLIC key
echo dev-token > .local/token                        # the agent's service token for the MCP server
```

`.env` is git-ignored and is **never** copied into the image. The build context is an
allowlist (`.dockerignore` only lets in `pyproject.toml`, `uv.lock`, `README.md` and `src/`),
so no `.env*` file can reach the build. Secrets are passed only at run time.

| Variable | Required | Default | Notes |
|----------|----------|---------|-------|
| `LLM_PROVIDER` | no | `openai` | `openai` or `anthropic` |
| `OPENAI_API_KEY` | when provider is `openai` | — | |
| `ANTHROPIC_API_KEY` | when provider is `anthropic` | — | leave empty otherwise |
| `AGENT_VERIFY_CREDENTIALS` | no | `true` | checks the key at startup (no tokens used) |
| `LOG_LEVEL` | no | `INFO` | `DEBUG` … `CRITICAL` |
| `AGENT_PORT` | no | `8000` | port of `/api/chat` (`POST` and WebSocket) and `GET /healthz` |
| `AGENT_HOST` | no | `0.0.0.0` | bind address |
| `LLM_MODEL` | **yes** | — | model id for the key; checked at startup (unknown → exit 2) |
| `AUTH_JWT_PUBLIC_KEY_FILE` | **yes** | — | PEM RSA public key (≥ 2048 bits) that signs the API's access tokens; mount read-only |
| `AUTH_JWT_ISSUER` | **yes** | — | exact `iss` of those tokens |
| `MCP_URL` | **yes** | — | MCP endpoint, e.g. `http://eptu-mcp/mcp` in the cluster |
| `MCP_TOKEN_FILE` | **yes** | — | the agent's service token for the MCP server, read on every call; mount read-only |
| `AGENT_MAX_*`, `AGENT_*_SECONDS`, … | no | see contract | per-request limits: message size, history, tool calls, timeouts, concurrency |
| `AGENT_WS_ALLOWED_ORIGINS` | no | `https://www.entrepataseturnos.com` | browser origins allowed to open the chat WebSocket; for local site development use e.g. `http://localhost:3000` |
| `AGENT_WS_*` | no | see contract | WebSocket limits: auth window, idle close, ping interval, connections, messages per minute |

The key and token files are **files, not variables**: mount them read-only (`-v …:ro`). The public
key is not a secret, but it decides who can use the agent; the MCP token is a secret.

## 2. Build and run locally

```bash
make build    # image for this machine, tagged <version> and latest
make run      # docker run --env-file .env with hardened flags
```

`make run` uses these hardening flags. Use the same flags anywhere you run the image:

```bash
docker run --rm --env-file .env -p 8000:8000 \
  -v "$PWD/.local/jwt-public.pem:/etc/eptu/auth/jwt-public.pem:ro" \
  -v "$PWD/.local/token:/var/run/secrets/mcp/token:ro" \
  --read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges \
  entrepataseturnos/entrepataseturnos-agent:<version>
```

The agent opens port 8000 once the configuration is valid and the credentials are verified; it
does not need the MCP server to start.

- `POST /api/chat` needs `Authorization: Bearer <API access token>`; without a valid one it answers
  `401` before reading the body. Request and reply shapes, error codes and limits:
  [chat-api.md](../specs/003-api-chat-endpoint/contracts/chat-api.md).
- The site's live chat opens a WebSocket on the same `/api/chat`, sends the token in its first frame
  and receives the answer as it is written. Its `Origin` must be in `AGENT_WS_ALLOWED_ORIGINS`.
  Protocol: [chat-websocket.md](../specs/004-websocket-chat/contracts/chat-websocket.md).
- `GET /healthz` returns `200 {"status":"ok"}` while serving and `503` while stopping. It never
  calls the model provider or the MCP server. Point Kubernetes probes at it.

Logs are JSON lines on stdout. Secrets, tokens and message text are never logged; each chat has
its own `correlation_id`, also returned as `X-Correlation-Id`. Stop the agent with Ctrl-C or
`docker stop`: chats in flight finish (up to 125 s), then it exits with code 0. When idle it exits
within 10 seconds.

| Exit code | Meaning |
|-----------|---------|
| 0 | stopped gracefully |
| 1 | unexpected internal error |
| 2 | missing or invalid setting, unreadable public key or unknown `LLM_MODEL` (the log names the variable, never its value) |
| 3 | the provider rejected the API key |
| 4 | the provider is unreachable after retries |

## 3. Verify before publishing

```bash
make check          # ruff, mypy, pytest, bandit, pip-audit, gitleaks
make verify-image   # container tests (no secrets in image, non-root, lifecycle) + Trivy scan
```

`make scan` fails on any fixable CRITICAL/HIGH vulnerability or any detected secret.
Allowed false positives live in `trivy-secret.yaml`; each has a written justification and
is scoped to exact files.

## 4. Publish

**The normal path is CI.** Every merge to `main` publishes the image as `sha-<commit>` and
`latest` (both platforms, scanned, pushed unchanged) and asks `deployEntrePatasETurnos` to deploy
it. See [ci.md](ci.md) for the pipeline and the repository variables and secrets it needs.

Publish by hand only to release a **version tag** (`<version>` from `pyproject.toml`). Never push
`sha-` tags by hand: the CI treats them as immutable and the deployment's catch-up relies on them.

```bash
docker login                 # an account with push rights on the entrepataseturnos namespace
make push
```

`make push` will:

1. refuse to run if the git working tree has uncommitted changes;
2. refuse to run if `<version>` (from `pyproject.toml`) is already in the registry, because
   versions are never overwritten. Bump the version to publish again;
3. build and scan the image, and stop if the scan fails;
4. build `linux/amd64` and `linux/arm64` with SBOM and provenance attestations, then push the
   tags `<version>` and `latest`.

Check the pushed image:

```bash
docker buildx imagetools inspect entrepataseturnos/entrepataseturnos-agent:<version>
```

## Rotating an API key

1. Create a new key in the provider console (OpenAI or Anthropic), scoped as narrowly as the
   provider allows.
2. Replace the value in `.env` (or in your orchestrator's secret store) and restart the
   container. No rebuild is needed, because keys are never in the image.
3. Revoke the old key in the provider console.
4. If you suspect a key leaked, revoke it **first**, then run
   `gitleaks git --no-banner .` to check the repository history.

## Updating base images

The base images are pinned by digest in the `Dockerfile`. To update them:

```bash
docker buildx imagetools inspect python:3.12-slim-bookworm
docker buildx imagetools inspect ghcr.io/astral-sh/uv:python3.12-bookworm-slim
```

Put the new digests in the `Dockerfile`, then run `make build verify-image`.
