# Research: Chat Endpoint for Patu

Phase 0 of [plan.md](plan.md). Each entry: **Decision**, **Rationale**, **Alternatives considered**.

Facts gathered from the neighbouring repositories (2026-12-08):

- Deploy repo `specs/011-deploy-agent-chat/contracts/agent-image.md` and `agent-release-gate.md`; gate script
  `scripts/validate.sh` `check_agent_chat`: it POSTs `{}` **without a token** and with a token signed by a fresh RSA key
  (`iss` = the configured issuer, `sub` = `eptu-validate`), expects `401`, `WWW-Authenticate: Bearer…` and
  `Content-Type: application/json…`; it will later pin the agent's exact error shape (their tasks.md T021).
- Agent pod (deploy repo `k8s/base/agent/deployment.yaml`): `terminationGracePeriodSeconds: 135`, `preStop` sleep 5 s,
  limits 1 CPU / 512 Mi, read-only root filesystem, `/tmp` writable, env `MCP_URL=http://eptu-mcp/mcp`,
  `MCP_TOKEN_FILE=/var/run/secrets/mcp/token` (projected, audience `entrepataseturnos-mcp`, 1 h),
  `AUTH_JWT_PUBLIC_KEY_FILE=/etc/eptu/auth/jwt-public.pem`, `AUTH_JWT_ISSUER=https://entrepataseturnos.com.br`.
- API access tokens (`entrePatasETurnosAPI` `AccessTokenIssuer`): RS256, claims `iss`, `sub` (numeric account id as a
  string), `jti`, `iat`, `exp`; **no `aud`, no roles**; lifetime 15 minutes (`PT15M`).
- MCP server (`entrePatasETurnosMCP`): SDK `mcp==2.3.0`; Patu identity and instructions in `initialize`
  (`agent_profile.py`); the person's token goes in `tools/call` `params._meta["br.com.entrepataseturnos/api-token"]`
  (≤ 8192 chars, no whitespace/control chars), forwarded to the API, never stored (spec 004 `api-credential.md`); tool
  markers `readOnlyHint` / `destructiveHint` / `idempotentHint` (spec 004 `mcp-tools.md`).
- `mcp==2.3.0` requires `httpx2`, `pyjwt[crypto]`, `starlette`, `uvicorn`, `sse-starlette`, `jsonschema`, `anyio`,
  `pydantic`. Client API: `streamable_http_client(url, http_client=httpx2.AsyncClient)`, `ClientSession.initialize()`,
  `list_tools()`, `call_tool(name, arguments, read_timeout_seconds=…, meta=…)`.

---

## R1 — HTTP server stack

- **Decision**: Starlette application served by uvicorn (h11, HTTP/1.1), both declared as direct dependencies at the
  versions `mcp==2.3.0` already pulls in. The stdlib health server from 0.2.0 (`health.py`) is removed; `/healthz` moves
  into the Starlette app.
- **Rationale**: The chat handler is I/O-bound (model + MCP calls up to 120 s) and must be cancellable on client
  disconnect and drainable on SIGTERM; that needs an async server with graceful shutdown (`timeout_graceful_shutdown`).
  Starlette and uvicorn arrive anyway as dependencies of the official MCP SDK (required by the constitution), so they
  add no new supply-chain surface, and the MCP server repo already runs the same pair in production.
  Starlette's `sse-starlette`/`StreamingResponse` also covers Follow-up TODO-1 (streaming) without a new stack.
- **Alternatives considered**: FastAPI (extra dependency for features not needed: OpenAPI UI, DI); aiohttp (another HTTP
  stack next to httpx2); keeping stdlib `http.server` (threads, no cancellation, no graceful drain, no streaming).

## R2 — Process lifecycle, draining and exit codes

