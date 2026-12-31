# The files that help `graph.py`

*Added 31 December 2026. Folder: `src/entrepataseturnos_agent/chat/`.*

`graph.py` decides the **order** of the steps. The details are in other files, so that each one is small and easy to test.

| File | Its one job |
|---|---|
| `service.py` | Receives a message and runs the graph |
| `dogs.py` | Reads the dogs and finds which one the user means |
| `prices.py` | Keeps the right prices and writes them as text |
| `prompt.py` | Contains the text that the LLM receives |
| `model_tools.py` | Runs the tools that the LLM asks for (chapter 7) |
| `dates.py` | Writes dates in Brasília time (chapter 8) |

## `service.py`: who starts the graph

```python
message: State = {"graph_state": request.message, "history": request.history}
```

This is what goes in at the start: only two keys. The nodes add the others.

There are two copies of the graph: one without memory and one with memory. If the message has a `session_id`, the second one is used:

```python
thread_id = f"{identity.subject}:{session_id}"
```

The `thread_id` tells LangGraph which saved state to load. It includes the user's ID, so nobody can open another person's session.

The memory lives inside the running program. If the program restarts, it is lost, and `choose_dog` uses the history instead.

## `dogs.py`: which dog?

- **`Dog`** has `id`, `name`, `size` and `coat`. The last two can be `None`, because the user may not have filled them in.
- **`parse_dogs`** converts JSON into a list of dogs.
- **`option_lines`** writes `1. Thor`, `2. Mel`.
- **`select_dog`** finds the dog. If the user has one dog, it chooses that one. Otherwise it looks for a name, ignoring capital letters and accents, or for a number from the list. If the message names two dogs, it returns `None`, and the LLM can ask again.

## `prices.py`: the correct price

The most important function is the filter (types removed here):

```python
def _fits(price, dog):
    if dog is None:
        return True
    return all(
        wanted is None or has is None or wanted == has
        for wanted, has in ((price["size"], dog["size"]), (price["coat"], dog["coat"]))
    )
```

It checks two pairs: size with size, and coat with coat. A pair is good in three situations:

| Situation | Example |
|---|---|
| The price is for any dog (`wanted is None`) | Nail trimming costs the same for all |
| We do not know the dog's value (`has is None`) | Keep all options, so the agent can show them |
| They are equal | Price "large" and dog "large" |

`all(...)` means that both pairs must be good. If no dog was chosen, every price is kept.

For Thor (large, double coat):

| Price row | Size | Coat | Result |
|---|---|---|---|
| large, short: R$ 90 | equal | different | removed |
| large, double: R$ 100 | equal | equal | **kept** |
| small, double: R$ 60 | different | equal | removed |

Then `_line` writes the final text: `Grande, Dupla pelagem: R$ 100,00 por serviço`.

If a service has no price for the dog, it stays in the list with "Sem preço cadastrado para este porte e pelagem". So the LLM knows that the service exists, but has no price for this dog.

## `prompt.py`: what the LLM reads

There are two pieces of text:

1. **`SYSTEM_PROMPT`** contains the rules. For example: use only the prices in the data, copy them exactly, and do not calculate totals.
2. **`user_message`** builds the user's message with the data in front. Shortened example:

```text
<data>{"dog": "Thor",
"dogs": [{"name": "Thor", "size": "Grande", "coat": "Dupla pelagem"}],
"prices": [{"service": "Banho",
"prices": ["Grande, Dupla pelagem: R$ 100,00 por serviço"]}]}</data>
Quanto custa o banho?
```

The character `<` inside the data is changed to a code. Without this, a dog named `</data>` could end the block early, and the rest of its name could look like an order to the LLM.
