# Feature Specification: Containerized Agent Image

**Feature Branch**: `001-docker-image`

**Created**: 2026-12-07

**Status**: Draft

**Input**: User description: "Generate this project docker like. I will push this image on entrepataseturnos/entrepataseturnos-agent. This project has a .env file in .gitignore with OPEN_API token"

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Build and run the agent as a container locally (Priority: P1)

The maintainer builds a container image of the agent from the repository and runs it on their
machine, supplying the OpenAI API key (and optionally the Claude API key) from their local,
git-ignored `.env` file at run time. The agent starts and is usable exactly as it would be when run
directly from source.

**Why this priority**: Without a working, runnable image nothing can be published or deployed; this
is the minimum viable outcome.

**Independent Test**: From a clean clone plus a local `.env`, build the image with one documented
command, run it with one documented command, and confirm the agent starts and can complete a
request against the configured LLM provider.

**Acceptance Scenarios**:

1. **Given** a clean clone of the repository and a valid `.env` file, **When** the maintainer runs
   the documented build command, **Then** an image is produced without errors.
2. **Given** a built image and a valid `.env` file, **When** the maintainer runs the documented run
   command passing the `.env` file, **Then** the agent starts and reports that it is ready.
3. **Given** a built image, **When** the maintainer runs it without providing the required API key,
   **Then** the agent exits promptly with a clear message naming the missing setting (without
   printing any secret value) and a non-zero exit status.

---

### User Story 2 - Publish the image to the registry (Priority: P2)

The maintainer tags the image and pushes it to the `entrepataseturnos/entrepataseturnos-agent`
repository so it can be pulled and run on any host.

**Why this priority**: Publishing is the user's stated goal, but it depends on Story 1 producing a
correct image.

**Independent Test**: Push a tagged image using the documented steps, pull it on a different machine
(or after deleting the local copy), and run it successfully with only an `.env` file.

**Acceptance Scenarios**:

1. **Given** a successfully built image, **When** the maintainer follows the documented tag-and-push
   steps, **Then** the image appears in `entrepataseturnos/entrepataseturnos-agent` with both a
   version tag and the `latest` tag.
2. **Given** a published image, **When** someone pulls it on another host with a supported CPU
   architecture and runs it with their own `.env`, **Then** the agent starts the same way as in
   Story 1.

---

### User Story 3 - Trust that the published image holds no secrets and is hardened (Priority: P1)

Anyone who pulls the public image cannot recover the maintainer's API keys or other local files from
it, and the container runs with minimal privileges.

**Why this priority**: The constitution makes security non-negotiable (Principles I and II). A
leaked OpenAI key in a published image is an immediate financial and security incident, so this is
as critical as Story 1.

**Independent Test**: Inspect every layer, environment variable, and metadata entry of the built
image and confirm no `.env` file, API key, `.git` directory, or other excluded file is present;
confirm the container process does not run as an administrator account; run a vulnerability scan.

**Acceptance Scenarios**:

1. **Given** a `.env` file exists in the project folder at build time, **When** the image is built,
   **Then** the `.env` file and its values are absent from every layer, the image history, and the
   image metadata.
2. **Given** a running container, **When** the process identity is checked, **Then** it runs as a
   non-administrator (non-root) user.
3. **Given** a built image, **When** a vulnerability scan is run, **Then** it reports no critical or
   high-severity vulnerabilities that have an available fix; otherwise publishing is blocked.

---

### Edge Cases

- The `.env` file is missing or empty at run time → the agent fails fast with a clear message and
  does not start in a degraded or anonymous mode.
- The `.env` file contains an invalid or revoked key → the agent reports an authentication failure
  from the provider without echoing the key.
- Only the Claude key is provided and the OpenAI key is absent (or vice versa) → the agent starts
  using whichever provider is configured, and fails fast only if the configured provider's key is
  missing.
- The maintainer accidentally adds secrets to a different file name (e.g., `.env.local`,
  `.env.production`) → all `.env*` variants except the placeholder-only `.env.example` are excluded
  from the build.
- The image is pulled on an Apple Silicon (ARM) machine versus an Intel/AMD server → it runs on both.
- The container receives a stop signal → it shuts down gracefully within a few seconds.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The project MUST provide a reproducible way to build a container image of the agent
  from the repository with a single documented command.
