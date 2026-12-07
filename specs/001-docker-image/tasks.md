---

description: "Task list for the Containerized Agent Image feature"
---

# Tasks: Containerized Agent Image

**Input**: Design documents from `specs/001-docker-image/`

**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/container-interface.md, quickstart.md

**Tests**: Included. Constitution Principle VI requires test-first development and mandatory
security tests (missing secrets, redaction, no secrets in the image).

**Organization**: Tasks are grouped by user story. Phases follow priority: US1 (P1), US3 (P1,
security), then US2 (P2). Publishing (US2) depends on the scan gate built in US3.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Can run in parallel (different files, no dependencies on incomplete tasks)
- **[Story]**: The user story from spec.md the task serves (US1, US2, US3)

## Path Conventions

Single project: `src/entrepataseturnos_agent/`, `tests/` and container assets at the repository
root (see plan.md › Project Structure). Image name: `entrepataseturnos/entrepataseturnos-agent`.

---

## Phase 1: Setup (Shared Infrastructure)

**Purpose**: Project initialization and tooling

- [X] T001 Create `pyproject.toml` at repo root: project name `entrepataseturnos-agent`, version `0.1.0`, `requires-python = ">=3.12"`, src layout package `entrepataseturnos_agent`, runtime deps `pydantic>=2`, `pydantic-settings`, `openai`, `anthropic`; dev dependency group `pytest`, `ruff`, `mypy`, `bandit`, `pip-audit`, `pre-commit`; a `[project.scripts]` entry `entrepataseturnos-agent = "entrepataseturnos_agent.__main__:main"`; ruff config (line-length 100, rules E,F,I,B,S,UP); `[tool.mypy] strict = true`; pytest markers `container` (requires Docker), and default `addopts = "-m 'not container'"`
- [X] T002 Generate the lock file `uv.lock` with `uv lock` (hashes included) and commit it
- [X] T003 [P] Create package skeleton: `src/entrepataseturnos_agent/__init__.py` exposing `__version__` via `importlib.metadata.version("entrepataseturnos-agent")`, plus empty `src/entrepataseturnos_agent/llm/__init__.py`, `tests/unit/__init__.py`, `tests/contract/__init__.py`, `tests/container/__init__.py`, `tests/conftest.py`
- [X] T004 [P] Create `.pre-commit-config.yaml` with hooks: ruff (lint + format) and gitleaks (`protect --staged`), with revs pinned to exact versions
- [X] T005 [P] Verify `.gitignore` ignores `.env`, `.env.*` and re-includes `!.env.example`; add the missing patterns if needed (keep existing entries)

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: Security-critical pieces every story relies on. No image may be built before T006.

**⚠️ CRITICAL**: No user story work can begin until this phase is complete

- [X] T006 Create allowlist `.dockerignore` at repo root: first line `*`, then re-include only `!pyproject.toml`, `!uv.lock`, `!README.md`, `!src/`, then re-exclude `src/**/__pycache__` and `src/**/*.pyc` (research.md R3; FR-005)
- [X] T007 [P] Write failing unit tests in `tests/unit/test_log.py`: JSON Lines output to stdout with fields `ts`, `level`, `event`, `correlation_id`, `version`; redaction masks registered secret values and the patterns `sk-…`, `sk-ant-…`, `Bearer …` in message and extra fields; exception logging emits only `error_type` (class name) and never a traceback
- [X] T008 Implement `src/entrepataseturnos_agent/log.py`: `configure_logging(level, secrets)` installing a JSON formatter writing to `sys.stdout`, a per-process `correlation_id` (uuid4), and a `RedactionFilter` that masks registered secret values and the patterns above with `***`; make T007 pass (research.md R8; FR-013; Principle VII)
- [X] T009 [P] Write failing contract tests in `tests/contract/test_llm_port.py` defining the `LLMProvider` protocol behaviour (from data-model.md): `name` ∈ {`openai`, `anthropic`}; `verify_credentials()` returns on success, raises `ProviderAuthError` for a rejected key, raises `ProviderUnavailableError` for timeout/network/5xx after retries
- [X] T010 Implement `src/entrepataseturnos_agent/llm/port.py`: `LLMProvider` `Protocol`, plus exceptions `ProviderAuthError` and `ProviderUnavailableError` (with `attempts: int`); exception messages never include key material

**Checkpoint**: Foundation ready. Secrets cannot enter the build context, and logging is redacted.

---

## Phase 3: User Story 1 - Build and run the agent as a container locally (Priority: P1) 🎯 MVP

**Goal**: One command builds the image, and one command runs it with `.env`. The agent validates
settings, verifies the key, reports ready, and stops gracefully.

**Independent Test**: From a clean clone plus `.env`, `make build && make run` shows
`agent.starting` → `provider.verifying` → `agent.ready`; Ctrl-C exits 0 within 10 s; running
without a key exits 2 within 5 s naming `OPENAI_API_KEY` (quickstart.md steps 1–4).

