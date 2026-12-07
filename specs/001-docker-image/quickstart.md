# Quickstart & Validation: Containerized Agent Image

These scenarios prove the feature end-to-end. Interface details are in
[contracts/container-interface.md](./contracts/container-interface.md); settings are described in
[data-model.md](./data-model.md).

## Prerequisites

- Docker Desktop (or Docker Engine) with `buildx`
- Trivy
- A local `.env` copied from `.env.example` with a real `OPENAI_API_KEY` (never committed)
- For publishing: `docker login` to an account with push rights on `entrepataseturnos`

## 1. Build (Story 1, FR-001)

```bash
make build            # loads entrepataseturnos/entrepataseturnos-agent:<version> locally
```

Expected: build succeeds, and the image runs on the host's architecture.

## 2. Run with `.env` (Story 1, scenario 2)

```bash
make run              # docker run --rm --env-file .env --read-only ... <image>
```

Expected: JSON lines `agent.starting` → `provider.verifying` → `agent.ready`. Press Ctrl-C and
expect `agent.stopping` → `agent.stopped` and exit code 0 within 10 s (SC-006).

## 3. Missing key fails fast (Story 1, scenario 3; SC-005)

```bash
docker run --rm entrepataseturnos/entrepataseturnos-agent:<version>; echo "exit=$?"
```

Expected: a single `config.invalid` line naming `OPENAI_API_KEY`, `exit=2`, in under 5 s, and no
secret values printed.

## 4. Invalid key (edge case)

```bash
docker run --rm -e OPENAI_API_KEY=sk-invalid entrepataseturnos/entrepataseturnos-agent:<version>; echo "exit=$?"
```

Expected: `provider.auth_failed`, `exit=3`, and `sk-invalid` does not appear in the output.

## 5. No secrets in image (Story 3; SC-002)

```bash
make verify-image     # runs pytest -m container + trivy --scanners secret
docker history --no-trunc entrepataseturnos/entrepataseturnos-agent:<version> | grep -i -E 'api_key|sk-' ; echo "matches=$?"
```

Expected: tests pass, Trivy reports 0 secrets, and grep finds nothing (`matches=1`).

## 6. Non-root and hardening (Story 3, scenario 2)

```bash
docker run --rm --entrypoint id entrepataseturnos/entrepataseturnos-agent:<version>
```

Expected: `uid=10001 gid=10001`.

## 7. Vulnerability gate (Story 3, scenario 3; SC-003)

```bash
make scan
```

Expected: exit 0, with no fixable CRITICAL/HIGH findings. A non-zero exit blocks `make push`.

## 8. Publish multi-arch (Story 2; SC-004)

```bash
make push             # depends on scan; buildx --platform linux/amd64,linux/arm64, tags <version> + latest
docker buildx imagetools inspect entrepataseturnos/entrepataseturnos-agent:<version>
```

Expected: the manifest lists `linux/amd64` and `linux/arm64`. `make push` refuses to run if
`<version>` already exists in the registry.

## 9. Pull-and-run elsewhere (Story 2, scenario 2)

On another host (or after `docker image rm`), `docker pull` the version tag and repeat step 2.
Expected: same output and behaviour.

## 10. Quality gates (Principle VI)

```bash
make check            # ruff, mypy --strict, pytest (unit+contract), bandit, pip-audit, gitleaks
```

Expected: all pass, and CI runs the same checks on the PR.
