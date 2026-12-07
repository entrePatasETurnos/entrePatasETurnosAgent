# entrePatasETurnosAgent
Agent for my Entre Patas e Turnos

## Run with Docker

```bash
cp .env.example .env   # add your OPENAI_API_KEY; .env is never committed or baked into the image
make build
make run
```

The image is published as `entrepataseturnos/entrepataseturnos-agent`. See
[docs/docker.md](docs/docker.md) for configuration, exit codes, verification, publishing and
key rotation.

## Continuous integration and delivery

Every pull request is checked, tested, built and scanned; every merge to `main` also publishes
the image and requests a deployment. See [docs/ci.md](docs/ci.md), including the repository
variables and secrets to configure.