### Tests for User Story 1 ⚠️

> Write these tests FIRST and confirm they FAIL before implementation

- [X] T011 [P] [US1] Write failing tests in `tests/unit/test_config.py` for `Settings`, quoting data-model.md: `LLM_PROVIDER` "enum `openai` | `anthropic`", default `openai`, "case-insensitive; unknown value → config error"; `OPENAI_API_KEY` required "if provider = `openai`", `ANTHROPIC_API_KEY` required "if provider = `anthropic`", both "non-empty, no surrounding whitespace"; `AGENT_VERIFY_CREDENTIALS` bool default `true`; `LOG_LEVEL` "enum `DEBUG`..`CRITICAL`", default `INFO`, "unknown → config error"; `repr(settings)` and `str(settings)` never contain key values; validation errors list env-var names only
- [X] T012 [P] [US1] Write failing contract tests in `tests/contract/test_openai_adapter.py` and `tests/contract/test_anthropic_adapter.py` using faked HTTP transports (no real network): 200 → success; 401/403 → `ProviderAuthError`; timeout/connection error/5xx → retried at most 2 times with backoff, then `ProviderUnavailableError(attempts=3)`; 10 s timeout configured; the key never appears in raised messages
- [X] T013 [P] [US1] Write failing tests in `tests/unit/test_lifecycle.py` covering the state machine in data-model.md and the exit codes in contracts/container-interface.md: missing key → event `config.invalid` with `missing: ["OPENAI_API_KEY"]` and exit 2; auth error → `provider.auth_failed`, exit 3; unavailable → `provider.unavailable` with `attempts`, exit 4; `AGENT_VERIFY_CREDENTIALS=false` → `provider.verify_skipped` (WARNING) then `agent.ready`; SIGTERM/SIGINT while READY → `agent.stopping` (with `signal`), `agent.stopped`, exit 0 within 10 s; unexpected exception → `agent.crashed` with `error_type`, exit 1

### Implementation for User Story 1

- [X] T014 [US1] Implement `src/entrepataseturnos_agent/config.py`: `Settings(BaseSettings)` reading environment variables only (no `env_file`), fields per data-model.md with `SecretStr` keys, a model validator requiring the selected provider's key, and a `load_settings()` that returns settings or raises `ConfigError(missing: list[str], invalid: list[str])` holding names only; make T011 pass (research.md R6)
- [X] T015 [P] [US1] Implement `src/entrepataseturnos_agent/llm/openai_adapter.py`: `OpenAIProvider` implementing `verify_credentials()` with the official `openai` SDK's models list call, `timeout=10`, SDK retries disabled in favour of explicit backoff (max 2 retries, network/5xx only), mapping errors to the port exceptions; the only module importing `openai`; make the OpenAI part of T012 pass (research.md R7)
- [X] T016 [P] [US1] Implement `src/entrepataseturnos_agent/llm/anthropic_adapter.py`: `AnthropicProvider` with the same behaviour using the official `anthropic` SDK's models list call; the only module importing `anthropic`; make the Anthropic part of T012 pass
- [X] T017 [US1] Implement the provider factory `create_provider(settings) -> LLMProvider` in `src/entrepataseturnos_agent/llm/__init__.py`, passing only the matching provider's key (no cross-provider forwarding, Principle II)
- [X] T018 [US1] Implement `src/entrepataseturnos_agent/lifecycle.py`: `run() -> int` executing STARTING → VERIFYING → READY → STOPPING → STOPPED, installing SIGTERM/SIGINT handlers that set a `threading.Event`, emitting the lifecycle events in contracts/container-interface.md, returning exit codes 0/1/2/3/4, and catching unexpected exceptions without printing tracebacks; make T013 pass (research.md R5)
- [X] T019 [US1] Implement `src/entrepataseturnos_agent/__main__.py`: `main()` that configures logging (registering secret values for redaction once settings load) and calls `sys.exit(lifecycle.run())`
- [X] T020 [US1] Create `.env.example` at repo root listing `LLM_PROVIDER=openai`, `OPENAI_API_KEY=replace-me`, `ANTHROPIC_API_KEY=`, `AGENT_VERIFY_CREDENTIALS=true`, `LOG_LEVEL=INFO`, with a comment per line and a header warning never to commit real values (FR-006)
- [X] T021 [US1] Resolve current digests with `docker buildx imagetools inspect` for `ghcr.io/astral-sh/uv:python3.12-bookworm-slim` and `python:3.12-slim-bookworm`, and record them for T022 (research.md R1)
- [X] T022 [US1] Create a multi-stage `Dockerfile` at repo root: builder `FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim@sha256:<digest>` with `ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy`; copy `pyproject.toml uv.lock README.md` first, then `uv sync --frozen --no-dev --no-install-project` with a cache mount; copy `src/`, then `uv sync --frozen --no-dev --no-editable`. Runtime `FROM python:3.12-slim-bookworm@sha256:<digest>`: create group/user `agent` with UID/GID 10001 and shell `/usr/sbin/nologin`; `COPY --from=builder --chown=root:root /app/.venv /app/.venv`; set `ENV PATH=/app/.venv/bin:$PATH PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1`; `WORKDIR /app`; `USER 10001:10001`; `STOPSIGNAL SIGTERM`; `ENTRYPOINT ["python", "-m", "entrepataseturnos_agent"]`. No secret `ARG`/`ENV`, no `COPY . .` (research.md R2, R4; FR-001, FR-008, FR-009)
- [X] T023 [US1] Create a `Makefile` with variables `IMAGE ?= entrepataseturnos/entrepataseturnos-agent`, `VERSION` parsed from `pyproject.toml`, `REVISION` = `git rev-parse --short HEAD`. Targets: `build` (`docker buildx build --load` for the host platform with OCI labels `org.opencontainers.image.title/version/revision/source/created`, tags `$(IMAGE):$(VERSION)` and `$(IMAGE):latest`) and `run` (`docker run --rm --env-file .env --read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges $(IMAGE):$(VERSION)`; fail with a clear message if `.env` is missing)
- [X] T024 [US1] Manually validate quickstart.md steps 1–4 (build, run with `.env`, missing key → exit 2, invalid key → exit 3) and record the results in the PR description

