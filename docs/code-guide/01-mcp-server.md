# The MCP server: the new price tool

*Added 31 December 2026. Project: `entrePatasETurnosMCP`.*

## What the MCP server is for

Your agent never opens your database. It asks the MCP server, and the MCP server asks your API.

<div class="flow"><b>Agent</b><i>calls a tool</i><b>MCP server</b><i>HTTP request</i><b>API</b><i>SQL</i><b>PostgreSQL</b></div>

A **tool** is a function with a name, such as `pets_list_all`. Each of these tools calls one address of your API. There were 43 of them, but none returned prices, so the agent could not know them. I added one: `services_list`.

I did not change how the server starts, how it checks who is calling, or any existing tool.

## File 1: `tools/services.py` (new)

This is the whole tool, with the description shortened:

```python
def register(mcp: MCPServer, api: ApiClient) -> None:
    @api_tool(
        mcp,
        "services_list",
        "List the services on offer (daycare, grooming, hotel) with their prices, ...",
        title="Services and prices",
    )
    async def services_list(ctx: Context[Any, Any]) -> types.CallToolResult:
        return await api.call(ctx, "GET", BY_NAME["services_list"].path, needs_credential=False)
```

| Part | What it does |
|---|---|
| `register(mcp, api)` | The server calls this when it starts, to add the tool. |
| `@api_tool(...)` | A decorator. It publishes the function below it as a tool, with a name and a description. |
| The description | Text for an LLM. It explains how to read the result: a null size means "any", and 5500 means R$ 55,00. |
| `ctx` | Information about this call. The user's token travels here, hidden from the LLM. |
| `api.call(...)` | Sends `GET /v1/services` to your API and returns the JSON. It also handles errors and removes the `_links` fields. |
| `needs_credential=False` | The price list is public, so the tool works without a user token. |

## File 2: `tools/inventory.py` (changed)

This file is the official list of the API tools. I added one row:

```python
ToolSpec(
    "services_list",
    "GET",
    "/v1/services",
    "services",
    "anyone",
    read_only=True,
    idempotent=True,
    needs_credential=False,
)
```

- `"anyone"` says who may use it.
- `read_only=True` says it never changes data. **This matters:** your agent refuses every tool that is not marked read-only.
- `idempotent=True` says that calling it twice has the same effect as calling it once.

## File 3: `tools/__init__.py` (changed)

I added `services` to `AREA_MODULES`. The server goes through that list and calls `register` on each module. Without this change, the file would exist but the tool would not.

## Tests and documents

Your project has a test that compares the tools with the written documentation. If they differ, the test fails. So I also updated:

- **Tests:** the number of tools (44, or 45 with `hello`), the address the tool calls, and that it works without a token.
- **Documents:** `README.md` and five files in `specs/004-api-tools`.

## What a call returns

A shortened example. The money is in centavos:

```json
{"categories": [{
  "category": "grooming", "name": "Banho & Tosa",
  "services": [{
    "name": "Banho",
    "prices": [{"size": "large", "coat": "double", "unit": "service",
                "value": {"kind": "fixed", "amountCents": 10000}}]
  }]
}]}
```

The MCP server does not choose the right price for a dog. It returns the whole list, and the agent chooses. This keeps the tool simple and useful for other clients.