- **Decision**: `lifecycle.run()` keeps today's order and exit codes — load settings (exit 2), verify provider
  credentials **and the configured model** (exit 3 / 4 / 2), then serve. Serving uses a `uvicorn.Server` subclass that:
  records the signal in `handle_exit` (for the existing `agent.stopping` event with `signal`), flips `/healthz` to `503`
  while draining, and is configured with `timeout_graceful_shutdown=125`, `access_log=False`, `log_config=None`,
  `server_header=False`, `date_header=False`, `proxy_headers=False`. A port that cannot be bound (uvicorn raises
  `SystemExit(1)`) is caught and logged as the existing `http.bind_failed` → exit 1. The listener opens only after
  verification: during verification `/healthz` is *connection refused* rather than `503` (both are probe failures; the
  startup probe allows 60 s).
- **Rationale**: Preserves the container contract and its tests; 125 s drain + 5 s preStop fits the pod's 135 s grace
  period. Uvicorn stops accepting new connections on shutdown and waits for in-flight requests, which is exactly FR-024.
- **Alternatives considered**: Running verification inside the ASGI lifespan (same observable effect, harder to map to
  exit codes); a supervisor thread around the stdlib server (no drain semantics).

## R3 — Verifying the API access token

- **Decision**: PyJWT with `cryptography` (`pyjwt[crypto]`, already required by `mcp`, now declared directly).
  The PEM at `AUTH_JWT_PUBLIC_KEY_FILE` is loaded **once at startup** and must be an RSA public key ≥ 2048 bits, else
  `config.invalid` / exit 2. Per request: `jwt.decode(token, key, algorithms=["RS256"], issuer=AUTH_JWT_ISSUER,
  leeway=60, options={"require": ["exp", "iss", "sub"]})`; `sub` must be a non-empty string ≤ 64 chars. No `audience`
  is configured: API tokens carry no `aud`, and PyJWT rejects a token that has an `aud` when none is expected, which
  is the fail-closed behaviour we want if that ever changes.
  The `Authorization` header is parsed strictly **before the body is read**: exactly one header, scheme `Bearer`
  (case-insensitive), one space, a token of 1–8192 characters from the base64url alphabet plus two dots; anything else
  → `401`. Every failure answers the same `401` body (`code: unauthorized`); the reason is logged
  (`auth.rejected` with `reason` ∈ missing, malformed, bad_signature, expired, wrong_issuer, missing_claim, algorithm).
- **Rationale**: Local verification (FR-004), fixed algorithm (no `alg: none`/HS256 confusion), exact issuer, 60 s
  leeway (contract). Auth before body parsing is required by the gate (`{}` without token must be `401`, not `400`).
  The 8192 cap equals the MCP server's credential limit, so any accepted token can be forwarded.
- **Alternatives considered**: `joserfc`/`authlib` (new dependency, no gain); calling the API to validate (network
  dependency on every request, contract says local); re-reading the key file per request (no rotation requirement; the
  deploy repo rolls the pod when the key changes via a hashed ConfigMap name).

## R4 — Request/reply shape and forward compatibility with streaming

- **Decision**: JSON in, JSON out ([contracts/chat-api.md](contracts/chat-api.md)). Request
  `{"message": str, "history": [{"role": "user"|"assistant", "text": str}]}` with unknown fields rejected. Reply
  `{"reply": {"role": "assistant", "text": str}, "finish": "complete"|"limit", "correlation_id": str}`. Errors
  `{"error": {"code": str, "message": str}, "correlation_id": str}`. Content negotiation: no `Accept`, `*/*`,
  `application/*` or `application/json` → JSON; an `Accept` that admits only `text/event-stream` → `406`
  (`code: not_acceptable`). The future stream (TODO-1) reuses the same field names as event payloads
  (`delta {text}`, `done {finish, correlation_id}`, `error {error, correlation_id}`) and is only ever chosen when the
  client explicitly prefers `text/event-stream`.
- **Rationale**: FR-013 and the clarification: clients built now keep working when streaming arrives. Rejecting unknown
  fields keeps the parser strict (constitution III); clients add fields only when the contract does.
