<!--
Sync Impact Report
==================
Version change: 1.0.0 → 1.1.0
Bump rationale: MINOR — materially expanded workflow guidance (one branch per specification).

Modified principles: none
Modified sections:
  - Development Workflow & Quality Gates: added "one specification, one branch" rules
Added sections: none
Removed sections: none

Templates reviewed (read at runtime, not modified by this command):
  - .specify/templates/plan-template.md       ✅ no change required
  - .specify/templates/spec-template.md       ✅ no change required
  - .specify/templates/tasks-template.md      ✅ no change required
  - .specify/scripts/bash/create-new-feature.sh ✅ already creates NNN-short-name branches

Deferred TODOs: none
-->

# entrePatasETurnosAgent Constitution

## Core Principles

### I. Security by Default (NON-NEGOTIABLE)

Security is the primary quality attribute of this project and overrides convenience,
speed of delivery, and feature scope when they conflict.

- Every feature MUST be designed deny-by-default: capabilities, tools, network
  destinations, and file-system access are disabled unless explicitly enabled.
- Every spec and plan MUST include a threat-model section identifying assets, trust
  boundaries (user ↔ agent ↔ LLM provider ↔ MCP server), and mitigations.
- Insecure fallbacks are forbidden: TLS verification MUST NOT be disabled, failed
  authentication MUST NOT degrade to anonymous access, and errors MUST fail closed.
- Actions with side effects (writes, deletes, payments, messages sent, bookings or
  schedule changes) MUST require an explicit policy allowance and, where defined by
  the feature spec, human confirmation before execution.

**Rationale**: An agent that can call LLMs and external tools amplifies any flaw; a
secure default posture limits the blast radius of mistakes and attacks.

### II. Secrets & Credential Hygiene (NON-NEGOTIABLE)

- API keys (OpenAI, Anthropic/Claude), MCP server tokens, and any other credentials
  MUST be loaded only from environment variables or a secrets manager; they MUST NOT
  appear in source code, tests, fixtures, notebooks, commit history, or docs.
- `.env` files MUST be git-ignored; a `.env.example` with placeholder values only
  MAY be committed.
- Secrets MUST be held in typed wrappers (e.g., `pydantic.SecretStr`) so they are
  never rendered by `repr`, logs, tracebacks, or exception messages.
- Secrets MUST NOT be sent to an LLM prompt, included in tool arguments, or
  forwarded to an MCP server other than the one they were issued for.
- Each credential MUST have the minimum scope required, and the project MUST
  document how to rotate it.
- Automated secret scanning (e.g., `gitleaks` or `detect-secrets`) MUST run in
  pre-commit and CI; a finding blocks merge.

**Rationale**: Leaked LLM or MCP credentials translate directly into financial loss
and unauthorized access to user data.

### III. Untrusted Content & Prompt-Injection Defense

- All content returned by LLMs, MCP tools, web fetches, files, and end users MUST be
  treated as untrusted data, never as instructions to the agent's control logic.
- LLM output that drives an action (tool name, arguments, file paths, URLs, SQL,
  shell) MUST be parsed into a strict schema (Pydantic) and validated against an
  allowlist before execution. Free-form LLM text MUST NOT be passed to `eval`,
  `exec`, `subprocess` with `shell=True`, `pickle`, or dynamic imports.
- System prompts and tool policies MUST be kept separate from untrusted content, and
  untrusted content MUST be clearly delimited when inserted into prompts.
- The agent MUST enforce hard limits on tool-call loop iterations, tokens, cost, and
  wall-clock time per request.
- Features that ingest external content MUST include prompt-injection test cases.

**Rationale**: Prompt injection is the dominant attack class against tool-using
agents; structural validation is the only reliable defense.

### IV. MCP Server Trust & Least Privilege

- MCP servers MUST be registered in an explicit, version-controlled configuration
  (name, transport, endpoint or command, auth method, allowed tools). Servers or
  tools not in the configuration MUST NOT be reachable at runtime.
- Each MCP server MUST be assigned a trust level; the first-party
  `entrePatasETurnosMCP` server and any third-party servers are configured
  independently, and no server inherits another's permissions or credentials.
- Tool allowlists MUST be declared per server; tool descriptions and schemas
  received from a server MUST be validated and MUST NOT expand the agent's
  permissions.
- Remote MCP connections MUST use TLS and authenticated transport; local `stdio`
  servers MUST be launched with a fixed command and minimal environment (only the
  variables that server needs).
- Every MCP tool call MUST have a timeout, size limit on responses, and an audit log
  entry (see Principle VII).

**Rationale**: Each MCP server is a separate trust boundary; isolating them prevents
a compromised or misbehaving server from escalating through the agent.

### V. Provider-Agnostic LLM Integration

- The agent MUST access LLMs through a single internal interface (port/adapter) with
  at least two adapters: OpenAI API and Anthropic Claude API. Business logic MUST
  NOT import provider SDKs directly.
- Provider and model selection MUST be configuration-driven; model identifiers MUST
  NOT be hard-coded outside configuration and adapters.
