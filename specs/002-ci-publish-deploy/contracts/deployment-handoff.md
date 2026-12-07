# Contract: Deployment Handoff (producer side)

This repository is a **producer** of the contract the deployment repository already holds with the
API (`entrePatasETurnosAPI` `specs/011-ci-trigger-cd/contracts/deployment-handoff-contract.md` §C2).
Nothing here may diverge from it.

## A. Request

`POST /repos/{DEPLOY_REPOSITORY}/actions/workflows/{DEPLOY_WORKFLOW}/dispatches`

```json
{
  "ref": "main",
  "inputs": {
    "image":    "entrepataseturnos/entrepataseturnos-agent",
    "tag":      "sha-<40-char commit id>",
    "digest":   "sha256:<64 hex>",
    "revision": "<40-char commit id>",
    "run_url":  "https://github.com/<owner>/entrePatasETurnosAgent/actions/runs/<run id>"
  }
}
```

- Exactly these five inputs, all strings, built with `jq --arg` (never string concatenation).
- Sent only when `gate.publish == 'true'` and the `publish` job succeeded.
- `tag` and `digest` are the `publish` job's `revision_tag` and `digest` outputs, never parsed from
  the display string `tags`.

## B. Before the request

`PUT /repos/{DEPLOY_REPOSITORY}/actions/workflows/{cd.yaml|watchdog.yml}/enable` for
`$DEPLOY_WORKFLOW` and `watchdog.yml`. A failure emits a warning and never stops the dispatch.

## C. Outcomes

| HTTP | Retry | Result | Message must say |
|------|-------|--------|------------------|
| 204 | — | success, `requested=true` | dispatched, attempt n of 3 |
| 000, 429, 5xx | yes, ≤3 attempts, waits 5 s then 15 s | failure after 3 | image is published; how to start the deployment by hand |
| 401 | no | failure | `DEPLOY_DISPATCH_TOKEN` invalid, revoked or expired; regenerate it |
| 403 | no | failure | token lacks *Actions: Read and write* on `DEPLOY_REPOSITORY` |
| 404 | no | failure | check `DEPLOY_REPOSITORY` / `DEPLOY_WORKFLOW`, file on the default branch; private repo invisible to the token also shows 404 |
| 422 | no | failure | target must declare `image, tag, digest, revision, run_url` |
| other | no | failure | unexpected status |

The response body and `gh` stderr are parsed for the status only and never printed. `set -x` is
forbidden in this step.

## D. Required on the deployment side (out of scope; tracked in `deployEntrePatasETurnos`)

For a request to end in a rollout, `deployEntrePatasETurnos/.github/workflows/cd.yaml` must know
an `agent` component: its profile (image `entrepataseturnos/entrepataseturnos-agent`, workload,
pin entry in `k8s/base/kustomization.yaml`), its manifests, and inclusion in catch-up and the
watchdog. Until then the dispatch returns 204 and the deployment run fails in its signal job with
"refusing a handoff for 'entrepataseturnos/entrepataseturnos-agent' — not a deployable
component". This repository's summary shows "requested"; the refusal is visible in the linked
deployment runs.
