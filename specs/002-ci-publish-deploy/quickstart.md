# Quickstart: Validate the CI Publication and Deployment Handoff

## 1. Configure the repository (once)

GitHub → `entrePatasETurnosAgent` → **Settings → Secrets and variables → Actions**.

**Variables** tab:

| Name | Value |
|------|-------|
| `DOCKERHUB_IMAGE` | `entrepataseturnos/entrepataseturnos-agent` |
| `DEPLOY_REPOSITORY` | `entrePatasETurnos/deployEntrePatasETurnos` |
| `DEPLOY_WORKFLOW` | `cd.yaml` |

**Secrets** tab:

| Name | How to obtain |
|------|---------------|
| `DOCKERHUB_USERNAME` | Docker Hub account with push rights on the `entrepataseturnos` namespace |
| `DOCKERHUB_TOKEN` | Docker Hub → Account settings → Personal access tokens → *Read & Write*, name it `gha-entrePatasETurnosAgent` |
| `DEPLOY_DISPATCH_TOKEN` | GitHub → Settings → Developer settings → Fine-grained tokens → resource owner `entrePatasETurnos`, repository access *only* `deployEntrePatasETurnos`, permission **Actions: Read and write** (nothing else), with an expiry |

Or from a terminal (values are prompted, never echoed):

```sh
gh variable set DOCKERHUB_IMAGE   --body entrepataseturnos/entrepataseturnos-agent
gh variable set DEPLOY_REPOSITORY --body entrePatasETurnos/deployEntrePatasETurnos
gh variable set DEPLOY_WORKFLOW   --body cd.yaml
gh secret set DOCKERHUB_USERNAME
gh secret set DOCKERHUB_TOKEN
gh secret set DEPLOY_DISPATCH_TOKEN
```

## 2. Scenarios

| # | Action | Expected |
|---|--------|----------|
| V1 | Open a PR | Gate, Code checks, Tests, Docker image green; Docker Hub and Deployment handoff skipped; summary: "skipped (pull request)" / "not requested (pull request)" |
| V2 | Temporarily delete `DEPLOY_WORKFLOW`, run the workflow manually on `main` | Gate fails in < 1 min naming "repository variable DEPLOY_WORKFLOW"; nothing builds. Restore it. |
| V3 | Merge the PR to `main` | Image published as `sha-<sha>` and `latest`; same digest on both (`docker buildx imagetools inspect entrepataseturnos/entrepataseturnos-agent:sha-<sha>`), index lists amd64 + arm64; summary shows digest and "requested" |
| V4 | Re-run the V3 workflow | Notice "already published"; `latest` unchanged; deployment requested with the same digest |
| V5 | Open the deployment link from the summary | A `cd.yaml` run with the five inputs. Until `deployEntrePatasETurnos` adds the `agent` component it fails with "not a deployable component" (expected, see contracts/deployment-handoff.md §D) |
| V6 | Search the logs of V3 for the token values | 0 matches (GitHub masks secrets; no step prints them) |
| V7 | Push a PR whose test fails | Tests "FAILED (… 1 failures …)", image/publication/deployment "not reached" |

## 3. Rotation

- `DOCKERHUB_TOKEN`: create a new token, `gh secret set DOCKERHUB_TOKEN`, delete the old one in Docker Hub.
- `DEPLOY_DISPATCH_TOKEN`: regenerate the fine-grained token before its expiry, `gh secret set DEPLOY_DISPATCH_TOKEN`. An expired token shows up as the 401 message in the Deployment handoff job; the image stays published and can be deployed by hand from `deployEntrePatasETurnos` → Actions → `cd.yaml` → Run workflow.
