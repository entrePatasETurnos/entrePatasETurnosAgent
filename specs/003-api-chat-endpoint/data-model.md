# Data Model: Chat Endpoint for Patu

Phase 1 of [plan.md](plan.md). Nothing is persisted: every entity lives for one request or, for caches, a few minutes
in process memory.

## 1. Settings (additions to `config.Settings`)

| Field | Env var | Type / validation | Default | Required |
|---|---|---|---|---|
| `llm_model` | `LLM_MODEL` | non-empty string ≤ 200, no whitespace; must exist for the key at startup (R6) | — | yes |
| `auth_jwt_public_key_file` | `AUTH_JWT_PUBLIC_KEY_FILE` | path; readable PEM RSA public key ≥ 2048 bits, loaded once | — | yes |
| `auth_jwt_issuer` | `AUTH_JWT_ISSUER` | non-empty string, compared exactly | — | yes |
| `mcp_url` | `MCP_URL` | URL, scheme `http`/`https`, host present | — | yes |
| `mcp_token_file` | `MCP_TOKEN_FILE` | path (not read at startup; read per MCP request) | — | yes |
| `max_message_chars` | `AGENT_MAX_MESSAGE_CHARS` | int 1–16000 | 4000 | no |
| `max_history_turns` | `AGENT_MAX_HISTORY_TURNS` | int 0–200 | 50 | no |
| `max_tool_calls` | `AGENT_MAX_TOOL_CALLS` | int 0–20 | 8 | no |
| `tool_timeout_seconds` | `AGENT_TOOL_TIMEOUT_SECONDS` | float 1–60 | 20 | no |
| `tool_result_max_bytes` | `AGENT_TOOL_RESULT_MAX_BYTES` | int 1024–262144 | 32768 | no |
| `model_timeout_seconds` | `AGENT_MODEL_TIMEOUT_SECONDS` | float 5–110 | 60 | no |
| `request_deadline_seconds` | `AGENT_REQUEST_DEADLINE_SECONDS` | float 10–115 | 110 | no |
| `max_output_tokens` | `AGENT_MAX_OUTPUT_TOKENS` | int 64–8192 | 1024 | no |
| `max_concurrent_chats` | `AGENT_MAX_CONCURRENT_CHATS` | int 1–256 | 16 | no |

Existing fields (`LLM_PROVIDER`, provider keys, `AGENT_VERIFY_CREDENTIALS`, `LOG_LEVEL`, `AGENT_HOST`, `AGENT_PORT`)
are unchanged. Errors still name variables, never values. `AGENT_VERIFY_CREDENTIALS=false` also skips the model check.

## 2. HTTP request side

### ChatRequest (body of `POST /api/chat`)

| Field | Type | Rules |
|---|---|---|
| `message` | string | 1…`max_message_chars` characters after stripping; not only whitespace |
| `history` | list of `Turn` | optional, default `[]`; ≤ `max_history_turns` items |

Unknown fields → `400`. Body > 64 KiB → `413`. Not JSON / not an object → `400`.

### Turn

| Field | Type | Rules |
|---|---|---|
| `role` | `"user"` \| `"assistant"` | any other value (`system`, `tool`, …) → `400` |
| `text` | string | 1…`max_message_chars` characters |

### CallerIdentity (derived from the verified token; never serialized)

| Field | Source | Notes |
|---|---|---|
| `subject` | `sub` | string ≤ 64 chars |
| `access_token` | the raw Bearer token | `SecretStr`; only the MCP call layer reads it, to put it in `_meta` |
| `pseudonym` | HMAC-SHA256(process key, `sub`)[:16] | the only form that reaches logs |
| `expires_at` | `exp` | informational |

## 3. HTTP response side

### ChatReply (`200`)

| Field | Type | Notes |
|---|---|---|
| `reply.role` | `"assistant"` | constant |
| `reply.text` | string | Patu's answer (non-empty) |
| `finish` | `"complete"` \| `"limit"` | `limit` = tool-call budget exhausted, best-effort or apology text |
| `correlation_id` | 32 hex chars | same as the `X-Correlation-Id` response header |

### ErrorBody (every non-200)

| Field | Type | Notes |
|---|---|---|
| `error.code` | enum, see [contracts/chat-api.md](contracts/chat-api.md) | stable, machine-readable |
| `error.message` | string | short, human-readable, no internals |
| `correlation_id` | 32 hex chars | |

## 4. Provider port types (`llm/port.py`)