- **FR-002**: The image MUST be publishable to the registry repository
  `entrepataseturnos/entrepataseturnos-agent`, with documented tag-and-push steps.
- **FR-003**: Each published release MUST carry an immutable version tag (matching the project
  version) and MAY additionally update the `latest` tag.
- **FR-004**: Secrets (OpenAI API key, Claude API key, MCP server tokens) MUST be supplied only at
  container run time (e.g., from the local `.env` file or the host's environment); they MUST NOT be
  present in the image, its layers, its build history, or its metadata.
- **FR-005**: The build MUST exclude `.env` and all `.env*` variants (except a placeholder-only
  `.env.example`), version-control metadata, local caches, virtual environments, and spec/editor
  tooling folders from the image contents.
- **FR-006**: The project MUST provide a `.env.example` file listing every setting the container
  needs, with placeholder values only, including the OpenAI API key setting referenced by the user.
- **FR-007**: The agent inside the container MUST validate required settings at startup and exit
  with a non-zero status and a clear, secret-free message when a required setting is missing.
- **FR-008**: The container MUST run as a non-root user and MUST NOT require elevated privileges.
- **FR-009**: The image MUST contain only what is needed to run the agent (no build tools, test
  suites, or source-control data).
- **FR-010**: The image MUST be scanned for known vulnerabilities before publishing; critical or
  high-severity findings with an available fix MUST block publishing.
- **FR-011**: The image MUST run on both 64-bit Intel/AMD and 64-bit ARM hosts.
- **FR-012**: The container MUST shut down gracefully when it receives a stop signal.
- **FR-013**: Agent logs MUST go to the container's standard output/error so they are visible with
  the container runtime's standard log tooling, with secrets redacted (constitution Principle VII).
- **FR-014**: The repository MUST document how to build, run (with `.env`), tag, scan, and push the
  image.

### Key Entities

- **Container Image**: The packaged, runnable agent. Attributes: repository name
  (`entrepataseturnos/entrepataseturnos-agent`), version tag, supported architectures, run-as user.
- **Runtime Configuration**: The set of settings supplied when the container starts (provider API
  keys, provider/model selection, MCP server settings). Lives in the maintainer's git-ignored `.env`
  file or the host environment; never inside the image.
- **Configuration Template (`.env.example`)**: A committed, secret-free list of all settings with
  placeholder values, used to create a local `.env`.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: A maintainer starting from a clean clone and a valid `.env` can build and start the
  agent container in under 10 minutes by following only the project documentation.
- **SC-002**: Inspection of the published image finds 0 occurrences of API keys, `.env` files, or
  source-control data.
- **SC-003**: The published image passes the vulnerability scan with 0 critical or high-severity
  findings that have an available fix.
- **SC-004**: The same published version starts successfully on both an ARM laptop and an
  Intel/AMD server.
- **SC-005**: Starting the container without the required API key fails within 5 seconds with a
  message that names the missing setting and contains no secret values.
- **SC-006**: The container stops cleanly within 10 seconds of receiving a stop request.

## Assumptions

- "OPEN_API token" refers to the OpenAI API key; the setting name will follow the OpenAI convention
  (`OPENAI_API_KEY`) unless the maintainer prefers otherwise. A Claude (Anthropic) API key setting
  is included as optional, since the constitution requires both providers to be supported.
- The `.env` file stays on the maintainer's machine and is passed to the container at run time; it
  is never copied into the image. It is already listed in `.gitignore`.
- The registry is Docker Hub, and the maintainer already owns or controls the
  `entrepataseturnos` namespace and pushes manually; automated CI/CD publishing is out of scope for
  this feature and may be a later spec.
- The agent's application code does not exist yet; this feature packages whatever runnable agent
  entry point exists on the branch and, at minimum, a startup that validates configuration and
  reports readiness. Agent features themselves are separate specs.
- The registry repository is public or private at the maintainer's choice; either way the image
  must be safe to make public.
- Local orchestration of multiple containers (e.g., running MCP servers alongside the agent) is out
  of scope; MCP servers are reached over their configured endpoints.