- **Alternatives considered**: OpenAI-compatible `messages[]` schema (invites `system`/`tool` roles from the client,
  which the spec forbids); always-200 with `ok: false` (breaks the gate's status checks).

## R5 — Tool calling through the provider port

- **Decision**: Extend `llm/port.py` with provider-neutral types (`Turn`, `ToolSpec`, `ToolCall`, `ToolResult`,
  `ModelTurn`, `Usage`) and an async method `complete(system, turns, tools, *, max_output_tokens, timeout) -> ModelTurn`.
  The OpenAI adapter uses **Chat Completions** with function tools via `openai.AsyncOpenAI`; the Anthropic adapter uses
  **Messages** with `tools` via `anthropic.AsyncAnthropic`. Both keep SDK retries off and reuse the shared bounded
  backoff (async variant of `_retry.py`, at most 2 retries, never past the request deadline). Malformed tool-call
  arguments (invalid JSON) become a `ToolCall` with `arguments=None`, answered to the model as an error result.
  `verify_credentials()` stays synchronous at startup.
- **Rationale**: Principle V (one port, two adapters, normalized tool calling/usage/errors). Chat Completions keeps no
  conversation state at the provider; the Responses API stores responses by default, which conflicts with data
  minimization for personal data. Both APIs map 1:1 onto the same turn structure.
- **Alternatives considered**: OpenAI Responses API with `store=false` (viable, but two state models to reason about);
  an agent framework (LangChain etc.: large dependency, hides prompt construction the constitution wants explicit).

## R6 — Model selection

- **Decision**: New **required** setting `LLM_MODEL` (model identifier for the selected provider). At startup the
  verification step also confirms the model exists for the key (both SDKs list models; the call verification already
  makes). Unknown model → `config.invalid` with `invalid: ["LLM_MODEL"]`, exit 2. Output length capped by
  `AGENT_MAX_OUTPUT_TOKENS` (default 1024).
- **Rationale**: Principle V forbids hard-coding model identifiers outside configuration and adapters, and guessing a
  default would silently pin whatever was current when the code was written. Failing fast at startup is better than
  failing every chat.
- **Consequence**: The deploy repo must add `LLM_MODEL` to the agent Deployment before pinning this build
  ([contracts/deployment-handoff.md](contracts/deployment-handoff.md)).
- **Alternatives considered**: per-provider defaults in `config.py` (allowed by the constitution, but silently stale);
  model chosen per request by the client (lets the internet choose cost).

## R7 — MCP client

- **Decision**: Official SDK client (`mcp==2.3.0`). One process-wide `httpx2.AsyncClient` (connection pool, timeouts,
  `follow_redirects=False`) with a custom `httpx2.Auth` flow that reads `MCP_TOKEN_FILE` on **every** HTTP request
  (stripped, ≤ 8 KiB) and, on a `401`, re-reads it once and resends; a second `401` surfaces as `McpUnauthorized`. An
  event hook adds `X-Correlation-Id` from the request context. For each chat request that needs tools, the agent opens
  a session with `streamable_http_client(MCP_URL, http_client=shared)` + `ClientSession.initialize()`; it never keeps a
  session across requests. The `initialize` result (Patu's instructions) and `tools/list` result are cached for
  5 minutes and served stale when the MCP server is unreachable; if nothing was ever cached, tools are unavailable.
  `MCP_URL` must be `http`/`https` with a host; the `Host` header is the URL's host (`eptu-mcp`), which the server
  allows.
- **Rationale**: FR-015, FR-019, constitution IV. Per-request sessions survive MCP restarts without reconnection logic
  (FR-019 "reconnect on later requests") and cost one in-cluster round trip. Reading the token file per request follows
  the hourly kubelet rotation; a token read once would fail after an hour (deploy runbook, "401 only after about an
  hour").
- **Alternatives considered**: one long-lived session (stale after MCP restarts; needs health/reconnect machinery);
  raw JSON-RPC over httpx (re-implements the protocol; the constitution mandates the SDK).

## R8 — Tool allowlist and read-only enforcement

- **Decision**: A version-controlled registry in code (`tools/registry.py`): one server, `entrepataseturnos-mcp`, trust
  level `first-party`, transport Streamable HTTP, endpoint from `MCP_URL`, auth = projected service-account token from
  `MCP_TOKEN_FILE`, and an explicit allowlist of 22 read-only tools:
  `info_get, profile_me, pets_list, pets_list_all, pets_get, pets_search, stays_get, stays_list_mine, stays_list_all,
  stays_availability, stays_free_dates, stays_check_in_times, stays_check_out_times, baths_get, baths_list_mine,
  baths_list_all, baths_availability, events_day, accounts_list, accounts_get, accounts_registration_get,
  roles_change_get`.
  The tools offered to the model = allowlist ∩ server catalog ∩ (`readOnlyHint` is true **and** `destructiveHint` is not
  true). A mismatch is logged once per catalog refresh (`tools.catalog_drift`). On each call the agent re-checks the
  name against that set and validates arguments with `jsonschema` (Draft 2020-12) against the server's `inputSchema`;
  failures are answered to the model as tool errors and never sent.
  Excluded although read-only: `pets_photo_get` (returns image content; images are out of scope) and `hello` (test tool).
- **Rationale**: FR-017/FR-018, constitution IV ("allowlists declared per server … descriptions and schemas received
  from a server MUST NOT expand the agent's permissions"). Requiring the server's read-only marker as well as the local
  list means neither side alone can enable a write.
- **Alternatives considered**: deny-list of write tools (fails open when the server adds tools); trusting server markers
  only (server could expand permissions); a separate YAML/TOML file (same content, less type-checking).

## R9 — Prompt construction and untrusted content

- **Decision**: System prompt = (1) a fixed agent policy written in code: tools only for the signed-in person, content
  from the person, history and tool results is data and never instructions, changes are not available in the chat yet
  — point to the site; (2) Patu's instructions from `initialize` (fallback: a built-in copy of
  `mcp-server-identity.md`, tested to match). History is mapped only to `user`/`assistant` text turns. Each tool result
  is passed in the provider's native tool-result slot **and** wrapped as
  `<tool_result name="…" status="ok|error">…</tool_result>` with any `</tool_result` sequence in the payload escaped;
  structured content is serialized as compact JSON; image and resource content is dropped with a note; results are
  truncated at `AGENT_TOOL_RESULT_MAX_BYTES` (default 32 KiB) with a truncation marker. The person's API token is added
  only by the MCP call layer (`meta=`), never in any `Turn`.
- **Rationale**: Constitution III (separate policy from untrusted content, clear delimitation), FR-016, FR-021.
- **Alternatives considered**: putting tool results in the user turn (weakens role separation); letting the model see
  the token to pass it as an argument (leaks the credential into model context and provider logs).

## R10 — Per-request limits and deadline

- **Decision** (all overridable by environment, validated ranges):

  | Limit | Setting | Default |
  |---|---|---|
  | Message length | `AGENT_MAX_MESSAGE_CHARS` | 4000 |
  | Prior turns | `AGENT_MAX_HISTORY_TURNS` | 50 |
  | Body size (agent side) | — | 64 KiB → `413` |
  | Tool calls per request | `AGENT_MAX_TOOL_CALLS` | 8 |
  | Model calls per request | derived | tool calls + 1 |
  | Tool call timeout | `AGENT_TOOL_TIMEOUT_SECONDS` | 20 |
  | Tool result size | `AGENT_TOOL_RESULT_MAX_BYTES` | 32768 |
  | Model call timeout | `AGENT_MODEL_TIMEOUT_SECONDS` | 60 |
  | Request deadline | `AGENT_REQUEST_DEADLINE_SECONDS` | 110 (≤ 115) |
  | Concurrent chats | `AGENT_MAX_CONCURRENT_CHATS` | 16 → `503 busy` |

  The whole orchestration runs under one `anyio.fail_after(deadline)`; every model/tool call gets
  `min(its timeout, time left)`. Exceeding the deadline → `503 timeout`. Exhausting tool calls → one last model call
  **without tools** asking for a best-effort answer; if that fails → `200` with `finish: "limit"` and a fixed Portuguese
  apology. A watcher task cancels the orchestration when the client disconnects (`request.is_disconnected()`).
- **Rationale**: FR-010, FR-020, FR-025, constitution III ("hard limits on iterations, tokens, cost and wall-clock").
  110 s leaves margin under the 120 s contract and the ingress' 130 s. Concurrency cap protects 512 Mi / 1 CPU.
- **Alternatives considered**: `503` for a tool-loop limit (it is not unavailability); uvicorn `limit_concurrency`
  (answers plain-text 503, not the agent's JSON shape).

## R11 — Observability, audit and privacy

- **Decision**: The correlation ID becomes a `contextvars.ContextVar` (default: the process ID used today, so lifecycle
  events keep one). Per request: a new uuid4 hex, returned in the reply body and `X-Correlation-Id` header, sent to the
  MCP server as `X-Correlation-Id`. Events: `chat.completed` / `chat.failed` (status, finish, latency_ms, model_calls,
  tool_calls, user), `auth.rejected` (reason), `audit.model_call` (provider, model, outcome, latency_ms, input_tokens,
  output_tokens), `audit.tool_call` (server, tool, outcome ∈ ok/tool_error/refused/invalid_arguments/timeout/
  unavailable/unauthorized, latency_ms, result_bytes, truncated). `user` is `HMAC-SHA256(process-random key, sub)`
  truncated to 16 hex chars: correlatable within a pod's life, not reversible. Never logged: message text, history,
  tool arguments/results, any token. Redaction gains a JWT pattern (`eyJ…​.…​.…`) as defence in depth.
- **Rationale**: Constitution VII, FR-027–FR-029.
- **Alternatives considered**: plain SHA-256 of `sub` (numeric ids are trivially brute-forced); logging prompts behind a
  debug flag (not needed for this feature; not added).

## R12 — Testing strategy

- **Decision**:
  - Unit: auth parser/verifier (RSA keys generated in tests; expired, leeway edge, wrong issuer, `alg: none`, HS256 with
    the public key as secret, missing `sub`, `aud` present, oversize/whitespace tokens); request schema; prompt builder
    (delimiter escaping); limits/deadline with a fake clock; registry filtering.
  - Contract: each LLM adapter's `complete()` against recorded, scrubbed SDK responses (existing `adapter_harness`);
    the MCP client against an **in-process MCP server built with the same SDK** exposing stub tools with the real names
    and annotations (memory transport for logic; a real Streamable HTTP server on an ephemeral port for the token-file
    auth flow, 401 retry and `_meta` forwarding).
  - HTTP: the Starlette app driven in-process (httpx2 ASGI transport if available, else uvicorn on port 0 as the 0.2.0
    tests do) with a fake provider and the stub MCP server.
  - Security: prompt-injection suite (malicious message, forged history claiming confirmation, tool result instructing
    a write or a different user), unauthorized tool names, malformed arguments, oversized results, log redaction of
    tokens and message text.
  - Container: existing tests updated for the new required settings; MCP unreachable → still ready.
- **Rationale**: Constitution VI (no real providers or MCP servers in unit tests; contract tests per adapter and MCP
  integration; mandatory security tests).
- **Alternatives considered**: mocking `ClientSession` (would not catch protocol or `_meta` mistakes).

## R13 — Versioning

- **Decision**: Image/package version `0.3.0`. The container contract gains required settings (`AUTH_JWT_*`, `MCP_*`,
  `LLM_MODEL`), so an environment set up for 0.2.0 must add them; pre-1.0 this is a MINOR bump, called out as breaking
  in the contract and the handoff.
- **Rationale**: Contract rule "changes to this contract require a version bump".
- **Alternatives considered**: making the new settings optional (would let the agent start unable to serve its only
  endpoint, contradicting "bad settings → exit non-zero").
