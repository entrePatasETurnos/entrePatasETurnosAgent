# Data Model: Containerized Agent Image

The feature is stateless; these are runtime and metadata entities, not persisted records.

## Settings (runtime configuration)

Loaded from process environment only (populated by `docker run --env-file .env`).

| Field | Env var | Type | Required | Default | Validation |
|-------|---------|------|----------|---------|------------|
| llm_provider | `LLM_PROVIDER` | enum `openai` \| `anthropic` | no | `openai` | case-insensitive; unknown value → config error |
| openai_api_key | `OPENAI_API_KEY` | secret string | if provider = `openai` | — | non-empty, no surrounding whitespace |
| anthropic_api_key | `ANTHROPIC_API_KEY` | secret string | if provider = `anthropic` | — | non-empty, no surrounding whitespace |
| verify_credentials | `AGENT_VERIFY_CREDENTIALS` | bool | no | `true` | standard bool parsing |
| log_level | `LOG_LEVEL` | enum `DEBUG`..`CRITICAL` | no | `INFO` | unknown → config error |

Rules:
- Secret fields are never rendered by `repr`/`str`/logs; they are exposed only to the adapter for
  the matching provider (Principle II: no cross-provider forwarding).
- Validation errors report field/env-var names only, never values.
- Unknown environment variables are ignored (the container shares the host's env conventions), but
  no unknown variable is ever logged.

## AgentLifecycle (state machine)

```text
STARTING ──config ok──▶ VERIFYING ──auth ok / skipped──▶ READY ──SIGTERM/SIGINT──▶ STOPPING ──▶ STOPPED (exit 0)
   │                       │  │
   │ config invalid        │  └─ provider unreachable after retries ──▶ FAILED (exit 4)
   ▼                       ▼
FAILED (exit 2)        auth rejected ──▶ FAILED (exit 3)

any state ── unexpected exception ──▶ FAILED (exit 1)
```

Each transition emits one log event (see contracts/container-interface.md).

## LLMProvider (port)

| Member | Description |
|--------|-------------|
| `name` | `openai` \| `anthropic` |
| `verify_credentials()` | Performs a lightweight authenticated call; returns on success; raises `ProviderAuthError` (rejected key) or `ProviderUnavailableError` (timeout/network/5xx after retries) |

Adapters: `OpenAIProvider`, `AnthropicProvider`. Only adapters import provider SDKs.

## ContainerImage (published artifact)

| Attribute | Value |
|-----------|-------|
| repository | `entrepataseturnos/entrepataseturnos-agent` |
| tags | `<version>` (immutable, from `pyproject.toml`), `latest` |
| platforms | `linux/amd64`, `linux/arm64` |
| user | `10001:10001` (non-root) |
| labels | OCI `title`, `version`, `revision`, `source`, `created` |
| must not contain | any `.env*` file (`.env.example` is not copied either), `.git`, tests, specs, caches, any API key |

## ConfigurationTemplate (`.env.example`)

Committed file listing every Settings env var with placeholder values (e.g.,
`OPENAI_API_KEY=replace-me`). Must contain no real secrets; gitleaks runs on it like any file.
