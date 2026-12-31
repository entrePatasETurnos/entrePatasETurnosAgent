# Who chooses the tool: your code or the LLM?

*Added 31 December 2026. This chapter explains an idea. No code was changed.*

> **Update:** the agent loop was built later the same day. See chapter 7. This chapter describes the graph **before** it.

## The question

> "I thought I always send all the MCP tools to the LLM, so it can take action. In this graph I call the tools by my own decision. Is this right?"

Yes, that is what this graph does. Both ways are correct, and they have names:

| | Workflow | Agent |
|---|---|---|
| Who chooses the next step? | Your code | The LLM |
| When is it decided? | Before, when you write the graph | During the conversation |
| Your graph today | **Yes** | Not yet |

This line in the `answer` node proves it:

```python
turn = await llm.complete(SYSTEM_PROMPT, conversation, tools=(), ...)
```

`tools=()` is an empty list. The LLM does not know that your MCP tools exist. It receives the results as text, and only writes the reply.

## The most important fact: the LLM never runs a tool

Many people think the LLM connects to MCP and executes the action. In an agent like yours, it does not. **The LLM only writes a request. Your code runs it.**

With tools, one question works like this:

<div class="flow"><b>Your code</b><i>question + tool list</i><b>LLM</b><i>"call services_list"</i><b>Your code</b><i>runs the tool</i><b>MCP server</b></div>
<div class="flow"><b>MCP server</b><i>result</i><b>Your code</b><i>question + result</i><b>LLM</b><i>final text</i><b>User</b></div>

1. Your code sends the question and a **description** of each tool: its name, what it does and its arguments.
2. The LLM answers with a request, not with text: `services_list`, with arguments `{}`.
3. Your code checks the request and calls the MCP server.
4. Your code sends the result to the LLM.
5. The LLM writes the reply, or asks for another tool. This repetition is called the **agent loop**.

This is good for security. Your code is always between the LLM and your data, so it can say no.

MCP does not decide who chooses. MCP is only the standard way to list and call tools. Your code can call them directly, or offer them to the LLM.

## Which one is better?

| | Your code chooses | The LLM chooses |
|---|---|---|
| Predictable | The same steps every time | Can choose a wrong tool, or none |
| Cost for one message | One LLM call | Two or more, and the tool list is sent in each one |
| Easy to test | Yes | Harder: you test many example questions |
| Unnecessary calls | Yes: prices are loaded even for "oi" | Fewer: it asks only for what it needs |
| New kinds of question | You write a new node | Often works with the tools it has |

A simple rule:

- **Is the step always necessary?** Your code should do it.
- **Does the step depend on what the user says?** The LLM can choose it.
- **Does the step change data?** The LLM may propose it, but the user must confirm and your code must check.

## Your project needs both

| Step | Who should choose | Why |
|---|---|---|
| Who is the user? | Code | Always needed, and it is security |
| Which dog? | Code | Needed for almost everything, and it already works |
| Prices | LLM, later | Only some messages ask about prices |
| Free dates and times | LLM | The dates come from what the user writes |
| Create a booking | LLM proposes, user confirms, code runs | It changes real data |

This mix is called a **hybrid**: a fixed path at the beginning, and an agent loop at the end.

<div class="flow"><b>find_my_user</b><i></i><b>list_dogs</b><i></i><b>choose_dog</b><i></i><b>ask_model</b><i>needs a tool</i><b>run_tools</b></div>

After `run_tools`, the graph goes **back** to `ask_model`. When the LLM asks for no more tools, the graph ends.

## How the loop would look

**This code is not in your project.** It is a simplified example, to show the idea:

```python
async def ask_model(state, runtime):
    catalog = await runtime.context.tools.available()
    messages = [*conversation(state), *state["rounds"]]
    turn = await runtime.context.llm.complete(SYSTEM_PROMPT, messages, tools=catalog.tools, ...)
    return {"turn": turn}


def next_step(state):
    return "run_tools" if state["turn"].tool_calls else END


async def run_tools(state, runtime):
    tools, me = runtime.context.tools, runtime.context.identity
    results = []
    for call in state["turn"].tool_calls:
        answer = await tools.call(call.name, call.arguments, me)
        results.append(ToolResult(call.id, call.name, answer.text, answer.is_error))
    return {"rounds": [*state["rounds"], ToolRound(state["turn"], tuple(results))]}
```

The new idea is one edge that goes backwards:

```python
builder.add_conditional_edges("ask_model", next_step)
builder.add_edge("run_tools", "ask_model")  # this edge makes the loop
```

`next_step` is your code. It looks at the LLM's answer and chooses the next node.

## What your project already has

| Part | Where |
|---|---|
| The list of tools that the LLM could receive | `tools.available()` in `tools/toolbox.py` |
| Sending tools to OpenAI and reading its requests | `llm/openai_adapter.py` |
| Types for a request and its result | `ToolCall`, `ToolResult` and `ToolRound` in `llm/port.py` |
| Refusing a forbidden tool or wrong arguments | `Toolbox.call` |

So only the loop in `graph.py` is missing.

## Never send "all the tools"

Even in an agent, you choose which tools the LLM can see. Your MCP server has 44 API tools, but `tools/registry.py` allows only 23, all read-only. There are three reasons:

1. **Security.** A user can write a message that tricks the LLM. This is called **prompt injection**. The LLM cannot use a tool that your code does not allow.
2. **Quality.** With many similar tools, the LLM makes more mistakes.
3. **Cost.** The description of every tool uses tokens in every call.

For a customer, even 23 is too many. Tools such as `accounts_list` are for administrators. The API refuses them for a customer, but it is better not to offer them.

The loop also needs a **limit**, for example 5 rounds. Without one, a confused LLM could repeat calls and spend money. Your project's constitution requires this limit.

## What to remember

- The LLM **asks**. Your code **acts**.
- Start with a workflow. Give the LLM a choice only where the choice is useful.
- The skill is to decide **where** the LLM should have freedom, not to give it freedom everywhere.
