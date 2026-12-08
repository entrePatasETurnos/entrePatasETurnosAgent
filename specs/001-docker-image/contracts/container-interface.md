# Contract: Container Interface

The public interface of `entrepataseturnos/entrepataseturnos-agent`. Changes to this contract
require a version bump of the image (MAJOR for removals or behaviour changes).

## Invocation

```text
docker run [--env-file .env] [-e VAR=value ...] \
  --read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges \
  entrepataseturnos/entrepataseturnos-agent:<version>
```

- Entrypoint: `python -m entrepataseturnos_agent` (exec form). No arguments are required.
- Run-as: UID/GID `10001`. The image MUST work with a read-only root filesystem.
- Exposed ports: `8000/tcp` (HTTP health endpoint, see below). Since `0.2.0`.
- Volumes: none required.

## Environment variables

| Variable | Required | Values | Default |
|----------|----------|--------|---------|
| `LLM_PROVIDER` | no | `openai`, `anthropic` | `openai` |
| `OPENAI_API_KEY` | when `LLM_PROVIDER=openai` | secret | — |
| `ANTHROPIC_API_KEY` | when `LLM_PROVIDER=anthropic` | secret | — |
| `AGENT_VERIFY_CREDENTIALS` | no | `true`, `false` | `true` |
| `LOG_LEVEL` | no | `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL` | `INFO` |
| `AGENT_PORT` | no | `0`–`65535` | `8000` |
| `AGENT_HOST` | no | bind address | `0.0.0.0` |

No variable is ever echoed by value in output.

## Health endpoint

`GET /healthz` (also `HEAD`) on `AGENT_HOST:AGENT_PORT`. The listener starts right after the
configuration is validated, before credential verification.

| State | Status | Body |
|-------|--------|------|
| VERIFYING | 503 | `{"status":"unavailable"}` |
| READY | 200 | `{"status":"ok"}` |
| STOPPING | 503 | `{"status":"unavailable"}` |

Any other path returns 404. Requests are not logged.

## Exit codes

| Code | Meaning |
|------|---------|
| 0 | Graceful stop after SIGTERM/SIGINT |
| 1 | Unexpected internal error, or the health port could not be bound |
| 2 | Configuration invalid or required setting missing |
| 3 | Provider rejected the credentials |
| 4 | Provider unreachable after retries |

## Signals

- `SIGTERM` (the `STOPSIGNAL`) and `SIGINT`: graceful shutdown, exit 0 within 10 s.

## Output (stdout, JSON Lines)

Every line is one JSON object with at least:

```json
{"ts": "2026-12-07T12:00:00.000Z", "level": "INFO", "event": "agent.ready",
 "correlation_id": "…", "version": "0.1.0"}
```

Lifecycle events, in order:

| Event | Level | Extra fields |
|-------|-------|--------------|
| `agent.starting` | INFO | — |
| `config.invalid` | ERROR | `missing` / `invalid`: list of env-var **names** |
| `http.listening` | INFO | `port` |
| `http.bind_failed` | ERROR | `port` |
| `provider.verifying` | INFO | `provider` |
| `provider.verify_skipped` | WARNING | `provider` |
| `provider.auth_failed` | ERROR | `provider` |
| `provider.unavailable` | ERROR | `provider`, `attempts` |
| `agent.ready` | INFO | `provider` |
| `agent.stopping` | INFO | `signal` |
| `agent.stopped` | INFO | — |
| `agent.crashed` | CRITICAL | `error_type` (class name only) |

Guarantees: no secret values, no stack traces, and no environment dumps in output.

## Image metadata

- Tags: `<version>` (never overwritten) and `latest`.
- Platforms: `linux/amd64`, `linux/arm64`.
- OCI labels: `org.opencontainers.image.title`, `.version`, `.revision`, `.source`, `.created`.
- Attestations: SBOM and provenance.
