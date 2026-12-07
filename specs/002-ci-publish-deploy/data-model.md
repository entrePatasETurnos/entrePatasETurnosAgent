# Data Model: CI Pipeline that Publishes the Agent Image and Requests Deployment

There is no persistent storage. The "data" is the values passed between jobs of one run (job
outputs and artifacts) and the repository settings. All of it lives for one run, except the
published image.

## RepositorySettings (configured once by the maintainer)

| Name | Kind | Required when | Validation |
|------|------|---------------|------------|
| `DOCKERHUB_IMAGE` | variable | publishing run | non-empty; expected `entrepataseturnos/entrepataseturnos-agent` |
| `DOCKERHUB_USERNAME` | secret | publishing run | non-empty |
| `DOCKERHUB_TOKEN` | secret | publishing run | non-empty; never printed |
| `DEPLOY_REPOSITORY` | variable | publishing run | non-empty, `owner/repo` |
| `DEPLOY_WORKFLOW` | variable | publishing run | non-empty, workflow file name (`cd.yaml`) |
| `DEPLOY_DISPATCH_TOKEN` | secret | publishing run | non-empty; never printed |

Only emptiness is tested by the gate. Wrong values show up later as distinct errors (see
`contracts/deployment-handoff.md` §C).

## PublicationDecision (`gate` job outputs)

| Field | Values |
|-------|--------|
| `publish` | `true` \| `false` |
| `reason` | `published` \| `skipped (pull request)` \| `skipped (ref is not main)` |

Rule: `publish = true` iff `ref == refs/heads/main` and event ∈ {`push`, `workflow_dispatch`}.

## TestVerdict (`tests` job output)

`verdict`: `passed (N tests, 0 failures, 0 errors[, S skipped])` \| `FAILED (…)` \|
`not reached` (no JUnit report produced).

## BuiltImage (`image` job outputs + artifact `container-image`)

| Field | Meaning |
|-------|---------|
| artifact `image.oci.tar` | OCI archive holding the multi-platform index, retained 1 day |
| `sha256` | checksum of the archive file; re-verified by `publish` |
| `index_digest` | `sha256:<64 hex>` digest of the OCI index inside the archive |

## PublishedImage (`publish` job outputs)

| Field | Meaning |
|-------|---------|
| `image` | `DOCKERHUB_IMAGE` |
| `revision_tag` | `sha-<40-char commit id>` |
| `digest` | registry digest read back after push; must equal `index_digest` |
| `tags` | display only: `sha-…, latest` or `sha-… (already published)` |

State transitions of a `sha-` tag: absent → published (push both tags) → published (re-run: no
push, `latest` unchanged). A published `sha-` tag never changes.

## DeploymentRequest (`deploy` job outputs)

| Field | Meaning |
|-------|---------|
| `requested` | `true`, written only after HTTP 204 |
| `target` | `<DEPLOY_REPOSITORY> / <DEPLOY_WORKFLOW>` |
| `handed_off` | `<image>:<revision_tag>` |

## RunSummary (`summary` job)

Rows: Code checks, Tests, Docker image, Publication, Deployment. Each row derives from the job
result plus its outputs, per `contracts/run-summary.md`.
