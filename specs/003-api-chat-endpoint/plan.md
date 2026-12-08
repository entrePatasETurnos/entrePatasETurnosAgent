# Implementation Plan: Chat Endpoint for Patu

**Branch**: `003-api-chat-endpoint` | **Date**: 2026-12-08 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/003-api-chat-endpoint/spec.md`

## Summary

Give the agent its one public conversation, `POST /api/chat`: verify the API access token locally (RS256, exact
issuer, 60 s leeway) before anything else; take a JSON message plus client-held history; run a bounded
model ⇄ read-only-MCP-tool loop as the signed-in person (their token travels in the MCP call's `_meta`, never in the
model's context); answer one JSON reply within 120 s, or a JSON error. The process moves from the stdlib health server
to Starlette + uvicorn (both already dependencies of the official MCP SDK), drains in-flight chats for up to 125 s on
SIGTERM, and keeps `/healthz` independent of the model and MCP. Streaming (TODO-1) and write tools (TODO-2) are
deferred; the reply shape and content negotiation reserve room for streaming.

## Technical Context

**Language/Version**: Python 3.12 (`.python-version`; image `python:3.12-slim-bookworm`)

**Primary Dependencies**: existing `openai` 3.65, `anthropic` 2.17, `httpx2` 2.18, `pydantic` 2, `pydantic-settings`;
new direct: `mcp==2.3.0` (official MCP SDK, client), and — already transitive through `mcp`, declared because we import
them — `starlette`, `uvicorn`, `pyjwt[crypto]`, `jsonschema`, `anyio` (research R1, R3, R7, R8)

**Storage**: N/A (stateless; in-memory 5-minute caches of MCP `initialize` and `tools/list`)

**Testing**: pytest (+ anyio plugin for async tests), in-process MCP server built with the same SDK, fake LLM provider,
RSA keys generated in tests, recorded scrubbed SDK responses for adapter contract tests; Docker container tests
(`-m container`) (research R12)

**Target Platform**: Linux container, `linux/amd64` + `linux/arm64`, microk8s pod: 1 replica, 1 CPU / 512 Mi,
read-only root FS, non-root uid 10001, behind ingress-nginx

**Project Type**: single-project web service (Python package `entrepataseturnos_agent`)

**Performance Goals**: auth rejections < 1 s (SC-002); typical tool-using answer < 15 s for 90% (SC-003); up to 16
concurrent chats per pod (ingress caps 4 connections and 30 rpm per client)

**Constraints**: reply complete ≤ 120 s (deadline 110 s); drain ≤ 125 s inside the pod's 135 s grace period (5 s
preStop); request body ≤ 64 KiB; no conversation state; no TLS/CORS/rate limiting in the agent; logs without tokens or
message content; `/healthz` must not touch dependencies

**Scale/Scope**: one public endpoint + health; 22 read-only MCP tools; two LLM adapters gain tool calling; about 10 new
modules

## Constitution Check

*GATE: evaluated before Phase 0 and re-checked after Phase 1 design (result below).*

| Principle | Assessment | Status |
|---|---|---|
| **I. Security by Default** (non-negotiable) | Deny-by-default: explicit 22-tool read-only allowlist intersected with the server's read-only markers (R8); no write tools at all in this release, so the side-effect rule is satisfied by exclusion; auth fails closed with a fixed algorithm before any cost (R3); unexpected errors → generic `500`; threat model in spec, extended below. Plain HTTP between in-cluster components: see Complexity Tracking. | PASS (1 justified deviation) |
| **II. Secrets & Credential Hygiene** (non-negotiable) | Provider key, MCP token and person's token held as `SecretStr` / read per call, never logged (JWT redaction pattern added, R11), never in prompts or tool arguments (R9). The person's API token is forwarded only to the single first-party MCP server, which is that token's designated carrier to the API (MCP `api-credential.md`): see Complexity Tracking. gitleaks unchanged in pre-commit/CI. | PASS (1 justified deviation) |
| **III. Untrusted Content & Prompt Injection** | Tool calls parsed into typed `ToolCall`s, name checked against the allowlist, arguments validated with JSON Schema before execution (R8); history restricted to user/assistant text; tool results delimited and escaped (R9); hard limits on tool calls, model calls, output tokens, tool result size and wall-clock (R10); prompt-injection test suite (R12). No `eval`/`exec`/shell. | PASS |
| **IV. MCP Server Trust & Least Privilege** | Version-controlled registry: one server, trust `first-party`, transport, endpoint, auth, allowlist (R8); server descriptions cannot add tools; every call has a timeout, result size cap and audit record (R7–R11). Remote connection uses authenticated transport (service-account token) but not TLS: see Complexity Tracking. | PASS (1 justified deviation) |
| **V. Provider-Agnostic LLM Integration** | Tool calling added to the existing port with normalized types; both OpenAI and Anthropic adapters implement it; SDK retries off, shared bounded backoff, explicit timeouts; model from `LLM_MODEL` config, never hard-coded (R5, R6). Business logic (`chat/`) imports no SDK. | PASS |
| **VI. Test-First & Security Testing** | Tests written first per task; unit tests use fakes only; contract tests for both adapters' `complete()` and for the MCP integration against a same-SDK server with the real tool names/annotations; mandatory security tests listed in R12; CI gates unchanged (ruff, mypy strict, pytest, bandit, pip-audit, gitleaks). | PASS |
| **VII. Safe Observability** | Per-request correlation ID (contextvar) on every line and sent to MCP; audit record per model call and per tool call with outcome, latency and token usage; pseudonymous user id; no message/tool payloads in logs; sanitized client errors (R11). | PASS |
| **Workflow**: one spec, one branch | Spec lives in `specs/003-api-chat-endpoint/`, but the working copy is still on the merged `002-ci-publish-deploy` branch. **Action before `/speckit-tasks` commits anything**: `git switch -c 003-api-chat-endpoint origin/main` and carry the untracked spec files over. | ACTION REQUIRED |
| **Workflow**: security review | This PR touches authentication, MCP configuration, the tool allowlist, prompt construction and LLM adapters → needs a security-focused review stating Principles I–VII. | NOTED |
| **Tech stack**: new dependencies justified | `mcp` is mandated by the constitution for MCP clients; `starlette`, `uvicorn`, `pyjwt[crypto]`, `jsonschema` are its own dependencies (no new supply-chain surface), maintained, pinned in `uv.lock`, covered by `pip-audit`. | PASS |

**Post-design re-check (after Phase 1)**: unchanged — all principles PASS; the three deviations below remain the only
ones, each with mitigations reflected in the contracts.

## Project Structure

### Documentation (this feature)

```text
specs/003-api-chat-endpoint/
├── plan.md                 # This file
├── research.md             # Phase 0: decisions R1–R13
├── data-model.md           # Phase 1: settings, request/reply, port types, budget, states
├── quickstart.md           # Phase 1: validation guide
├── contracts/
│   ├── chat-api.md                    # POST /api/chat and GET /healthz
│   ├── mcp-client.md                  # what the agent sends to the MCP server; allowlist
│   ├── container-interface-changes.md # delta to the 001 container contract (0.3.0)
│   └── deployment-handoff.md          # what the deploy repo must change (LLM_MODEL) and can pin
├── checklists/requirements.md
└── tasks.md                # Phase 2 (/speckit-tasks)
```

### Source Code (repository root)

```text
src/entrepataseturnos_agent/
├── __main__.py            # unchanged entry point
├── config.py              # + LLM_MODEL, AUTH_JWT_*, MCP_*, AGENT_* limits; public key loaded/validated here
├── lifecycle.py           # verify credentials + model, then serve via web.server; exit-code mapping kept
├── log.py                 # correlation ID → ContextVar; JWT redaction pattern; pseudonym helper
├── health.py              # REMOVED (replaced by web/app.py routes)
├── web/
│   ├── app.py             # Starlette app factory: /api/chat, /healthz, 404/405 handlers, JSON errors
│   ├── auth.py            # Bearer parsing + RS256 verification → CallerIdentity
│   ├── schemas.py         # ChatRequest, Turn, ChatReply, ErrorBody (pydantic, extra=forbid)
│   ├── errors.py          # error codes → status, headers, body
│   └── server.py          # uvicorn.Server subclass: signal capture, draining flag, bind-failure mapping
├── chat/
│   ├── service.py         # orchestration loop: budget, deadline, disconnect cancel, finish=limit path
│   └── prompt.py          # system policy text, MCP instructions + fallback copy, tool-result envelope
├── tools/
│   ├── registry.py        # McpServerConfig + read-only allowlist (version-controlled)
│   ├── client.py          # SDK session per request, token-file Auth flow, 401 re-read, _meta credential
│   └── catalog.py         # cached initialize/tools_list, effective-tool filtering, argument validation
└── llm/
    ├── port.py            # + Turn, ToolSpec, ToolCall, ToolResult, ModelTurn, Usage; async complete()
    ├── _retry.py          # + async bounded retry
    ├── openai_adapter.py  # + Chat Completions tool calling (AsyncOpenAI); model existence check
    └── anthropic_adapter.py # + Messages tool use (AsyncAnthropic); model existence check

