# Implementation Plan: CI Pipeline that Publishes the Agent Image and Requests Deployment

**Branch**: `002-ci-publish-deploy` | **Date**: 2026-12-07 | **Spec**: [spec.md](./spec.md)

**Input**: Feature specification from `specs/002-ci-publish-deploy/spec.md`

## Summary

Replace `.github/workflows/ci.yml` with a pipeline modelled on `entrePatasETurnosAPI`'s: a
publication gate that also fails fast on missing configuration, separate boxes for code checks and
tests, an image job that builds `linux/amd64` + `linux/arm64` **once** into an OCI archive and scans
both platforms from that archive, a publish job that is the only holder of Docker Hub credentials
and pushes the archive unchanged as `sha-<commit>` and `latest`, a deployment-handoff job that
dispatches `deployEntrePatasETurnos`'s `cd.yaml` with the same five inputs the API sends, and a
summary that reports only what happened. Documentation teaches the six repository settings.

The one departure from the API is forced by multi-arch: `type=docker` + `docker push` becomes
`type=oci` + `skopeo copy --all --preserve-digests` (research R1).

## Technical Context

**Language/Version**: GitHub Actions workflow YAML; Bash and Python 3 (runner-provided) for inline
steps; the project itself is Python 3.12 managed by `uv`.

**Primary Dependencies**: Actions pinned by commit — `actions/checkout`, `astral-sh/setup-uv`,
`docker/setup-qemu-action`, `docker/setup-buildx-action`, `docker/build-push-action`,
`docker/login-action`, `actions/upload-artifact`, `actions/download-artifact`. Runner tools: `gh`,
`jq`, `skopeo`, Docker. Existing project tooling: ruff, mypy, pytest, bandit, pip-audit, gitleaks,
Trivy (via `make scan`). No new Python dependency.

**Storage**: N/A (run-scoped artifacts, 1-day retention; Docker Hub as the registry).

**Testing**: The workflow is validated by the scenarios in `quickstart.md` (V1–V7) on real runs;
`actionlint` statically checks the YAML locally and in the `checks` job.

**Target Platform**: GitHub-hosted `ubuntu-latest` runners; image for `linux/amd64`, `linux/arm64`.

**Project Type**: CI/CD configuration for a single Python project.

**Performance Goals**: Configuration errors reported in < 1 min (SC-003); a full publishing run in
≲ 20 min (arm64 under QEMU dominates).

**Constraints**: Credentials only in the jobs that use them; nothing published from pull requests;
pinned actions; no value of a secret in any log.

**Scale/Scope**: One workflow file (~600 lines, most of it carried over from the API), one Makefile
target, one new doc, edits to two docs.

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| Principle | How this plan complies | Status |
|-----------|------------------------|--------|
| I. Security by Default | Deny-by-default `permissions: contents: read`, `permissions: {}` on `deploy`; publication only for `main` push/dispatch; fails closed on missing config, checksum mismatch, digest mismatch, any scan finding; threat model in spec | ✅ |
| II. Secrets & Credential Hygiene | Secrets only in GitHub Actions secrets; scoped tokens (Docker Hub Read & Write on one namespace, fine-grained Actions:write on one repo, with expiry); rotation documented; no `set -x`, no response bodies printed; gitleaks still runs on full history in CI | ✅ |
| III. Untrusted Content | Decisions read only event name and ref, passed via `env`; all dispatch values built with `jq --arg`; no `${{ }}` interpolation of untrusted values into scripts | ✅ |
| IV. MCP Trust & Least Privilege | No MCP involvement. Least privilege applied to CI credentials per job | ✅ (N/A) |
| V. Provider-Agnostic LLM | No LLM involvement | ✅ (N/A) |
| VI. Test-First & Security Testing | All required gates (ruff, mypy strict, pytest, bandit, pip-audit) plus gitleaks, container tests and Trivy remain merge-blocking; workflow behaviour validated by quickstart scenarios, including failure paths (V2, V7) | ✅ |
| VII. Safe Observability | Summary reports outcomes and public identifiers (tags, digest) only; error messages name the setting, never its value | ✅ |
| Workflow: one spec, one branch | Work on `002-ci-publish-deploy`, created from `main` | ✅ |
| Stack: new dependencies justified | `skopeo` (runner-provided) and `docker/setup-qemu-action` justified in research R1, R7 | ✅ |

**Gate result (pre-research)**: PASS. **Gate result (post-design)**: PASS — the contracts add no
violation. Note: this feature supersedes feature 001's "CI never publishes" decision by design; the
existing `ci.yml` header comment is rewritten accordingly.

## Project Structure

### Documentation (this feature)

```text
specs/002-ci-publish-deploy/
├── plan.md              # This file
├── research.md          # R1–R7
├── data-model.md        # Settings and job outputs
├── quickstart.md        # Configuration + validation scenarios V1–V7
├── contracts/
│   ├── deployment-handoff.md
│   ├── publication.md
│   └── run-summary.md
├── checklists/requirements.md
└── tasks.md             # /speckit-tasks
```

### Source Code (repository root)

```text
.github/workflows/ci.yml   # rewritten: gate, checks, tests, image, publish, deploy, summary
Makefile                   # + secrets-scan target (gitleaks), used by `check` and CI
docs/ci.md                 # new: pipeline overview, the six settings, token scopes, rotation
docs/docker.md             # §4 Publish: CI is the normal path; `make push` is the exception
README.md                  # link to docs/ci.md
```

**Structure Decision**: Configuration-only change at the repository root; no change under `src/`
or `tests/`.

### Job graph

```text
gate ──┬── checks ──┐
       └── tests  ──┴── image ── publish ── deploy
                                                └── summary (always, needs all)
```

| Job | Needs | Secrets visible | Key outputs |
|-----|-------|-----------------|-------------|
| `gate` | — | emptiness check of all six | `publish`, `reason` |
| `checks` | gate | none | — |
| `tests` | gate | none | `verdict` |
| `image` | checks, tests | none | `sha256`, `index_digest` |
| `publish` | gate, image; `if publish == 'true'` | `DOCKERHUB_USERNAME`, `DOCKERHUB_TOKEN` | `image`, `revision_tag`, `digest`, `tags` |
| `deploy` | gate, publish; `if publish == 'true'`; `permissions: {}` | `DEPLOY_DISPATCH_TOKEN` | `requested`, `target`, `handed_off` |
| `summary` | all; `if: always()` | none | step summary |

## Complexity Tracking

No constitution violations to justify.
