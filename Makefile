# entrePatasETurnosAgent: build, verify and publish the container image.
# See docs/docker.md. Secrets are never passed at build time; only `run` reads .env.

IMAGE    ?= entrepataseturnos/entrepataseturnos-agent
VERSION  := $(shell sed -n 's/^version = "\(.*\)"/\1/p' pyproject.toml | head -n 1)
REVISION := $(shell git rev-parse --short HEAD 2>/dev/null || echo unknown)
CREATED  := $(shell date -u +%Y-%m-%dT%H:%M:%SZ)
PLATFORMS ?= linux/amd64,linux/arm64
# Multi-platform builds need a docker-container buildx builder (the default driver can't).
BUILDER  ?= entrepataseturnos-multiarch

TRIVY_VERSION    ?= 0.77.0
GITLEAKS_VERSION ?= v8.30.1
# Use local binaries when installed, otherwise run the pinned official images.
# The Trivy fallback receives its secret config on stdin, so it works even when Docker Desktop
# does not share the project folder with containers.
TRIVY_LOCAL := $(shell command -v trivy 2>/dev/null)
ifdef TRIVY_LOCAL
TRIVY_SCAN = $(TRIVY_LOCAL) image --secret-config trivy-secret.yaml
else
TRIVY_SCAN = docker run --rm -i -v /var/run/docker.sock:/var/run/docker.sock -v trivy-cache:/root/.cache \
	--entrypoint sh aquasec/trivy:$(TRIVY_VERSION) -c 'cat > /tmp/secret.yaml && exec trivy "$$@"' trivy \
	image --secret-config /tmp/secret.yaml
endif
# The gitleaks fallback receives the git history as a bundle on stdin (no folder sharing needed).
GITLEAKS_LOCAL := $(shell command -v gitleaks 2>/dev/null)
ifdef GITLEAKS_LOCAL
GITLEAKS_SCAN = $(GITLEAKS_LOCAL) git --no-banner .
else
GITLEAKS_SCAN = git bundle create - --all | docker run --rm -i --entrypoint sh \
	zricethezav/gitleaks:$(GITLEAKS_VERSION) -c \
	'cat > /tmp/r.bundle && git clone -q /tmp/r.bundle /tmp/repo && gitleaks git --no-banner /tmp/repo'
endif

BUILD_ARGS = --build-arg VERSION=$(VERSION) --build-arg REVISION=$(REVISION) --build-arg CREATED=$(CREATED)
HARDENED   = --read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges

.DEFAULT_GOAL := help
.PHONY: lab lab-build help build run scan verify-image guard-version guard-clean builder push multiarch-check check secrets-scan

help: ## Show targets
	@grep -hE '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*## "}{printf "  %-16s %s\n",$$1,$$2}'

lab: ## Local lab with hot deploy: start from the built images (no slow registry lookups), then watch src/ and stream logs
	@docker image inspect eptu-lab-agent eptu-lab-mcp eptu-lab-web >/dev/null 2>&1 || $(MAKE) lab-build
	docker compose up -d --no-build
	@# (`up --watch` would stream logs too, but it cannot skip the build.) Ctrl-C stops both.
	@trap 'kill $$logs 2>/dev/null' EXIT INT TERM; \
		docker compose logs -f --tail 20 & logs=$$!; \
		docker compose watch --no-up

lab-build: ## Rebuild the lab images (needed only after dependency or Dockerfile changes)
	docker compose build

build: ## Build the image for this machine's platform and load it locally
	docker buildx build --load $(BUILD_ARGS) -t $(IMAGE):$(VERSION) -t $(IMAGE):latest .

run: ## Run the local image with secrets from .env and key/token files from .local/ (hardened flags)
	@test -f .env || { echo "error: .env not found. Create it with: cp .env.example .env"; exit 1; }
	@test -f .local/jwt-public.pem && test -f .local/token || { \
		echo "error: put the API's public key in .local/jwt-public.pem and an MCP token in .local/token"; exit 1; }
	docker run --rm -it --env-file .env -p 8000:8000 \
		-v "$(CURDIR)/.local/jwt-public.pem:/etc/eptu/auth/jwt-public.pem:ro" \
		-v "$(CURDIR)/.local/token:/var/run/secrets/mcp/token:ro" \
		$(HARDENED) $(IMAGE):$(VERSION)

scan: ## Vulnerability + secret scan; fails on fixable CRITICAL/HIGH findings
	$(TRIVY_SCAN) --severity CRITICAL,HIGH --ignore-unfixed --exit-code 1 \
		--scanners vuln,secret $(IMAGE):$(VERSION) < trivy-secret.yaml

verify-image: ## Container tests (no secrets in image, non-root, lifecycle) + scan
	uv run pytest -m container
	$(MAKE) scan

guard-version: ## Refuse to publish a version that already exists in the registry
	@out=$$(docker buildx imagetools inspect $(IMAGE):$(VERSION) 2>&1); rc=$$?; \
	if [ $$rc -eq 0 ]; then \
		echo "error: version $(VERSION) already published; bump the version in pyproject.toml"; exit 1; \
	fi; \
	if ! echo "$$out" | grep -qiE 'not found|manifest unknown'; then \
		echo "error: could not check the registry (refusing to push):"; echo "$$out"; exit 1; \
	fi; \
	echo "ok: $(IMAGE):$(VERSION) is not published yet"

guard-clean: ## Refuse to publish from a dirty working tree
	@test -z "$$(git status --porcelain)" || { echo "error: working tree not clean; commit first"; exit 1; }

builder: ## Create the multi-platform buildx builder if it does not exist
	@docker buildx inspect $(BUILDER) >/dev/null 2>&1 || \
		docker buildx create --name $(BUILDER) --driver docker-container >/dev/null
	@echo "builder: $(BUILDER)"

multiarch-check: builder ## Build every platform without pushing
	docker buildx build --builder $(BUILDER) --platform $(PLATFORMS) $(BUILD_ARGS) .

push: guard-clean guard-version build scan builder ## Scan, then build and push all platforms (version + latest)
	docker buildx build --builder $(BUILDER) --platform $(PLATFORMS) $(BUILD_ARGS) \
		--provenance=true --sbom=true \
		-t $(IMAGE):$(VERSION) -t $(IMAGE):latest --push .

check: ## Quality gates: lint, format, types, tests, bandit, pip-audit, gitleaks
	uv run ruff check .
	uv run ruff format --check .
	uv run mypy src tests
	uv run pytest
	uv run bandit -q -c pyproject.toml -r src
	uv run pip-audit --skip-editable
	$(MAKE) secrets-scan

secrets-scan: ## Secret scan of the full git history (gitleaks)
	$(GITLEAKS_SCAN)