**Checkpoint**: User Story 1 is fully functional. The image builds and runs locally with `.env`.

---

## Phase 4: User Story 3 - Trust that the published image holds no secrets and is hardened (Priority: P1)

**Goal**: Automated proof that the image contains no secrets, runs as non-root, and passes a
vulnerability gate.

**Independent Test**: With a decoy `.env` containing `OPENAI_API_KEY=sk-decoy-...` present at
build time, `make verify-image` passes: no decoy value in any layer, history, or label; `id`
returns uid 10001; `make scan` exits 0 (quickstart.md steps 5–7).

### Tests for User Story 3 ⚠️

- [X] T025 [P] [US3] Write `tests/container/test_image_secrets.py` (marker `container`): a fixture writes decoy `.env`, `.env.local`, and `.env.production` files containing a unique token, builds the image with a test tag, then deletes the decoys. Assert: `docker save` → every layer tar contains no `.env*` path and no decoy token; `docker history --no-trunc` and `docker inspect` (Env, Labels) contain no decoy token and no `API_KEY` value; no `.git`, `tests`, or `specs` paths exist in the image (FR-004, FR-005, SC-002)
- [X] T026 [P] [US3] Write `tests/container/test_image_runtime.py` (marker `container`): `docker run --entrypoint id` prints `uid=10001`; the container started with `--read-only --cap-drop ALL --security-opt no-new-privileges` and `AGENT_VERIFY_CREDENTIALS=false` plus a dummy key reaches `agent.ready`; `docker stop` → exit 0 within 10 s with `agent.stopped` logged; running with no env → exit 2 within 5 s, and the output contains no traceback (FR-007, FR-008, FR-012, SC-005, SC-006)

### Implementation for User Story 3

- [X] T027 [US3] Add Makefile targets `scan` (`trivy image --severity CRITICAL,HIGH --ignore-unfixed --exit-code 1 --scanners vuln,secret $(IMAGE):$(VERSION)`) and `verify-image` (`uv run pytest -m container` followed by `scan`) in `Makefile` (research.md R10; FR-010)
- [X] T028 [US3] Fix any findings from T025–T027 (for example, adjust `.dockerignore` or base image digests) until `make verify-image` passes; record the Trivy summary in the PR description

**Checkpoint**: US1 and US3 work. The image is proven secret-free and hardened.

---

## Phase 5: User Story 2 - Publish the image to the registry (Priority: P2)

**Goal**: A guarded, multi-architecture push to `entrepataseturnos/entrepataseturnos-agent` with
an immutable version tag plus `latest`.

**Independent Test**: `make push` publishes; `docker buildx imagetools inspect` lists
`linux/amd64` and `linux/arm64`; pulling on another host and running with `.env` gives the same
behaviour as US1; a second `make push` of the same version is refused (quickstart.md steps 8–9).

### Implementation for User Story 2

