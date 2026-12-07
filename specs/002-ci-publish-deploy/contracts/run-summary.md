# Contract: Run Summary

Written by the `summary` job (`if: always()`) to the run's step summary.

## Pipeline table

| Stage | Outcome rule |
|-------|--------------|
| Code checks | `passed` \| `FAILED` \| `cancelled` \| `not reached` (from `checks` result) |
| Tests | `tests.verdict` if present, else from `tests` result |
| Docker image | `built (linux/amd64, linux/arm64)` \| `FAILED` \| `cancelled` \| `not reached` |
| Publication | `published` if `publish` succeeded; `FAILED` if it failed; `FAILED (publishing configuration)` if `gate` failed; gate's reason if `gate.publish == false`; otherwise `not reached` |
| Deployment | `requested` only if `deploy` succeeded; `FAILED`; `cancelled`; `not requested (<reason>)` if the gate declined; otherwise `not reached` |

## Sections

- **Published image** (only when published): repository, tags, digest.
- **Requested deployment** (only when requested): image, digest, link to
  `<server>/<DEPLOY_REPOSITORY>/actions/workflows/<DEPLOY_WORKFLOW>`.

## Rule

The summary never reports a stage as passed, published or requested unless that job succeeded in
this run.
