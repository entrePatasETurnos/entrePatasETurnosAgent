# Research: CI Pipeline that Publishes the Agent Image and Requests Deployment

All unknowns from the Technical Context are resolved below. The reference implementation is
`entrePatasETurnosAPI/.github/workflows/ci.yml` (its specs 010 and 011); the deployment side is
`deployEntrePatasETurnos/.github/workflows/cd.yaml`.

## R1. How to build a multi-platform image once and publish exactly those bytes

**Decision**: The `image` job builds `linux/amd64,linux/arm64` once with Buildx into an **OCI
archive** (`outputs: type=oci,dest=/tmp/image.oci.tar`), checksums it, and uploads it as an
artifact. The `publish` job re-verifies the checksum and copies the archive to Docker Hub with
`skopeo copy --all --preserve-digests oci-archive:/tmp/image.oci.tar docker://<image>:sha-<sha>`.

**Rationale**: The API pipeline exports with `type=docker`, but the Docker exporter cannot hold a
multi-platform index, and feature 001 promises amd64 + arm64 (its SC-004). An OCI archive holds the
whole index. `skopeo --all` pushes every platform plus the index; `--preserve-digests` makes the
copy fail instead of silently re-encoding, so the digest pushed is the digest that was built and
scanned (FR-006). `skopeo` is preinstalled on the GitHub `ubuntu-latest` image, so no new
third-party action sits next to the registry credential; the step checks it is present and fails
clearly if not. It reads the credentials `docker/login-action` writes to `~/.docker/config.json`.

**Alternatives considered**:
- `type=docker` + `docker load` / `docker push` (API style): single-platform only; would drop arm64.
- Rebuild with `push: true` in the publish job: a second build is not the scanned image.
- Push by digest to a staging repository and promote it: needs registry credentials in the build
  job, breaking FR-016.
- `crane` / `regctl`: equivalent, but must be downloaded next to a credential; skopeo is on the
  runner already.

## R2. How to scan and test the bytes that will be published

**Decision**: In the `image` job, after building the archive, each platform is extracted from the
archive into the local Docker daemon (`skopeo copy --override-arch <arch>
oci-archive:… docker-daemon:local/entrepataseturnos-agent:<arch>`) and scanned with the existing
`make scan IMAGE=local/entrepataseturnos-agent VERSION=<arch>`. The container tests
(`uv run pytest -m container`) run as today; they build their own decoy image to check the build
context and Dockerfile, not the published image.

**Rationale**: Reusing `make scan` keeps one definition of the scan gate (severity, fixable-only,
secret config) for local and CI. Extracting from the archive means the scanner sees the layers
that will be pushed, for both architectures. Trivy scans an arm64 image's files without running
it, so no emulation is needed.

**Alternatives considered**: a separate `--load` amd64 build for scanning (different bytes from
what is pushed; arm64 unscanned); Trivy directly on the OCI archive (platform selection inside an
archive is not documented reliably).

## R3. Tags and immutability

**Decision**: `sha-<full 40-character commit id>` and `latest`. Before pushing, the publish job
checks whether `sha-<sha>` exists (`skopeo inspect --raw`). If it exists it reads that digest,
pushes nothing, and leaves `latest` alone (FR-008). Otherwise it pushes `sha-<sha>`, then points
`latest` at the same index with `skopeo copy --all --preserve-digests
docker://<image>:sha-<sha> docker://<image>:latest`. The digest is read back from the registry
(`skopeo inspect --raw docker://<image>:sha-<sha> | sha256sum`) and checked against the
archive's index digest (FR-009).

**Rationale**: The deployment's catch-up looks for the newest `sha-` tag of each component, and a
re-published `sha-` tag would make an old commit look newest (the 2026-10-05 incident recorded in
the API workflow). The project version tag stays with the manual `make push`, so the two paths
never write the same tag.

**Alternatives considered**: version tag from `pyproject.toml` in CI (collides with `make push`
and its `guard-version`; not what the deployment's catch-up reads); short sha (the API and the
deployment use the full sha).

## R4. Deployment handoff

**Decision**: Copy the API's `deploy` job unchanged in behaviour: `permissions: {}`, `gh api`
`workflow_dispatch` to `${DEPLOY_REPOSITORY}/actions/workflows/${DEPLOY_WORKFLOW}/dispatches` with
`ref: main` and the five string inputs `image`, `tag`, `digest`, `revision`, `run_url`, built
with `jq`; re-enable `cd.yaml` and `watchdog.yml` first (warning only); retry `000|429|5xx` up to
three attempts with 5 s / 15 s delays; distinct errors for 401, 403, 404, 422.

