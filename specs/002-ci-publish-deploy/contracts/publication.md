# Contract: Image Publication

## Registry

Repository `DOCKERHUB_IMAGE` (= `entrepataseturnos/entrepataseturnos-agent`) on Docker Hub.

## What is published

- One OCI **image index** for `linux/amd64` and `linux/arm64`, built once in the `image` job.
- OCI labels from the Dockerfile: `version` (from `pyproject.toml`), `revision` (commit),
  `created`, `source`.

## Tags

| Tag | Written by | Mutability |
|-----|-----------|------------|
| `sha-<40-char commit id>` | CI, publishing runs only | immutable: never pushed twice |
| `latest` | CI (and `make push`) | moves to the newest newly published commit |
| `<version>` (e.g. `0.1.0`) | `make push` only (feature 001) | immutable via `guard-version` |

## Invariants

1. `digest(sha-<sha>) == index digest of the archive built and scanned in the same run`.
2. When the CI moves `latest`, `digest(latest) == digest(sha-<sha>)`.
3. If `sha-<sha>` already exists: nothing is pushed, `latest` is unchanged, the existing digest is
   reported and handed off.
4. Nothing is published unless `checks`, `tests` and `image` (including both scans) succeeded and
   `gate.publish == 'true'`.
5. Registry credentials exist only in the `publish` job (and as emptiness checks in `gate`).
