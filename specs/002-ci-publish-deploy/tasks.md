---

description: "Task list for 002-ci-publish-deploy"
---

# Tasks: CI Pipeline that Publishes the Agent Image and Requests Deployment

**Input**: Design documents from `specs/002-ci-publish-deploy/`

**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/, quickstart.md

**Tests**: No automated test suite was requested. The workflow is validated statically with
`actionlint` and behaviourally by the quickstart scenarios V1–V7, which appear as validation tasks
at the end of each story.

**Organization**: Tasks are grouped by user story. Almost every task edits the single file
`.github/workflows/ci.yml`, so few tasks are marked [P].

**Reference implementation**: `../entrePatasETurnosAPI/.github/workflows/ci.yml` (below: "the API
workflow"). When a task says "carry over", copy that job/step and change only what the task names.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Can run in parallel (different files, no dependencies)
- **[Story]**: Which user story this task belongs to (US1–US5)

---

## Phase 1: Setup (Shared Infrastructure)

**Purpose**: Tooling and pins the workflow needs

- [X] T001 [P] Add a `secrets-scan` target to `Makefile` that runs `$(GITLEAKS_SCAN)` with help text "Secret scan of the full git history (gitleaks)", add it to `.PHONY`, and replace the `$(GITLEAKS_SCAN)` line of the `check` target with `$(MAKE) secrets-scan`
- [X] T002 [P] Resolve the full commit SHA of the latest `docker/setup-qemu-action` release (`gh api repos/docker/setup-qemu-action/releases/latest --jq .tag_name`, then `gh api repos/docker/setup-qemu-action/git/ref/tags/<tag> --jq .object.sha`, dereferencing an annotated tag if `.object.type` is `tag`) and record `sha # vX.Y.Z` in research.md R7 in `specs/002-ci-publish-deploy/research.md`
- [X] T003 [P] Make `actionlint` available locally (`brew install actionlint` or the pinned container `rhysd/actionlint`) and confirm it runs against the current `.github/workflows/ci.yml`

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: Workflow skeleton and the publication decision every job depends on

**⚠️ CRITICAL**: No user story work can begin until this phase is complete

- [X] T004 Replace `.github/workflows/ci.yml` with a skeleton: header comment explaining the pipeline (gate → checks ∥ tests → image → publish → deploy → summary), that the image is built ONCE as a multi-platform OCI archive and pushed unchanged with skopeo (research R1), that only `publish` holds registry credentials and only `deploy` holds the dispatch token, that this supersedes feature 001's "CI never publishes", and a pointer to `specs/002-ci-publish-deploy/`; `name: CI`; triggers `pull_request: branches: [main]`, `push: branches: [main]`, `workflow_dispatch:`; top-level `permissions: contents: read`; `env:` with `IMAGE_ARTIFACT: container-image`, `PLATFORMS: linux/amd64,linux/arm64`, `LOCAL_IMAGE: local/entrepataseturnos-agent`
- [X] T005 Add the `concurrency` block to `.github/workflows/ci.yml` exactly as the API workflow (`group: ${{ github.workflow }}-${{ github.ref }}`, `cancel-in-progress: ${{ github.event_name == 'pull_request' }}`) with its explanatory comment (FR-003)
- [X] T006 Add the `gate` job ("Publication gate", `timeout-minutes: 5`) to `.github/workflows/ci.yml` carrying over the API's "Decide whether this run publishes" step verbatim: outputs `publish` (`true`|`false`) and `reason` (`published` | `skipped (pull request)` | `skipped (ref is not main)`); rule `publish = true` iff `REF == refs/heads/main` and `EVENT` ∈ {`push`, `workflow_dispatch`}; EVENT and REF passed via `env`, never interpolated into the script (FR-002)
- [X] T007 Run `actionlint .github/workflows/ci.yml` and fix every finding

**Checkpoint**: The workflow parses and decides whether a run publishes

---

## Phase 3: User Story 2 - Pull requests are verified but never published (Priority: P1)

**Goal**: Every run (PR or main) runs all quality/security gates and builds + scans the
multi-platform image without any credential. Implemented first because US1 publishes this image.

**Independent Test**: Quickstart V1 and V7 — a PR runs checks, tests and image green, with
publication and deployment skipped; a failing test stops the image stage.

- [X] T008 [US2] Add the `checks` job ("Code checks", `needs: gate`, `timeout-minutes: 15`) to `.github/workflows/ci.yml`: checkout pinned `actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1` with `fetch-depth: 0` (gitleaks scans full history) and `persist-credentials: false`; `astral-sh/setup-uv@36300bab3f61b84e19f32b6bd26b7897f3c7e951 # v10.4.2`; `uv sync --frozen`; then one step each: `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy src tests`, `uv run bandit -q -c pyproject.toml -r src`, `uv run pip-audit --skip-editable`, `make secrets-scan` (FR-004)
- [X] T009 [US2] Add the `tests` job ("Tests", `needs: gate`, `timeout-minutes: 15`, output `verdict`) to `.github/workflows/ci.yml`: same checkout (no `fetch-depth`) and uv setup; `uv run pytest --junitxml=reports/junit.xml`; an `if: always()` "Report the test outcome" step adapted from the API's Python snippet to read `reports/junit.xml` (root may be `<testsuites>` wrapping `<testsuite>` — sum `tests`, `failures`, `errors`, `skipped` over every `testsuite` element) and print `verdict=passed (N tests, F failures, E errors[, S skipped])`, `verdict=FAILED (…)`, or `verdict=not reached` when the file is absent
- [X] T010 [US2] Add the `image` job ("Docker image", `needs: [checks, tests]`, `timeout-minutes: 45`, outputs `sha256` and `index_digest`) to `.github/workflows/ci.yml`, steps 1–4: checkout (`persist-credentials: false`), setup-uv + `uv sync --frozen`, `docker/setup-qemu-action@<sha from T002>`, `docker/setup-buildx-action@37fe631027851001ddb9b187196cc803df7f5f0e # v4.3.0`; then "Container tests" running `uv run pytest -m container` (builds its own decoy image)
- [X] T011 [US2] In the `image` job of `.github/workflows/ci.yml` add "Build the container image" with `docker/build-push-action@53b7df96c91f9c12dcc8a07bcb9ccacbed38856a # v7.3.0`: `context: .`, `platforms: ${{ env.PLATFORMS }}`, `push: false`, `build-args` `VERSION` (read from `pyproject.toml` in a preceding step via `sed -n 's/^version = "\(.*\)"/\1/p' pyproject.toml | head -n 1`), `REVISION=${{ github.sha }}`, `CREATED` (UTC ISO-8601 from a preceding step), `provenance: true`, `sbom: true`, `outputs: type=oci,dest=/tmp/image.oci.tar`; comment that the job holds no credentials and the archive is what gets published (research R1)
- [X] T012 [US2] In the `image` job of `.github/workflows/ci.yml` add "Scan every platform from the archive": `set -euo pipefail`; `command -v skopeo` or `::error::skopeo is not installed on this runner`; for `arch` in `amd64 arm64`: `skopeo copy --override-os linux --override-arch "$arch" oci-archive:/tmp/image.oci.tar "docker-daemon:${LOCAL_IMAGE}:${arch}"` then `make scan IMAGE="$LOCAL_IMAGE" VERSION="$arch"` (research R2; fixable CRITICAL/HIGH or a secret fails the job — FR-005)
- [X] T013 [US2] In the `image` job of `.github/workflows/ci.yml` add "Checksum the image" (id `export`): `sha256=$(sha256sum /tmp/image.oci.tar | cut -d' ' -f1)`; `index_digest` = `sha256:` + sha256 of the `index.json`-referenced top-level index, obtained with `skopeo inspect --raw oci-archive:/tmp/image.oci.tar | sha256sum`; fail unless it matches `^sha256:[0-9a-f]{64}$`; write both to `$GITHUB_OUTPUT`
- [X] T014 [US2] In the `image` job of `.github/workflows/ci.yml` add "Hand the image to the publish job" with `actions/upload-artifact@043fb46d1a93c77aae656e7c1c64a875d1fc6a0a # v7.0.1`, `name: ${{ env.IMAGE_ARTIFACT }}`, `path: /tmp/image.oci.tar`, `if-no-files-found: error`, `retention-days: 1`, with the API's comment about PR artifacts expiring unused
- [X] T015 [US2] Verify no job among `gate` decision step, `checks`, `tests`, `image` references `secrets.` in `.github/workflows/ci.yml` (`grep -n 'secrets\.' .github/workflows/ci.yml` must show only the gate's config-check step, publish and deploy once those exist) and run `actionlint` (FR-016)
- [ ] T016 [US2] Validate: push the branch, open a PR, and confirm quickstart V1 (checks/tests/image green, no publish/deploy) and V7 (temporarily break a unit test in a throwaway commit, confirm image is "not reached", then revert) per `specs/002-ci-publish-deploy/quickstart.md`

**Checkpoint**: PRs are fully verified; nothing can publish yet

---

## Phase 4: User Story 1 - A merge to main publishes the agent image (Priority: P1) 🎯 MVP

**Goal**: Publishing runs push the scanned archive unchanged as `sha-<sha>` + `latest`.

**Independent Test**: Quickstart V3 and V4 — merge publishes both tags with one digest covering
amd64 + arm64; a re-run pushes nothing and leaves `latest` alone.

- [X] T017 [US1] Add the `publish` job ("Docker Hub", `needs: [gate, image]`, `if: needs.gate.outputs.publish == 'true'`, `timeout-minutes: 20`, outputs `digest`, `tags`, `image`, `revision_tag`) to `.github/workflows/ci.yml`: download the artifact with `actions/download-artifact@3e5f45b2cfb9172054b4087a40e8e0b5a5461e7c # v8.0.1` to `/tmp`; carry over the API's "Verify the image is the one this run built" checksum step against `needs.image.outputs.sha256`; log in with `docker/login-action@dbcb813823bdd20940b903addbd779551569679f # v4.6.0` using `secrets.DOCKERHUB_USERNAME` / `secrets.DOCKERHUB_TOKEN`
- [X] T018 [US1] In the `publish` job of `.github/workflows/ci.yml` add "Tag and push" (id `push`, env `DOCKERHUB_IMAGE: ${{ vars.DOCKERHUB_IMAGE }}`, `SHA: ${{ github.sha }}`, `EXPECTED_DIGEST: ${{ needs.image.outputs.index_digest }}`) per `contracts/publication.md`: `revision="${DOCKERHUB_IMAGE}:sha-${SHA}"`; if `skopeo inspect --raw "docker://${revision}"` succeeds → `digest` = sha256 of that raw manifest, validate `^sha256:[0-9a-f]{64}$`, emit `::notice::${revision} is already published (${digest}); not pushing it again, and not moving latest`, `tags="sha-${SHA} (already published)"`; else → `skopeo copy --all --preserve-digests oci-archive:/tmp/image.oci.tar "docker://${revision}"`, then `skopeo copy --all --preserve-digests "docker://${revision}" "docker://${DOCKERHUB_IMAGE}:latest"`, read `digest` back as sha256 of `skopeo inspect --raw "docker://${revision}"`, fail with `::error::` unless it equals `EXPECTED_DIGEST` (FR-006, FR-009), `tags="sha-${SHA}, latest"`; write `digest`, `tags`, `image=${DOCKERHUB_IMAGE}`, `revision_tag=sha-${SHA}` to `$GITHUB_OUTPUT`; keep the API's comments on immutability (FR-007, FR-008)
- [X] T019 [US1] Run `actionlint .github/workflows/ci.yml`; confirm `publish` is the only job other than `gate` that references `DOCKERHUB_` secrets
- [ ] T020 [US1] Validate quickstart V3 and V4 after merging (requires the US4 settings `DOCKERHUB_IMAGE`, `DOCKERHUB_USERNAME`, `DOCKERHUB_TOKEN` to exist): `docker buildx imagetools inspect entrepataseturnos/entrepataseturnos-agent:sha-<sha>` lists `linux/amd64` and `linux/arm64`, and `:latest` has the same digest; re-run the workflow and confirm the "already published" notice

**Checkpoint**: Merges to main publish the image (MVP with US2)

---

## Phase 5: User Story 3 - A published image is handed to the deployment repository (Priority: P2)

**Goal**: After publishing, dispatch `cd.yaml` in `deployEntrePatasETurnos` with the five inputs.

**Independent Test**: Quickstart V5 — the summary shows "requested" and the deployment repo has a
`cd.yaml` run with the five inputs (it will refuse the image until the `agent` component exists
there; contracts/deployment-handoff.md §D).

- [X] T021 [US3] Add the `deploy` job ("Deployment handoff", `needs: [gate, publish]`, `if: needs.gate.outputs.publish == 'true'`, `timeout-minutes: 10`, `permissions: {}`, outputs `requested`, `target`, `handed_off`) to `.github/workflows/ci.yml`, carrying over the API's "Request a deployment" step and all its comments unchanged in behaviour, per `contracts/deployment-handoff.md`: env `GH_TOKEN: ${{ secrets.DEPLOY_DISPATCH_TOKEN }}`, `DEPLOY_REPOSITORY`, `DEPLOY_WORKFLOW`, `IMAGE: ${{ vars.DOCKERHUB_IMAGE }}`, `TAG: ${{ needs.publish.outputs.revision_tag }}`, `DIGEST: ${{ needs.publish.outputs.digest }}`, `REVISION: ${{ github.sha }}`, `RUN_URL`; body built with `jq -n --arg` with `ref: "main"` and exactly `image, tag, digest, revision, run_url`; re-enable `$DEPLOY_WORKFLOW` and `watchdog.yml` (warning only); retry `000|429|5??` up to 3 attempts with 5 s then 15 s; distinct `::error::` for 401, 403, 404, 422, other; never `set -x`, never print the response (FR-010–FR-013, FR-017)
- [X] T022 [US3] Change the 422 message in the `deploy` job of `.github/workflows/ci.yml` to reference `specs/002-ci-publish-deploy/contracts/deployment-handoff.md` instead of the API's spec path, and add a comment pointing to §D (agent component not yet deployable)
- [X] T023 [US3] Run `actionlint .github/workflows/ci.yml`; confirm `DEPLOY_DISPATCH_TOKEN` appears only in `gate` and `deploy`
- [ ] T024 [US3] Validate quickstart V5 (requires `DEPLOY_REPOSITORY`, `DEPLOY_WORKFLOW`, `DEPLOY_DISPATCH_TOKEN`): the `deploy` job logs "dispatched (attempt 1 of 3)" and a `cd.yaml` run appears in `entrePatasETurnos/deployEntrePatasETurnos` with the five inputs

**Checkpoint**: Merge → publish → deployment requested

---

## Phase 6: User Story 4 - The maintainer knows exactly what to configure (Priority: P2)

**Goal**: Fail fast on missing settings and document all six.

**Independent Test**: Quickstart V2 — with `DEPLOY_WORKFLOW` removed, a manual run on main fails in
the gate within a minute naming it; the docs alone are enough to configure the repository.

- [X] T025 [US4] Add the "Check the publishing configuration" step to the `gate` job in `.github/workflows/ci.yml`, carried over verbatim from the API workflow: `if: steps.decide.outputs.publish == 'true'`; env maps the six settings (`vars.DOCKERHUB_IMAGE`, `secrets.DOCKERHUB_USERNAME`, `secrets.DOCKERHUB_TOKEN`, `vars.DEPLOY_REPOSITORY`, `vars.DEPLOY_WORKFLOW`, `secrets.DEPLOY_DISPATCH_TOKEN`); tests emptiness only, collects every missing item as "repository variable X" / "repository secret X", prints one `::error::` listing all of them plus "Set them under Settings -> Secrets and variables -> Actions.", never a value (FR-014, FR-015)
- [X] T026 [P] [US4] Create `docs/ci.md`: pipeline overview and job graph (from plan.md); the six settings table with kind, value for this repo, where to create, minimum scope (`DOCKERHUB_TOKEN` Read & Write, name `gha-entrePatasETurnosAgent`; `DEPLOY_DISPATCH_TOKEN` fine-grained, resource owner `entrePatasETurnos`, only `deployEntrePatasETurnos`, **Actions: Read and write** only, with expiry); `gh variable set` / `gh secret set` commands; rotation for both tokens; the meaning of each deploy error (401/403/404/422); and the known gap that `deployEntrePatasETurnos` must add an `agent` component — content per `specs/002-ci-publish-deploy/quickstart.md` §1 and §3
- [X] T027 [P] [US4] Update §4 "Publish" of `docs/docker.md`: CI publishes `sha-<commit>` and `latest` on every merge to `main` (link `docs/ci.md`); `make push` remains for publishing a version tag by hand and must not be used to overwrite `sha-` tags
- [X] T028 [P] [US4] Add a "Continuous integration and delivery" link to `docs/ci.md` in `README.md`
- [ ] T029 [US4] Configure the six settings on GitHub following only `docs/ci.md`, then validate quickstart V2 (remove `DEPLOY_WORKFLOW`, run manually on main, confirm the gate fails naming it, restore it)

**Checkpoint**: Configuration is documented and self-checking

---

## Phase 7: User Story 5 - One summary tells the whole story of a run (Priority: P3)

**Goal**: A single honest summary table per run.

**Independent Test**: Quickstart V1, V3 and V7 summaries match `contracts/run-summary.md`.

- [X] T030 [US5] Add the `summary` job ("Summary", `needs: [gate, checks, tests, image, publish, deploy]`, `if: always()`, `timeout-minutes: 5`) to `.github/workflows/ci.yml`, adapted from the API's Python summary per `contracts/run-summary.md`: rows "Code checks" (from `needs.checks.result`), "Tests" (`needs.tests.outputs.verdict` else result), "Docker image" (`built (linux/amd64, linux/arm64)` on success), "Publication", "Deployment" with the API's exact fallback rules (`FAILED (publishing configuration)` when gate failed; gate reason when it declined; `not reached` otherwise; "requested" only when `deploy` succeeded); "Published image" and "Requested deployment" sections as in the API; replace the API's "Native executable" row with "Code checks"
- [ ] T031 [US5] Run `actionlint .github/workflows/ci.yml` and compare the summaries of the V1, V3 and V7 runs against `specs/002-ci-publish-deploy/contracts/run-summary.md`

**Checkpoint**: All stories complete

---

## Phase 8: Polish & Cross-Cutting Concerns

- [X] T032 Security review of `.github/workflows/ci.yml` against the spec's threat model: every `uses:` pinned to a 40-char SHA with a version comment (FR-018); no `${{ github.event.* }}` / `github.head_ref` interpolated into a `run:` script; no `set -x`; `deploy` has `permissions: {}`; `checkout` uses `persist-credentials: false` everywhere
- [ ] T033 Validate quickstart V6: search the logs of a publishing run for the token values (GitHub masks them; confirm no step echoes them) (SC-006)
- [X] T034 Run `make check` locally to confirm the `secrets-scan` refactor (T001) kept every gate passing
- [X] T035 Mark the tasks in `specs/002-ci-publish-deploy/tasks.md` complete and record any deviation from research.md (e.g. skopeo availability, QEMU build time) in `specs/002-ci-publish-deploy/research.md`

---

## Dependencies & Execution Order

### Phase Dependencies

- **Setup (Phase 1)**: none; T001–T003 in parallel
- **Foundational (Phase 2)**: after T003 (actionlint); blocks all stories
- **US2 (Phase 3)**: after Phase 2 — builds the image every other stage consumes
- **US1 (Phase 4)**: after US2 (needs the `image` job and its artifact)
- **US3 (Phase 5)**: after US1 (needs `publish` outputs)
- **US4 (Phase 6)**: T025–T028 only need Phase 2 and can be written any time; T029 needs US1 and US3 in place to validate end-to-end
- **US5 (Phase 7)**: after all jobs it summarizes exist (US1, US2, US3)
- **Polish (Phase 8)**: after all stories

### Within the workflow file

Tasks touching `.github/workflows/ci.yml` are sequential in ID order. Documentation tasks (T026–T028)
and the Makefile task (T001) touch other files.

### Parallel Opportunities

```text
Phase 1:   T001 (Makefile) ∥ T002 (qemu pin) ∥ T003 (actionlint)
Phase 6:   T026 (docs/ci.md) ∥ T027 (docs/docker.md) ∥ T028 (README.md)
           — and these three can be done during any phase after Phase 2
```

## Implementation Strategy

### MVP (US2 + US1)

1. Phases 1–2, then US2 (PR verification) and US1 (publication).
2. Create the three Docker Hub settings (from US4's table) before the first merge.
3. Merge; confirm V3/V4. The image is now published automatically.

### Incremental delivery

1. + US3 → deployment requested on every merge (refused by the deployment repo until it adds the
   `agent` component — expected).
2. + US4 → fail-fast configuration check and docs.
3. + US5 → run summary.
4. Polish.

Since the validation tasks (T016, T020, T024, T029, T031) need real runs, it is practical to write
all workflow tasks first, open one PR (V1, V7), configure settings (T029), merge (V3, V4, V5), then
run V2 and V6.
