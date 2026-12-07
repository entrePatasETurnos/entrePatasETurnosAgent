# Continuous integration and delivery

`.github/workflows/ci.yml` checks, tests, builds and scans every change. On `main` it also
publishes the image to Docker Hub and asks the deployment repository to deploy it. It mirrors the
`entrePatasETurnosAPI` pipeline. The full contract is in `specs/002-ci-publish-deploy/`.

## Pipeline

```text
gate ──┬── checks ──┐
       └── tests  ──┴── image ── publish ── deploy
                                               └── summary (always)
```

| Job | What it does | Runs on PRs | Credentials |
|-----|--------------|-------------|-------------|
| Publication gate | Decides whether the run publishes (push or manual run on `main` only); on a publishing run, fails in seconds if any setting below is missing | yes | tests emptiness only |
| Code checks | ruff, ruff format, mypy, bandit, pip-audit, gitleaks (full history) | yes | none |
| Tests | pytest, with counts in the summary | yes | none |
| Docker image | Container tests; builds `linux/amd64` + `linux/arm64` **once** into an OCI archive; Trivy-scans both platforms from that archive | yes | none |
| Docker Hub | Pushes the archive unchanged as `sha-<commit>` and `latest`; checks the registry digest equals the built one | no | Docker Hub |
| Deployment handoff | Dispatches `cd.yaml` in `deployEntrePatasETurnos` with `image`, `tag`, `digest`, `revision`, `run_url` | no | dispatch token |
| Summary | One table with the outcome of every stage | yes | none |

A `sha-` tag is never pushed twice: re-running a published commit reuses its digest and leaves
`latest` alone.

## Repository settings to create

GitHub → this repository → **Settings → Secrets and variables → Actions**.

| Name | Kind | Value | Minimum scope |
|------|------|-------|---------------|
| `DOCKERHUB_IMAGE` | Variable | `entrepataseturnos/entrepataseturnos-agent` | — |
| `DEPLOY_REPOSITORY` | Variable | `entrePatasETurnos/deployEntrePatasETurnos` | — |
| `DEPLOY_WORKFLOW` | Variable | `cd.yaml` | — |
| `DOCKERHUB_USERNAME` | Secret | Docker Hub user with push rights on the `entrepataseturnos` namespace | — |
| `DOCKERHUB_TOKEN` | Secret | Docker Hub personal access token | **Read & Write** (not Delete). Name it `gha-entrePatasETurnosAgent` |
| `DEPLOY_DISPATCH_TOKEN` | Secret | GitHub fine-grained personal access token | Resource owner `entrePatasETurnos`; repository access **only** `deployEntrePatasETurnos`; repository permission **Actions: Read and write**, nothing else; set an expiry |

Variables are not secret (they appear in logs); secrets are masked and never printed.

### Creating the tokens

- **Docker Hub**: hub.docker.com → Account settings → Personal access tokens → Generate new
  token → access permissions *Read & Write*.
- **GitHub dispatch token**: github.com → Settings → Developer settings → Personal access tokens →
  Fine-grained tokens → Generate new token, with the scope above. If the organisation requires
  approval for fine-grained tokens, approve it under the organisation's settings.

Use a token dedicated to this repository rather than reusing the API's, so either can be revoked
alone.

### From a terminal

```sh
gh variable set DOCKERHUB_IMAGE   --body entrepataseturnos/entrepataseturnos-agent
gh variable set DEPLOY_REPOSITORY --body entrePatasETurnos/deployEntrePatasETurnos
gh variable set DEPLOY_WORKFLOW   --body cd.yaml
gh secret set DOCKERHUB_USERNAME     # prompts for the value; nothing is echoed
gh secret set DOCKERHUB_TOKEN
gh secret set DEPLOY_DISPATCH_TOKEN
```

## Rotation

- **`DOCKERHUB_TOKEN`**: generate a new token, `gh secret set DOCKERHUB_TOKEN`, then delete the old
  token in Docker Hub.
- **`DEPLOY_DISPATCH_TOKEN`**: regenerate before it expires, `gh secret set DEPLOY_DISPATCH_TOKEN`,
  delete the old token. An expired token only breaks the handoff: the image is still published and
  can be deployed by hand from `deployEntrePatasETurnos` → Actions → `cd.yaml` → Run workflow.

## When the deployment handoff fails

| Message | Cause | Fix |
|---------|-------|-----|
| `rejected … invalid, revoked, or EXPIRED` (401) | Dispatch token expired or revoked | Regenerate it and update the secret |
| `forbidden … lacks the required access` (403) | Token lacks *Actions: Read and write* on the deploy repo, or the org has not approved it | Fix the token's scope or approve it |
| `deployment target not found` (404) | Wrong `DEPLOY_REPOSITORY` / `DEPLOY_WORKFLOW`, workflow not on the deploy repo's default branch, or token cannot see that private repo | Check the variables and the token's repository access |
| `rejected by the target's declared inputs` (422) | `cd.yaml` no longer declares `image, tag, digest, revision, run_url` | Fix the deployment workflow |
| `failed after 3 attempts` | GitHub or the network unavailable | Re-run the job, or deploy by hand |

## Known gap: the deployment repository does not know the agent yet

`deployEntrePatasETurnos/.github/workflows/cd.yaml` deploys only the `api`, `web` and `site`
components. Until it gains an `agent` component (manifests, component profile, pin, catch-up and
watchdog), the handoff succeeds here ("requested") and the deployment run there fails with
"not a deployable component". The image is published regardless. See
`specs/002-ci-publish-deploy/contracts/deployment-handoff.md` §D.
