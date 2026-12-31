# The agent loop: now the LLM can check free times

*Added 31 December 2026. This chapter explains new code.*

> **Update:** the LLM now sees seven tools, not two. See chapter 8.

Chapter 6 found three things that were missing. This chapter shows how each one was built.

| Missing | Now | File |
|---|---|---|
| The LLM had no tools | It can ask for two tools | `chat/model_tools.py` (new), `chat/graph.py` |
| It did not know the date | It receives a small calendar | `chat/prompt.py` |
| The rules said "you cannot look anything up" | New rules explain how to use the tools | `chat/prompt.py` |

## The new graph

The first steps are the same. The end is different:

<div class="flow"><b>list_prices</b><i></i><b>answer</b><i>asks for a tool</i><b>run_tools</b><i>goes back</i><b>answer</b><i>text</i><b>END</b></div>

Your graph is now a **hybrid**. Your code chooses the first steps, and the LLM chooses the tools at the end.

## Change 1: the tools

### Which tools can the LLM see?

```python
OFFERED = frozenset({"baths_availability", "stays_free_dates"})
MAX_ROUNDS = 5
MAX_CALLS_PER_ROUND = 5
```

The project allows 23 tools, but the LLM sees only these two. Neither one can change data.

`offered_tools` takes the tool list from the MCP server and keeps only the names in `OFFERED`. The names, descriptions and arguments come from your MCP server, so you do not write them again.

### The node `answer`: two possible results

Before, `answer` always returned text. Now the LLM can return text **or** a request:

```python
turn = await llm.complete(SYSTEM_PROMPT, conversation, tools=offered, ...)

if turn.tool_calls:
    return {"turn": turn}  # it wants a tool
if not turn.text:
    raise llm_port.ProviderRequestError(llm.name)
return {"turn": turn, "graph_state": turn.text}  # it wrote the reply
```

While the LLM asks for tools, `graph_state` still contains the user's message. It is replaced only when the reply is ready.

### The router `next_step`: who decides where to go

```python
def next_step(state):
    if not state["turn"].tool_calls:
        return "__end__"
    return "run_tools" if len(state.get("rounds", [])) < MAX_ROUNDS else "give_up"
```

There are three paths:

| Situation | Next |
|---|---|
| The LLM wrote text | End |
| It asked for a tool, and there were fewer than 5 rounds | `run_tools` |
| It asked again after 5 rounds | `give_up` |

`"__end__"` is the text value of `END`.

### The node `run_tools`: your code runs the request

The node calls `run_calls`, in `model_tools.py`. This is the security door. Shortened:

```python
for number, call in enumerate(calls):
    if call.name not in OFFERED:
        answer = ToolAnswer("This tool is not available in this chat.", is_error=True)
    elif number >= MAX_CALLS_PER_ROUND:
        answer = ToolAnswer("Too many calls at once: not run.", is_error=True)
    elif call.arguments is None:
        answer = ToolAnswer("The arguments must be a JSON object.", is_error=True)
    else:
        await sink.activity(*activity_for(call.name))
        answer = await tools.call(call.name, call.arguments, identity)
    results.append(ToolResult(call.id, call.name, _as_data(answer.text), answer.is_error))
```

- **The name is checked again.** The LLM only saw two tools, but it could still write another name. Never trust that it will not.
- **A refused request still gets an answer.** OpenAI needs one result for each request. The LLM reads the error and can continue.
- **`identity` comes from the login, never from the LLM.** So the LLM cannot ask for another user's data.
- **`sink.activity`** shows "Consultando disponibilidade…" to the user during the wait.
- **`_as_data`** puts the result in a `<data>` block, so the LLM treats it as information, not as orders.

### The edge that makes the loop

```python
builder.add_conditional_edges("answer", next_step)
builder.add_edge("run_tools", "answer")  # back to the model: this edge is the loop
```

All the other edges go forward. This one goes back.

### The new keys in `State`

| Key | What it holds |
|---|---|
| `turn` | The last thing the LLM said: text, or requests |
| `rounds` | The requests already run, with their results |
| `finish` | `"limit"`, if the graph gave up |

They all use `UntrackedValue`, so they are never saved. This is important: the free times of one message cannot be used in the next one. The LLM must check again.

`Context` also has a new item, `sink`, which sends the "Consultando…" text to the screen.

## Change 2: the calendar

LLMs are bad at calculating dates. So the code does not only send today's date. It sends a small calendar, and the LLM only **copies** from it:

```python
"today": _day(today),
"next_days": [_day(today + timedelta(days=n)) for n in range(1, DAYS_AHEAD + 1)],
```

The LLM receives:

```json
{"today": "quinta-feira 2026-12-31",
 "next_days": ["sexta-feira 2027-01-01", "sábado 2027-01-02", "domingo 2027-01-03"]}
```

The real list has 14 days. This is the same idea as the prices: **Python calculates, the LLM copies.**

`brazil_today()` uses the São Paulo time zone. A server often uses UTC, which is three hours ahead. At 22:00 in Brazil, that server already thinks it is tomorrow.

The calendar goes in the last message, not in the rules, so the beginning of the prompt stays the same (chapter 5).

## Change 3: the rules

The old rule said "you cannot look anything else up". The main new rules are:

- Use `baths_availability` for a bath and `stays_free_dates` for a stay. If it is not clear, ask first.
- Call the tool again each time, because old free times may be gone.
- Copy dates from the calendar. Never calculate them.
- Offer only times that have space.
- If a tool fails, say so. Do not invent.
- Never say that something was booked. The agent still cannot book.

## One message, step by step

"Tem vaga para banho no sábado?"

| Step | What happens | `rounds` |
|---|---|---|
| `answer` | The LLM asks for `baths_availability` with `{"date": "2027-01-02"}` | empty |
| `next_step` | There is a request, so it chooses `run_tools` | empty |
| `run_tools` | The code checks the request and calls the MCP server | 1 round |
| `answer` | The LLM reads the free times and writes the reply | 1 round |
| `next_step` | There is no request, so the graph ends | 1 round |

This message used **two** LLM calls. A simple "oi" still uses one.

## How it was tested

The tests use a **fake LLM**: a small class that returns the answers we choose. So each test is fast, free and always the same. They check that:

- a request runs, and its result goes back to the LLM;
- only the two tools are offered;
- a request for `accounts_list` or `baths_create` is refused and never runs;
- a loop that never ends stops after 5 rounds;
- results are not saved for the next message;
- text inside a result cannot close the `<data>` block.

A fake LLM **cannot** show whether the real model chooses the right tool, or follows the rules. For that, test with the real model and many example questions. This is called an **evaluation**, or "eval", and it is an important skill in AI engineering.

## What to remember

- An agent loop is small: one router, one node and one edge that goes back.
- The LLM asks, and your code checks **every** request.
- A loop always needs a limit.
- If Python can calculate something, do not ask the LLM to do it.
