# `graph.py` in detail

*Added 31 December 2026. File: `src/entrepataseturnos_agent/chat/graph.py`. Updated the same day, after the changes of chapters 7 and 8.*

## The main idea

A graph is a set of steps. Each step is a Python function called a **node**. An **edge** says which node runs next. All nodes share one dictionary called the **state**.

The graph runs **once for each message** the user sends:

<div class="flow"><b>find_my_user</b><i></i><b>list_dogs</b><i></i><b>choose_dog</b><i></i><b>list_prices</b><i></i><b>answer</b></div>
<div class="flow"><span>If the LLM needs a tool:</span><b>answer</b><i></i><b>run_tools</b><i>goes back</i><b>answer</b></div>

Read the file in four parts: `Context`, `State`, the nodes, and `build_graph`. If you feel lost, start with `build_graph` at the end, because it shows the order of everything.

## Part 1: `Context`, the toolbox

```python
@dataclass
class Context:
    tools: Toolbox
    identity: CallerIdentity
    llm: llm_port.LLMProvider
    stats: ChatStats
    sink: ReplySink
```

These are the things a node **uses**, not the data of the conversation:

- `tools` calls the MCP server.
- `identity` says who the logged user is, and holds their token.
- `llm` calls OpenAI.
- `stats` counts how many times the model and its tools were called.
- `sink` sends text to the screen, such as "Consultando disponibilidade…".

They are not in the state because the state can be saved. A token must never be saved.

## Part 2: `State`, the shared notebook

```python
class State(TypedDict):
    graph_state: str
    history: Annotated[tuple[Turn, ...], UntrackedValue]
    profile: NotRequired[Annotated[str, UntrackedValue]]
    dogs: NotRequired[Annotated[list[Dog], UntrackedValue]]
    dog: NotRequired[Dog | None]
    prices: NotRequired[Annotated[list[ServicePrices] | None, UntrackedValue]]
    turn: NotRequired[Annotated[llm_port.ModelTurn, UntrackedValue]]
    rounds: NotRequired[Annotated[list[llm_port.ToolRound], UntrackedValue]]
    finish: NotRequired[Annotated[Finish, UntrackedValue]]
```

The types look difficult, but there are only three pieces:

| Piece | Meaning |
|---|---|
| `NotRequired[...]` | The key may not exist when the graph starts. A node adds it later. |
| `Annotated[X, UntrackedValue]` | The value has type `X`, and LangGraph must **not save** it. |
| `X | None` | The value is an `X`, or `None` (nothing). |

| Key | Who writes it | Saved? |
|---|---|---|
| `graph_state` | The user's message comes in. `answer` or `give_up` replaces it with the reply. | Yes |
| `history` | The site sends it with each message. | No |
| `profile` | `find_my_user` | No |
| `dogs` | `list_dogs` | No |
| `dog` | `choose_dog` | Yes |
| `prices` | `list_prices` | No |
| `turn` | `answer` | No |
| `rounds` | `run_tools` | No |
| `finish` | `give_up` | No |

"Saved" only happens when the message has a `session_id`. The dogs and prices are not saved because they can change. They are loaded again when they are needed.

## Part 3: the nodes

Every node follows the same pattern:

```python
async def my_node(state: State, runtime: Runtime[Context]) -> dict[str, ...]:
    # 1. read what you need from state and runtime.context
    # 2. do one job
    return {"one_key": new_value}  # 3. return only what changed
```

LangGraph puts the returned key into the state. The other keys stay the same.

`async` and `await` are for slow work, such as a network call. While one user waits for OpenAI, the server can serve other users.

### Node 1: `find_my_user` (lines 61 to 64)

```python
tools, me = runtime.context.tools, runtime.context.identity
profile = await tools.call("profile_me", {}, me)
return {"profile": profile.text}
```

The first line takes two things from the context and gives them short names. Then it calls the MCP tool `profile_me`. The `{}` means "no arguments", and `me` says for which user.

No other node uses `profile` yet, so this call does work that nobody needs (chapter 5).

### Node 2: `list_dogs` (lines 67 to 76)

```python
answer = await tools.call("pets_list_all", {}, me)
if answer.is_error:
    raise McpUnavailable("pets_list_all failed")
try:
    return {"dogs": parse_dogs(answer.text)}
except (ValueError, KeyError, TypeError):
    raise McpUnavailable("pets_list_all returned an unexpected result") from None
```

`parse_dogs` converts the JSON text into a list of dogs, and leaves out the cats.

Why `raise` an error? If the call failed and we returned an empty list, the user would read "you have no dogs". That could be false. With the error, the chat says the service is unavailable.

### Node 3: `choose_dog` (lines 79 to 86)

This is the most difficult node. It answers one question: **which dog is this message about?**

```python
dogs, history, message = state["dogs"], state["history"], state["graph_state"]
if "dog" not in state:
    return {"dog": select_dog(dogs, history, message)}
```

**Case A: nothing was saved.** This happens with the first message of a session, or without a session. It looks for the dog in the whole history and in the new message.

