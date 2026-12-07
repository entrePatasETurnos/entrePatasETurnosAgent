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