**Rationale**: `workflow_dispatch` needs only *Actions: read and write* on one repository, while
`repository_dispatch` needs *Contents: write*, which could rewrite the deployment workflow
(FR-011). The deployment workflow already validates these five inputs.

**Known cross-repository gap**: `cd.yaml` accepts a handoff only for images it knows
(`-api`, `-web`, `-site`) and fails the signal job with "not a deployable component" otherwise.
The dispatch itself returns 204 (inputs are valid), so this pipeline reports "requested" and the
refusal appears in the deployment repository's run. Adding an `agent` component there is a
separate feature in `deployEntrePatasETurnos` (see `contracts/deployment-handoff.md` §D).

## R5. Job layout and credentials

**Decision**: Seven jobs, as in the API: `gate` → `checks` and `tests` (parallel) → `image` →
`publish` → `deploy`, plus `summary` (`if: always()`). Workflow default `permissions: contents:
read`. Registry secrets are referenced only in `gate` (emptiness test) and `publish`; the dispatch
token only in `gate` and `deploy`. The API's `native` job has no equivalent (Python, no native
compilation), so `checks` takes its place as a second verification box.

**Rationale**: One box per concern, fail-fast configuration check, and least privilege per job.
`checks` and `tests` both depend only on `gate`, so they run in parallel; `image` needs both.

**Alternatives considered**: keep `make check` as one step (one red box for six different
failures; harder to read); run `checks` after `tests` (slower, no benefit).

## R6. Checks and test reporting

**Decision**: `checks` runs ruff check, ruff format check, mypy, bandit, pip-audit and gitleaks as
separate steps. Gitleaks moves into a new Makefile target `secrets-scan`, which `make check` calls,
so local and CI use one definition. `tests` runs `uv run pytest --junitxml=…` and derives
`passed (N tests, F failures, E errors[, S skipped])` from the JUnit report, as the API does from
Surefire.

**Rationale**: Mirrors the API's step-per-gate readability and its "counts from the report, not
the exit code" rule (FR-020).

## R7. Pinned actions

**Decision**: Reuse the exact commit pins the API and this repository already use:
`actions/checkout@3d3c42e…` (v7.0.1), `astral-sh/setup-uv@36300ba…` (v10.4.2),
`docker/setup-qemu-action@99012661954931238ded8c8b007157a8430204e1` (v4.4.0, new),
`docker/setup-buildx-action@37fe631…` (v4.3.0), `docker/build-push-action@53b7df9…` (v7.3.0),
`actions/upload-artifact@043fb46…` (v7.0.1), `actions/download-artifact@3e5f45b…` (v8.0.1),
`docker/login-action@dbcb813…` (v4.6.0).

**Rationale**: FR-018. QEMU is needed because the arm64 half of the build runs `uv sync` inside an
arm64 stage on an amd64 runner.

## Implementation notes (2026-12-07)

- **OCI layout verified locally**: a Buildx `type=oci` multi-platform export with provenance and SBOM
  writes `index.json` with exactly one entry, the nested image index (amd64, arm64, two attestation
  manifests). `skopeo inspect --raw oci-archive:…` returns that index, and its sha256 equals the
  digest declared in `index.json`. `--override-arch arm64` selects the arm64 manifest. The `image`
  job asserts both facts instead of assuming them.
- **Registry probe fails closed**: the publish job treats `sha-<sha>` as absent only on an explicit
  "manifest unknown"/"not found"; any other `skopeo inspect` error stops the run (the API's
  `docker manifest inspect` treated every failure as absent).
- **`latest` moves only after the digest check**, so a mismatch never moves it.
- **Not yet verified on a real runner**: `skopeo` being present on `ubuntu-latest` (the steps fail
  with an explicit error if not), arm64 build time under QEMU, and the end-to-end publish/dispatch.
- **actionlint** is run locally through the `rhysd/actionlint:1.7.12` image on stdin
  (`docker run --rm -i rhysd/actionlint:1.7.12 -no-color -stdin-filename .github/workflows/ci.yml - < .github/workflows/ci.yml`),
  which needs no Docker file sharing.
