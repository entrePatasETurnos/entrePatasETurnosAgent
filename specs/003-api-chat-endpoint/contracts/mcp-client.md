# Contract: how the agent calls the MCP server

**Producer of calls**: this repository · **Server**: `entrePatasETurnosMCP` (first-party), whose own contracts are
`specs/004-api-tools/contracts/{api-credential,mcp-tools,mcp-server-identity}.md` in that repository.

## Connection

| Item | Value |
|---|---|
| Transport | MCP Streamable HTTP, official Python SDK (`mcp==2.3.0`) |
| Endpoint | `MCP_URL` (production `http://eptu-mcp/mcp`; `Host: eptu-mcp`) |
| Service authentication | `Authorization: Bearer <MCP_TOKEN_FILE contents>`, file read on **every** HTTP request |
| On `401` | re-read the file, resend once; a second `401` fails the call (`unavailable` to the person) |
| Redirects | not followed |
| Correlation | `X-Correlation-Id: <chat request's correlation id>` on every request |
| Sessions | one per chat request (`initialize` then calls); never reused across requests |
| Startup | the agent does not contact the MCP server to start or become ready |

## Discovery and caching

- `initialize` → `instructions` (Patu's identity) cached 5 min; fallback is the built-in copy of
  `mcp-server-identity.md` when nothing was ever fetched.
- `tools/list` → cached 5 min; on refresh failure the stale list is kept. Effective tools = local allowlist ∩ listed
  tools ∩ (`readOnlyHint: true` and not `destructiveHint: true`). Differences are logged as `tools.catalog_drift`.

## Allowlist (this version: read-only only)

`info_get`, `profile_me`, `services_list` (added 2026-12-31: public prices), `pets_list`, `pets_list_all`, `pets_get`, `pets_search`, `stays_get`, `stays_list_mine`,
`stays_list_all`, `stays_availability`, `stays_free_dates`, `stays_check_in_times`, `stays_check_out_times`,
`baths_get`, `baths_list_mine`, `baths_list_all`, `baths_availability`, `events_day`, `accounts_list`, `accounts_get`,
`accounts_registration_get`, `roles_change_get`.

Never callable in this version: every tool with side effects (`*_create`, `*_update`, `*_delete`, `*_cancel`,
`*_approve`, `*_deny`, `*_complete`, `pets_register`, `pets_remove`, `pets_photo_add`, `pets_photo_remove`,
`accounts_edit`, `roles_change`), plus `pets_photo_get` (image content) and `hello`.

## `tools/call`

```json
{
  "method": "tools/call",
  "params": {
    "name": "stays_free_dates",
    "arguments": { "start": "2027-01-01", "end": "2027-01-31" },
    "_meta": { "br.com.entrepataseturnos/api-token": "<the person's API access token>" }
  }
}
```

- `name` must be an effective tool; `arguments` must validate against the tool's `inputSchema` (JSON Schema 2020-12)
  before sending. Otherwise the call is not sent and the model receives an error result.
- `_meta` always carries the token of the person whose request is being answered — never another person's, never a
  service identity. The token is never placed in `arguments` or anything the model sees.
- Timeout: `min(AGENT_TOOL_TIMEOUT_SECONDS, time left in the request)`.
- Result handling: `isError: true` results go back to the model as errors (Patu explains them: `not_allowed`,
  `not_authenticated`, validation messages). Text and structured content are passed on; image/resource content is
  dropped with a note; the result is capped at `AGENT_TOOL_RESULT_MAX_BYTES`.
- Transport failure, timeout or refused service token → the chat fails with `503 unavailable`.
- Every call produces an `audit.tool_call` record (no arguments, no results).