```python
saved = state["dog"]
current = next((dog for dog in dogs if saved and dog["id"] == saved["id"]), None)
return {"dog": select_dog(dogs, history[-1:], message, current)}
```

**Case B: there is a saved value.**

- The `next(...)` line means: "find the saved dog in today's list of dogs, or give me `None`". If the user removed the dog, it is not in the list any more, so we forget it.
- `history[-1:]` is only the last message. We need it when the user answers "2", to check that the last message really offered an option 2.
- `select_dog` keeps `current`, unless the new message changes the choice.

This node has no `await` and no `runtime`, because it makes no calls. It only works with data already in the state.

If it finds no dog, `dog` is `None`. This is not an error: many questions do not need a dog.

### Node 4: `list_prices` (lines 89 to 103)

```python
result = await tools.call("services_list", {}, me)
if result.is_error:
    return {"prices": None}
try:
    return {"prices": prices_for(result.text, state["dog"])}
except (ValueError, KeyError, TypeError):
    get_logger().warning("chat.price_list_unexpected")
    return {"prices": None}
```

This is the "R" in RAG: **retrieval**. It gets the price list and keeps only the prices for the chosen dog.

Compare it with `list_dogs`. There, a failure stops the message with an error. Here, a failed or unreadable price list becomes `None` and the chat continues, because many messages are not about prices. The prompt tells the LLM what `None` means.

If no dog was chosen, `state["dog"]` is `None` and all the prices are kept.

### Node 5: `answer` (lines 106 to 147)

It is long, but it does four things.

**1. Build the conversation**

```python
conversation = [llm_port.Turn(turn.role, turn.text) for turn in state["history"]]
question = user_message(
    state["dog"], state["dogs"], state["prices"], state["graph_state"], brazil_today()
)
conversation.append(llm_port.Turn("user", question))
conversation += state.get("rounds", [])
```

It copies the old messages and adds the new one at the end. `user_message` puts the dogs, the prices and the date before the user's text. The last line adds the results of the tools that already ran. This is the "A" in RAG: **augmented**.

**2. Call OpenAI**

```python
turn = await llm.complete(
    SYSTEM_PROMPT,
    conversation,
    tools=offered,
    max_output_tokens=MAX_OUTPUT_TOKENS,
    timeout=MODEL_TIMEOUT_SECONDS,
)
```

`offered` contains the seven tools that the LLM may ask for. It can write text, or ask for a tool. Writing the text is the "G" in RAG: **generation**.

**3. Write a log line**

The `try` and `finally` blocks are only for the log. `finally` runs even if OpenAI fails, so every call is recorded with its time and number of tokens. This log line never contains the messages.

Before the call, `outcome` is `"error"`. It changes only if the call works. If the call fails, the log correctly says `"error"`.

**4. Return the result**

```python
if turn.tool_calls:
    return {"turn": turn}
if not turn.text:
    raise llm_port.ProviderRequestError(llm.name)
return {"turn": turn, "graph_state": turn.text}
```

If the LLM asked for a tool, the reply is not ready yet. An empty reply is an error. A good reply replaces the user's message in `graph_state`.

### The loop: `next_step`, `run_tools` and `give_up` (lines 150 to 170)

- **`next_step`** is a **router**. It is not a node: it changes nothing, and returns only the name of the next node. It ends the graph, or chooses one of the two nodes below.
- **`run_tools`** runs what the LLM asked for. Then the graph goes back to `answer`.
- **`give_up`** writes a fixed text if the LLM asks for tools again after 5 rounds.

Chapter 7 explains them in detail.

## Part 4: `build_graph`, connecting everything

A shortened version, with one example of each kind of line:

```python
builder = StateGraph(State, context_schema=Context)  # 1. create an empty graph
builder.add_node("find_my_user", find_my_user)  # 2. add each node: name, function
builder.add_edge(START, "find_my_user")  # 3. connect them
builder.add_conditional_edges("answer", next_step)
return builder.compile(checkpointer=checkpointer)  # 4. make it ready to run
```

- `add_edge(A, B)`: after A, always run B.
- `add_conditional_edges(A, function)`: after A, call the function to choose the next node.
- `START` and `END` are the entrance and the exit.
- `checkpointer` is the memory. With `None`, nothing is saved.

## One message, step by step

The user has two dogs, Thor and Mel. They already chose Thor in this session, and now ask **"Quanto custa o banho?"** At the end, `graph_state` is sent to them.

| After this step | What changed in the state |
|---|---|
| Start | `graph_state` = "Quanto custa o banho?", `dog` = Thor (from memory) |
| `find_my_user` | `profile` = the user's profile |
| `list_dogs` | `dogs` = Thor and Mel |
| `choose_dog` | `dog` = Thor. The message names no other dog. |
| `list_prices` | `prices` = only the prices for Thor's size and coat |
| `answer` | `graph_state` = for example "O banho do Thor custa R$ 100,00." |
| `next_step` | Nothing. There is no request for a tool, so the graph ends. |
