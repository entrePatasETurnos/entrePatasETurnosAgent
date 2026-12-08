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
cp .env.example .env     # then edit .env and set OPENAI_API_KEY (or ANTHROPIC_API_KEY)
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
| `AGENT_PORT` | no | `8000` | port of the `/healthz` endpoint |
| `AGENT_HOST` | no | `0.0.0.0` | bind address of the `/healthz` endpoint |

## 2. Build and run locally

```bash
make build    # image for this machine, tagged <version> and latest
make run      # docker run --env-file .env with hardened flags
```

`make run` uses these hardening flags. Use the same flags anywhere you run the image:

```bash
docker run --rm --env-file .env \
  --read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges \
  entrepataseturnos/entrepataseturnos-agent:<version>
```

`GET /healthz` on port 8000 returns `200 {"status":"ok"}` once the agent is READY, and `503`
while it is still verifying credentials or stopping. Point Kubernetes startup, readiness and
liveness probes at it. Add `-p 8000:8000` to reach it from the host.

Logs are JSON lines on stdout, and secrets are redacted. Stop the agent with Ctrl-C or
`docker stop`; it exits with code 0 within 10 seconds.

| Exit code | Meaning |
|-----------|---------|
| 0 | stopped gracefully |
| 1 | unexpected internal error |
| 2 | missing or invalid setting (the log names the variable, never its value) |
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