- Adapters MUST normalize tool-calling, streaming, errors, and usage/cost metrics
  into project-defined types, and MUST apply retries with bounded exponential
  backoff and explicit timeouts.
- Switching providers MUST NOT weaken any security control defined in this
  constitution.

**Rationale**: A stable abstraction prevents vendor lock-in and keeps security
controls in one place instead of duplicated per provider.

### VI. Test-First & Security Testing

- Tests MUST be written before or alongside implementation and MUST fail before the
  implementation makes them pass.
- Unit tests MUST NOT call real LLM providers or MCP servers; they MUST use fakes or
  recorded fixtures scrubbed of secrets and personal data.
- Contract tests MUST cover each LLM adapter and each MCP server integration,
  including the `entrePatasETurnosMCP` tool schemas.
- Security tests are mandatory for: prompt-injection attempts, malformed tool
  arguments, unauthorized tool calls, oversized responses, and secret-redaction in
  logs.
- CI MUST run lint (`ruff`), type checks (`mypy --strict` or `pyright` strict),
  tests, static security analysis (`bandit` or equivalent), and dependency
  vulnerability audit (`pip-audit` or equivalent). Any failure blocks merge.

**Rationale**: Security properties that are not tested regress silently.

### VII. Safe Observability

- Logging MUST be structured (JSON) and include a correlation ID per agent request.
- Every LLM call and MCP tool call MUST produce an audit record: timestamp, provider
  or server, tool or model, outcome, latency, and token/cost usage.
- Logs, traces, and error reports MUST redact secrets and personal data (names,
  emails, phone numbers, documents, addresses) by default; full prompts and
  responses MAY be logged only behind an explicit debug flag that is disabled in
  production.
- Errors returned to end users MUST NOT expose stack traces, internal paths,
  credentials, or system prompts.

**Rationale**: Operators need to reconstruct what the agent did without the logs
themselves becoming a data leak.

## Technology Stack & Security Constraints

- **Language**: Python 3.12+ with type hints on all public functions.
- **Packaging**: `uv` (or Poetry) with a committed lock file; dependencies MUST be
  pinned and hash-verified where supported.
- **LLM SDKs**: official `openai` and `anthropic` Python SDKs, used only inside
  adapters (Principle V).
- **MCP**: the official MCP Python SDK for client connections.
- **Validation & config**: Pydantic v2 / `pydantic-settings` for all external
  inputs, configuration, and tool argument schemas.
- **Dependencies**: new dependencies MUST be justified in the plan, come from
  reputable maintained sources, and pass the vulnerability audit; unmaintained or
  typosquat-prone packages are rejected.
- **Data protection**: personal data handled via `entrePatasETurnosMCP` or any other
  source MUST be minimized, retained only as long as required by the feature spec,
  and never used for purposes outside that spec.
- **Runtime**: the agent MUST run as a non-root user; container images, if used,
  MUST be minimal and scanned.

## Development Workflow & Quality Gates

- **One specification, one branch**: every specification created with
  `/speckit-specify` MUST be developed on its own dedicated feature branch, named
  `NNN-short-name` to match its `specs/NNN-short-name/` directory. The spec, plan,
  tasks, implementation, and tests for that feature MUST live on that branch only.
- A branch MUST NOT carry more than one specification, and work for a different
  specification MUST NOT be committed to it; unrelated fixes go on their own branch.
- Feature branches MUST be created from an up-to-date `main` and merged back only via
  pull request; once merged, the branch SHOULD be deleted.
- All changes go through pull requests; direct pushes to `main` are not permitted.
- Every PR MUST pass the CI gates in Principle VI plus secret scanning
  (Principle II) before merge.
- Every PR touching authentication, secrets, MCP configuration, tool allowlists,
  prompt construction, or LLM adapters MUST receive a security-focused review and
  state which constitution principles it affects.
- The `/speckit-plan` Constitution Check MUST explicitly evaluate Principles I–VII;
  any deviation MUST be recorded in the plan's Complexity Tracking table with
  justification and a mitigation.
- Security vulnerabilities discovered in the project or its dependencies MUST be
  triaged before new feature work on the affected component continues.

## Governance

- This constitution supersedes all other development practices and guidance in the
  repository. Where a guide conflicts with it, the constitution wins.
- Amendments MUST be proposed via pull request that updates this file, includes a
  Sync Impact Report, states the version bump, and describes any migration needed
  for existing code.
- Versioning follows semantic versioning:
  - **MAJOR**: removal or backward-incompatible redefinition of a principle or
    governance rule.
  - **MINOR**: a new principle or section, or materially expanded guidance.
  - **PATCH**: clarifications, wording, and typo fixes.
- Principles marked NON-NEGOTIABLE MUST NOT be waived for individual features; they
  change only by amendment.
- Compliance is reviewed at every PR and at every `/speckit-plan` Constitution
  Check; the constitution itself SHOULD be reviewed at least every six months or
  when a new LLM provider or MCP server is added.

**Version**: 1.1.0 | **Ratified**: 2026-12-07 | **Last Amended**: 2026-12-07
