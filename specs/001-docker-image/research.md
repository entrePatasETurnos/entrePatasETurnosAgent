# Research: Containerized Agent Image

All Technical Context items are resolved; none remain marked NEEDS CLARIFICATION.

## R1. Base image

- **Decision**: Builder `ghcr.io/astral-sh/uv:python3.12-bookworm-slim`. Runtime
  `python:3.12-slim-bookworm`. Pin both by `@sha256` digest; resolve digests during implementation
  with `docker buildx imagetools inspect` and record them in the Dockerfile.
- **Rationale**: Official images, small size, published for both amd64 and arm64, and regularly
  patched. A digest pin makes builds reproducible and blocks silent upstream changes.
- **Alternatives considered**: Distroless Python (`gcr.io/distroless/python3`) gives a smaller
  attack surface but ships Debian's Python rather than 3.12 and has no shell for debugging.
  Alpine (musl) causes wheel incompatibilities and slow source builds. Chainguard images are
  attractive but tie the project to a vendor tag policy. Revisit distroless once the dependency
  set stabilizes.

## R2. Dependency installation and build stages

- **Decision**: Use a multi-stage build. In the builder stage, run `uv sync --frozen --no-dev
  --no-editable` into `/app/.venv` with a cache mount, copying `pyproject.toml` + `uv.lock` first
  so the layer caches well. The runtime stage copies only `/app/.venv`; it gets no uv, no
  compilers, and no source tree beyond the installed package.
- **Rationale**: The image holds only what is needed to run the agent (FR-009). `--frozen` with
  the hashed lock file defends the supply chain.
- **Alternatives considered**: A single stage with `pip install` leaves build tooling in the
  image. Poetry export is slower, and uv is already the constitution's preferred tool.

## R3. Keeping secrets out of the image

- **Decision**: Use an allowlist `.dockerignore`: start with `*`, then re-include only
  `pyproject.toml`, `uv.lock`, `README.md`, and `src/`. Never declare secrets as `ARG` or `ENV`.
  Secrets reach the container only through `docker run --env-file .env` (or the orchestrator's
  secret mechanism). Verify with container tests (search exported layers, `docker history
  --no-trunc`, and `docker inspect` labels/env for key patterns) plus `trivy image --scanners
  secret`.
- **Rationale**: A denylist breaks the moment someone adds `.env.local` or `secrets.json`; an
  allowlist fails safe (FR-004, FR-005). Build args show up in image history.
- **Alternatives considered**: BuildKit `--secret` mounts are unnecessary, because no secret is
  needed at build time. Baking keys into the image is forbidden by Principle II.

## R4. Non-root and runtime hardening

- **Decision**: Create the system user `agent` (UID/GID 10001, no login shell, no home
  directory writes needed) and set `USER 10001:10001`. Set `PYTHONDONTWRITEBYTECODE=1` and
  `PYTHONUNBUFFERED=1`. The documented run command adds `--read-only --cap-drop ALL --security-opt
  no-new-privileges --tmpfs /tmp`.
- **Rationale**: Meets FR-008 and Principle I. Using a numeric UID lets Kubernetes enforce
  `runAsNonRoot`.

## R5. Signal handling / PID 1

- **Decision**: Use the exec-form `ENTRYPOINT ["python", "-m", "entrepataseturnos_agent"]`. The
  application installs SIGTERM/SIGINT handlers that set a shutdown event, log `agent.stopping`,
  and exit 0 within the 10 s budget. Set `STOPSIGNAL SIGTERM`.
- **Rationale**: Python as PID 1 ignores SIGTERM unless a handler is installed. An explicit
  handler is testable and needs no extra binary (FR-012, SC-006). The agent spawns no
  subprocesses, so zombie reaping (tini) is not required yet. If later features add subprocesses
  (for example stdio MCP servers), add `tini` then.
- **Alternatives considered**: `tini`/`dumb-init` would add a dependency without current need.
  `docker run --init` depends on how the user runs the container.

## R6. Configuration and fail-fast validation

- **Decision**: Use a `pydantic-settings` `Settings` class read from environment variables only;
  the app never reads `.env` from inside the container. `LLM_PROVIDER` ∈ {`openai`, `anthropic`}
  (default `openai`). The key for the selected provider is required; the other is optional.
  Keys are `SecretStr`. On a validation error, log `config.invalid` with the field **names**
  only and exit with code 2.
- **Rationale**: Covers FR-007, SC-005, and the spec edge case where only one provider key is
  present. Reading only the environment keeps the container's behaviour identical under
  Docker, Compose, or Kubernetes.
- **Naming**: The user said "OPEN_API token". Use the SDK-standard `OPENAI_API_KEY` (as assumed
  in the spec). Do not support the alias `OPEN_API_KEY`, because silent aliases hide typos;
  instead, the startup error names the expected variable.