- [X] T029 [US2] Add Makefile target `guard-version` in `Makefile` that runs `docker buildx imagetools inspect $(IMAGE):$(VERSION)` and fails with "version $(VERSION) already published; bump pyproject.toml version" if the tag exists (FR-003)
- [X] T030 [US2] Add Makefile target `push` in `Makefile` depending on `guard-version` and `scan`: `docker buildx build --platform linux/amd64,linux/arm64 --provenance=true --sbom=true` with the same OCI labels as `build`, tags `$(IMAGE):$(VERSION)` and `$(IMAGE):latest`, and `--push`; refuse to run if the git working tree is dirty (research.md R9; FR-002, FR-011)
- [X] T031 [US2] Add Makefile target `multiarch-check` in `Makefile` that builds both platforms without pushing (`--platform linux/amd64,linux/arm64`, no `--load`), to prove arm64/amd64 builds succeed before publishing (SC-004)
- [ ] T032 [US2] After `docker login`, run `make push` for version `0.1.0`, then validate quickstart.md steps 8–9 (manifest platforms, pull-and-run on a clean host); record the results in the PR description

**Checkpoint**: All user stories work independently.

---

## Phase 6: Polish & Cross-Cutting Concerns

**Purpose**: Documentation, CI gates (Principle VI), and final validation

- [X] T033 [P] Write `docs/docker.md`: prerequisites, creating `.env` from `.env.example`, `make build`/`run`/`scan`/`verify-image`/`push`, the hardened `docker run` flags, the env-var table, exit codes, and key rotation steps (link to specs/001-docker-image/contracts/container-interface.md) (FR-014)
- [X] T034 [P] Update `README.md` with a short "Run with Docker" section linking to `docs/docker.md`
- [X] T035 [P] Add a Makefile target `check` in `Makefile`: `uv run ruff check . && uv run ruff format --check . && uv run mypy src && uv run pytest && uv run bandit -r src && uv run pip-audit && gitleaks detect --no-banner`
- [X] T036 Create `.github/workflows/ci.yml`, triggered on `pull_request` and `push` to `main`, with `permissions: contents: read`. Job `checks` sets up uv/Python 3.12 and runs the same commands as `make check`. Job `image` builds linux/amd64 with `--load`, runs `uv run pytest -m container`, then runs Trivy with `--exit-code 1`. Never log in to a registry or push; pin all third-party actions by full commit SHA (research.md R11)
- [X] T037 Run `make check` and `make verify-image` locally; fix all findings
- [ ] T038 Run the full quickstart.md validation (steps 1–10) and confirm SC-001 through SC-006; remove the Sync Impact Report comment from `.specify/memory/constitution.md` if it is still present before the PR is merged

---

## Dependencies & Execution Order

### Phase Dependencies

- **Setup (Phase 1)**: No dependencies
- **Foundational (Phase 2)**: Depends on Setup and BLOCKS all stories (T006 must exist before any `docker build`)
- **US1 (Phase 3)**: Depends on Foundational
- **US3 (Phase 4)**: Depends on US1's Dockerfile and Makefile (T022, T023); the tests (T025, T026) can be written in parallel with US1 implementation
- **US2 (Phase 5)**: Depends on US3's `scan` target (T027), because publishing is gated by the scan
- **Polish (Phase 6)**: T033–T035 can start after US1; T036–T038 come after all stories

### Within Each Story

- Tests are written first and must fail → config/port → adapters → lifecycle → entry point → container assets → validation

### Parallel Opportunities

- Setup: T003, T004, T005
- Foundational: T007 ∥ T009 (then T008, T010)
- US1 tests: T011 ∥ T012 ∥ T013; adapters: T015 ∥ T016
- US3 tests: T025 ∥ T026
- Polish: T033 ∥ T034 ∥ T035

---

## Parallel Example: User Story 1

```bash
# Tests first, together:
Task: "Write failing tests for Settings in tests/unit/test_config.py"
Task: "Write failing adapter contract tests in tests/contract/test_openai_adapter.py and tests/contract/test_anthropic_adapter.py"
Task: "Write failing lifecycle tests in tests/unit/test_lifecycle.py"

# Then both adapters together:
Task: "Implement OpenAIProvider in src/entrepataseturnos_agent/llm/openai_adapter.py"
Task: "Implement AnthropicProvider in src/entrepataseturnos_agent/llm/anthropic_adapter.py"
```

---

## Implementation Strategy

### MVP First (User Story 1 Only)

1. Phase 1 Setup → Phase 2 Foundational
2. Phase 3 (US1): a locally runnable, validated image
3. **STOP and VALIDATE** with quickstart.md steps 1–4

Do not publish the MVP: US3 must pass before any push, because the image must be proven
secret-free first (Principle II).

### Incremental Delivery

1. Setup + Foundational → foundation ready
2. US1 → run locally (MVP)
3. US3 → secrets/hardening proven, scan gate in place
4. US2 → first publish of `0.1.0`
5. Polish → docs + CI, then open the PR from `001-docker-image` to `main`

---

## Notes

- All work stays on branch `001-docker-image` (constitution: one specification, one branch)
- Never create or read the real `.env` in tasks or tests; tests use decoy values only
- Commit after each task or logical group, with gitleaks running in pre-commit