tests/
├── unit/          # test_auth, test_schemas, test_prompt, test_budget, test_registry, test_config (extended),
│                  # test_lifecycle (reworked for uvicorn), test_log (correlation contextvar, JWT redaction)
├── contract/      # test_adapters (complete() + tool calling, both providers), test_mcp_client (same-SDK server)
├── web/           # test_chat_api (status codes, order: auth before body, 406/405/404/413, healthz, drain)
├── security/      # test_prompt_injection, test_tool_policy, test_log_redaction
└── container/     # updated for required settings; MCP-down readiness; SIGTERM drain
```

**Structure Decision**: keep the single package; add `web/`, `chat/` and `tools/` subpackages so the business logic
(`chat/`) depends only on the LLM port and the tools client, never on SDKs or Starlette. `tools/` and `web/` are named so as
not to be confused with the `mcp` SDK package and the stdlib `http` package.

## Complexity Tracking

| Deviation | Why needed | Simpler alternative rejected because | Mitigation |
|---|---|---|---|
| **IV** "Remote MCP connections MUST use TLS": agent → MCP is plain HTTP (`http://eptu-mcp/mcp`) | Fixed by the deploy repo's contract and the MCP server, which serves plain HTTP inside the cluster; TLS terminates at ingress-nginx for external traffic only | Adding in-cluster TLS (cert-manager internal CA + server changes in two other repos) is a separate cross-repo feature | Traffic never leaves the node network; NetworkPolicy `eptu-mcp-ingress` admits only agent pods; every request is authenticated with a 1 h, audience-bound (`entrepataseturnos-mcp`) projected token checked by TokenReview; redirects not followed. Revisit if the MCP server ever leaves the cluster. |
| **I** "insecure fallbacks… TLS": the agent's own listener is plain HTTP | ingress-nginx terminates TLS (deploy contract `chat-route.md`); the agent is not reachable from outside the cluster except through it | Terminating TLS in the pod duplicates certificate management | NetworkPolicy `eptu-agent-ingress` admits only the ingress controller; HTTP→HTTPS redirect enforced at the edge (gate check `agent-http-redirect`). |
| **II** "Secrets MUST NOT be forwarded to an MCP server other than the one they were issued for": the person's API token (issued for the API) is sent to the MCP server | The MCP server's published contract (`api-credential.md`) makes it the token's carrier to the API: it is how tools act with the person's own permissions instead of a privileged service identity | Giving the MCP server its own privileged API identity would let a prompt-injected agent act for anyone; that is worse for least privilege | Sent only to the one first-party server in the registry, only in `_meta` (never model-visible), only for that person's own request; the server forwards it unchanged to the API and never stores or logs it; tokens live 15 min. |
