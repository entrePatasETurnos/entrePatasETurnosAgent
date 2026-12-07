# Implementation Plan: Containerized Agent Image

**Branch**: `001-docker-image` | **Date**: 2026-12-07 | **Spec**: [spec.md](./spec.md)

**Input**: Feature specification from `specs/001-docker-image/spec.md`

## Summary

Package the agent as a hardened, multi-architecture container image published manually to
`entrepataseturnos/entrepataseturnos-agent`. Because no application code exists yet, the feature
also bootstraps the minimal Python package the image runs: a startup that loads settings from the
environment (supplied at run time from the git-ignored `.env`), fails fast on missing or invalid
credentials, verifies them against the configured LLM provider through a provider-agnostic port,
logs readiness as redacted JSON, and stays up until it receives a stop signal.

Approach: a multi-stage build (uv builder → slim Python runtime pinned by digest), an allowlist
`.dockerignore` so `.env*` can never enter the build context, a non-root runtime user, Trivy
vulnerability and secret scanning as a publish gate, and `docker buildx` for amd64 + arm64. A
minimal CI workflow enforces the constitution's quality gates without publishing anything.

## Technical Context

**Language/Version**: Python 3.12

**Primary Dependencies**: `pydantic` v2 + `pydantic-settings` (configuration, `SecretStr`),
`openai` and `anthropic` official SDKs (credential verification only, behind an adapter port).
Dev: `pytest`, `ruff`, `mypy --strict`, `bandit`, `pip-audit`, `pre-commit` + `gitleaks`.
Packaging: `uv` with committed `uv.lock`. Container tooling: Docker with `buildx`, Trivy.

**Storage**: N/A (stateless; no volumes)

**Testing**: `pytest` — unit tests (config, redaction, lifecycle), contract tests for both LLM
adapters with faked HTTP, container tests (marker `container`, require Docker) that inspect the built
image and run it.

**Target Platform**: Linux containers, `linux/amd64` and `linux/arm64`; built on macOS (Apple
Silicon) with Docker Desktop.

**Project Type**: Single Python project (long-running agent process) packaged as a container image.

**Performance Goals**: Startup to "ready" ≤ 5 s excluding provider latency; config failure exit
≤ 5 s (SC-005); graceful stop ≤ 10 s (SC-006).

**Constraints**: No secrets in any layer, history, or metadata; non-root UID; runs with read-only
root filesystem, all capabilities dropped, and `no-new-privileges`; compressed image target
< 150 MB; zero fixable CRITICAL/HIGH vulnerabilities.

**Scale/Scope**: One image, one maintainer pushing manually; ~6 small source modules.

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| Principle | How this plan complies | Status |
|-----------|------------------------|--------|
| I. Security by Default | Allowlist build context; non-root; read-only FS; caps dropped; fail-closed startup (missing/invalid key → non-zero exit, never degraded mode); threat model below | ✅ |
| II. Secrets & Credential Hygiene | Keys only via `--env-file`/env at run time; `SecretStr`; `.env*` excluded except `.env.example`; gitleaks pre-commit + CI; Trivy secret scan on image | ✅ |
| III. Untrusted Content | No LLM output drives actions in this feature; provider responses are only checked for auth success; bounded timeouts/retries | ✅ |
| IV. MCP Trust & Least Privilege | No MCP connections in this feature; container has no extra env beyond declared settings | ✅ (N/A) |
| V. Provider-Agnostic LLM | `LLMProvider` port with OpenAI + Anthropic adapters; provider chosen by `LLM_PROVIDER`; SDKs imported only in adapters | ✅ |
| VI. Test-First & Security Testing | Tests written first; no real provider calls in unit/contract tests; redaction and missing-secret tests; CI runs ruff, mypy, pytest, bandit, pip-audit | ✅ |
| VII. Safe Observability | JSON logs to stdout with redaction filter; no tracebacks/secrets in user-facing errors; prompt logging N/A | ✅ |
| Workflow: one spec, one branch | Work on `001-docker-image` only | ✅ |

**Gate result (pre-research)**: PASS. **Gate result (post-design)**: PASS — the design artifacts
add no violations.

### Threat Model (Principle I)

| Asset | Threat | Mitigation |
|-------|--------|------------|
| OpenAI / Anthropic API keys | Baked into image via `COPY .`, `ARG`, or `ENV` | Allowlist `.dockerignore`; no secret `ARG`/`ENV` in Dockerfile; container test greps all layers + `docker history` + labels; Trivy secret scanner |
| API keys at run time | Printed in logs / exceptions | `SecretStr`; logging redaction filter; error messages name the setting, never the value |
| Published image | Known CVEs in base or deps | Digest-pinned slim base; Trivy gate (CRITICAL/HIGH, fixable) before push |
| Host running the container | Container breakout / privilege escalation | Non-root UID 10001; `--read-only`, `--cap-drop ALL`, `--security-opt no-new-privileges` documented as the standard run command |
| Supply chain | Tampered/typosquat dependency | `uv.lock` with hashes; `uv sync --frozen`; `pip-audit` in CI |

Trust boundaries: maintainer host ↔ container (env vars only) ↔ LLM provider (TLS, SDK defaults,
certificate verification never disabled).

## Project Structure

### Documentation (this feature)

```text
specs/001-docker-image/
├── plan.md              # This file
├── research.md          # Phase 0 output
├── data-model.md        # Phase 1 output
├── quickstart.md        # Phase 1 output
├── contracts/
│   └── container-interface.md   # Env vars, exit codes, signals, logs, image metadata
└── tasks.md             # Phase 2 output (/speckit-tasks — not created here)
```

### Source Code (repository root)

```text
Dockerfile                     # multi-stage: uv builder → python slim runtime, non-root
.dockerignore                  # deny-all + allowlist
.env.example                   # placeholder-only settings template
Makefile                       # build / run / scan / push / check targets
pyproject.toml                 # project metadata, version, deps, tool config
uv.lock
.pre-commit-config.yaml        # ruff, gitleaks
.github/workflows/ci.yml       # lint, types, tests, bandit, pip-audit, gitleaks, image build + Trivy (no push)
docs/docker.md                 # build / run / tag / scan / push guide (FR-014)

src/entrepataseturnos_agent/
├── __init__.py                # __version__ from package metadata
├── __main__.py                # entry point: python -m entrepataseturnos_agent
├── config.py                  # Settings (pydantic-settings, SecretStr), validation
├── log.py                     # JSON formatter + secret redaction filter
├── lifecycle.py               # startup, readiness, signal handling, exit codes
└── llm/
    ├── __init__.py            # provider factory
    ├── port.py                # LLMProvider protocol + normalized errors
    ├── openai_adapter.py
    └── anthropic_adapter.py

tests/
├── unit/                      # config, redaction, lifecycle
├── contract/                  # adapters vs. faked HTTP responses
└── container/                 # image inspection + run tests (pytest -m container)
```

**Structure Decision**: Single Python project with a `src/` layout. Container assets live at the
repository root, where the build context starts. The `llm/` port/adapter split satisfies
Principle V from the first commit, so later agent features plug in without touching provider SDKs.

## Complexity Tracking

No constitution violations. Two scope notes:

| Item | Why Needed | Simpler Alternative Rejected Because |
|------|------------|-------------------------------------|
| Bootstrap Python package inside a packaging feature | The image needs something to run, and the spec requires startup validation (FR-007) | An empty placeholder image could not show fail-fast config, credential checks, or graceful stop |
| CI workflow (checks only, no publishing) | Principle VI requires CI gates to block merges; FR-010 requires a scan gate | Local-only checks cannot block a merge; publishing stays manual as the spec states |