| Type | Fields |
|---|---|
| `Turn` | `role: user \| assistant`, `text: str` *(also used for model-side history)* |
| `ToolSpec` | `name`, `description`, `input_schema: dict` (JSON Schema) |
| `ToolCall` | `id`, `name`, `arguments: dict \| None` (`None` = provider sent invalid JSON) |
| `ToolResult` | `call_id`, `name`, `content: str` (already wrapped and capped), `is_error: bool` |
| `ModelTurn` | `text: str \| None`, `tool_calls: list[ToolCall]`, `stop: end \| tool_use \| max_tokens \| other`, `usage: Usage` |
| `Usage` | `input_tokens: int`, `output_tokens: int` |
| `Exchange` | ordered list of `Turn` \| (`ModelTurn` with tool calls, its `ToolResult`s) — the conversation sent on each model call |

Errors: existing `ProviderAuthError`, `ProviderUnavailableError`; new `ProviderRequestError` (4xx other than auth/429:
e.g. context too long) → `503 unavailable` to the client, logged with outcome `request_error`.

## 5. Tools side (`tools/`)

### McpServerConfig (version-controlled, `tools/registry.py`)

| Field | Value |
|---|---|
| `name` | `entrepataseturnos-mcp` |
| `trust` | `first-party` |
| `transport` | Streamable HTTP |
| `endpoint` | `Settings.mcp_url` |
| `auth` | Bearer from `Settings.mcp_token_file`, read per request |
| `credential_meta_key` | `br.com.entrepataseturnos/api-token` |
| `allowed_tools` | the 23 read-only names in contracts/mcp-client.md |

### ToolCatalog (cache, process-wide)

| Field | Notes |
|---|---|
| `instructions` | from `initialize` (fallback: built-in copy) |
| `tools` | effective `ToolSpec`s = allowlist ∩ server tools ∩ read-only markers |
| `fetched_at` | refreshed when older than 5 min; stale entry kept if refresh fails |

### Effective tool rules

1. Name ∈ allowlist **and** present in the server's `tools/list`.
2. Server annotations: `readOnlyHint == true` and `destructiveHint != true`.
3. `inputSchema` is a JSON object schema; otherwise the tool is dropped (logged as drift).

## 6. RequestBudget (per request)

| Field | Initial value |
|---|---|
| `deadline` | now + `request_deadline_seconds` |
| `tool_calls_left` | `max_tool_calls` |
| `model_calls_left` | `max_tool_calls + 1` |

Each model call uses `min(model_timeout_seconds, deadline − now)`; each tool call uses
`min(tool_timeout_seconds, deadline − now)`.

## 7. AuditRecord (log events, see research R11)

| Event | Fields |
|---|---|
| `audit.model_call` | `provider`, `model`, `outcome` (ok, auth_error, unavailable, request_error, timeout), `latency_ms`, `input_tokens`, `output_tokens` |
| `audit.tool_call` | `server`, `tool`, `outcome` (ok, tool_error, refused, invalid_arguments, timeout, unavailable, unauthorized), `latency_ms`, `result_bytes`, `truncated` |
| `chat.completed` / `chat.failed` | `status`, `finish` or `error_code`, `latency_ms`, `model_calls`, `tool_calls`, `user` (pseudonym) |
| `auth.rejected` | `reason` |

All carry the request's `correlation_id`.

## 8. State transitions

### Process

`STARTING → VERIFYING → SERVING → DRAINING → STOPPED` (0.2.0's `READY` becomes `SERVING`; events unchanged:
`agent.ready` when the listener is up, `agent.stopping` on the signal, `agent.stopped` after draining).

| State | `/healthz` | New chats |
|---|---|---|
| VERIFYING | connection refused | connection refused |
| SERVING | `200` | accepted |
| DRAINING | `503` | refused (listener closed); in-flight ones finish ≤ 125 s |

### Chat request

```text
RECEIVED ─auth fails──────────────────────────────► REJECTED (401)
   │ auth ok
   ▼
AUTHENTICATED ─Accept only event-stream─────────► REJECTED (406)
   │            ─body invalid / too large ───────► REJECTED (400 / 413)
   │            ─no capacity ────────────────────► REJECTED (503 busy)
   ▼ valid
RUNNING ──model → (tool calls → results)* → text ─► REPLIED (200, finish=complete)
   │  ─tool budget exhausted → final answer ──────► REPLIED (200, finish=limit)
   │  ─provider/MCP unavailable ─────────────────► FAILED (503 unavailable)
   │  ─deadline reached ─────────────────────────► FAILED (503 timeout)
   │  ─client disconnected ──────────────────────► ABANDONED (no response, work cancelled)
   └─ unexpected error ─────────────────────────► FAILED (500 internal)
```