## R7. Credential verification at startup

- **Decision**: After config validation, call `LLMProvider.verify_credentials()` on the selected
  adapter. The call is a lightweight authenticated metadata request (list models) that consumes
  no tokens, with a 10 s timeout and at most 2 retries with exponential backoff, and only for
  network/5xx errors. An authentication failure maps to exit code 3; the provider being
  unreachable maps to exit code 4. `AGENT_VERIFY_CREDENTIALS=false` skips the check (offline
  smoke tests).
- **Rationale**: Covers the spec edge case "invalid or revoked key" and the Story 1 independent
  test. It fails closed per Principle I.
- **Alternatives considered**: A real completion request costs tokens and is non-deterministic.
  Skipping verification would only surface a bad key on the first user request.

## R8. Logging and redaction

- **Decision**: Use stdlib `logging` with a JSON formatter that writes one object per line to
  stdout (fields `ts`, `level`, `event`, `correlation_id`, `version`, plus extra fields), and a
  redaction filter that masks known secret values and patterns (`sk-…`, `sk-ant-…`, `Bearer …`).
  User-facing error output never includes tracebacks; an unexpected exception logs the event
  `agent.crashed` with the exception type only and exits 1.
- **Rationale**: Covers FR-013 and Principle VII without adding a dependency.
- **Alternatives considered**: `structlog` is a good option once the agent grows; deferred.

## R9. Multi-architecture build and tagging

- **Decision**: Use `docker buildx build --platform linux/amd64,linux/arm64`. Tags are
  `entrepataseturnos/entrepataseturnos-agent:<version>`, where the version comes from
  `pyproject.toml`, plus `:latest`; publishing never overwrites an existing version tag. Add OCI
  labels (`org.opencontainers.image.title`, `.version`, `.revision` = git SHA, `.source`,
  `.created`). Build with `--provenance=true --sbom=true` attestations. Makefile targets wrap
  these commands.
- **Rationale**: Covers FR-002, FR-003, FR-011, and SC-004. Attestations support future
  supply-chain checks.

## R10. Vulnerability gate

- **Decision**: Run `trivy image --severity CRITICAL,HIGH --ignore-unfixed --exit-code 1
  --scanners vuln,secret` on the locally loaded image before `make push`. `make push` depends on
  `make scan`, and CI runs the same scan on every PR.
- **Rationale**: Covers FR-010 and SC-003. Trivy is free, works offline once the database is
  cached, and also scans for secrets.
- **Alternatives considered**: Docker Scout requires a Docker account and has limits in the
  free tier. Grype is equivalent; Trivy was chosen for its secret scanner.

## R11. CI scope

- **Decision**: Add `.github/workflows/ci.yml` triggered on PRs and pushes to `main`. It runs
  ruff, mypy, pytest (unit + contract), bandit, pip-audit, and gitleaks, then builds the image
  (amd64 only, for speed) and runs the container tests and Trivy. It never pushes. Third-party
  actions are pinned by commit SHA.
- **Rationale**: Principle VI requires CI gates that block merges. Publishing stays manual, per
  the spec's assumption.

## Implementation notes (deviations found during /speckit-implement)

- **R1/R10: OS security updates in the runtime stage.** Both `python:3.12-slim-bookworm` and
  `-trixie` lagged Debian security fixes (PAM, zstd, zlib, OpenSSL: fixable HIGH CVEs), which
  failed the FR-010 gate. The runtime stage now runs `apt-get upgrade` before adding the user.
  The trade-off is that builds are slightly less reproducible than a digest pin alone; the gate
  outcome takes priority (Principle I).
- **R10: Trivy secret false positives.** Docstrings in the anthropic SDK contain the literal
  `{"type": "service_account"}`, which trips the `gcp-service-account` rule. Trivy matches
  allow-rule regexes against the detected secret only, so `trivy-secret.yaml` allows those
  exact files (reviewed for anthropic 2.17.0) plus third-party `.pyc` bytecode, whose sources
  are still scanned. A dependency update that moves the text fails the scan again (fail
  closed).
- **Docker Desktop without folder sharing.** Bind-mounting the project folder can be denied.
  The containerized Trivy and gitleaks fallbacks therefore receive their input on stdin (the
  Trivy config file, and a `git bundle` of the history) instead of a mount.
- **Multi-platform builds** need a `docker-container` buildx builder; `make builder` creates
  `entrepataseturnos-multiarch` on first use.
- **SDK HTTP client.** openai 3.x and anthropic 2.x are built on `httpx2`, not `httpx`. The
  adapters and the contract-test harness use `httpx2.MockTransport`, and `httpx2` is declared
  as a direct dependency.
- **Tests layout.** The adapter contract tests are one parametrized module
  (`tests/contract/test_adapters.py`) that runs the same contract against both providers,
  instead of two per-provider files.
