# What to load for each message, and when

*Added 31 December 2026. This chapter explains an idea. No code was changed.*

> **Update:** the agent loop was built later the same day. See chapter 7. This chapter describes the graph **before** it.

## The question

> "For every message, I always make the same selects, and always show the tools. This sounds so wrong. What is the correct way?"

There are two different repetitions here, with two different answers:

| Repetition | Is it wrong? |
|---|---|
| The same **selects** for every message | Partly. Some are useful, and some are waste. |
| The same **tools and history** sent to the LLM in every call | No. This is how LLMs work. |

## Repetition 1: the selects

### What your graph does today

These times come from your lab, from two real messages:

| Step | Message 1 | Message 2 | Needed for every message? |
|---|---|---|---|
| `profile_me` | 238 ms | 128 ms | **No.** No node uses the result. |
| `pets_list_all` | 51 ms | 61 ms | Yes, to know which dog |
| `services_list` | 44 ms | 48 ms | **No.** Only for questions about prices. |
| OpenAI | 2182 ms | 999 ms | Yes |

Each time includes the network, the MCP server, the API and the database.

In these two messages, OpenAI took 81% to 87% of the time. So the selects are not a big problem of **speed** today. The problem is **design**: you do work that nobody uses.

Repeating a select is not wrong by itself. A normal website reads the database again each time you open a page, because the data may have changed. The mistake is to load data **without a reason**.

### The correct question: how long is this data valid?

Do not use one rule for everything. Ask three questions about each piece of data:

1. **Does this message need it?** If not, do not load it.
2. **How often does it change?** If rarely, keep a copy.
3. **What happens if my copy is old?** If it is serious, always read it again.

### Three places to keep a copy

| Place | Who sees it | Good for |
|---|---|---|
| **State**, during one message | One message | Data that several nodes use |
| **Session memory** (checkpointer) | One conversation | The chosen dog |
| **Shared cache** in the program | All users | Public data, such as prices |

A **cache** is a copy with an expiry time. For example: "keep the price list for 5 minutes, then read it again".

**Danger:** never put personal data in a shared cache without the user's ID in the key. One user could see another user's dogs.

### The answer for your project

| Data | Correct way | Why |
|---|---|---|
| Profile | Remove the node. Load it when something needs it. | Nobody uses it today |
| Dogs | Keep reading them. Later, save them in the session for some minutes. | Personal, small and fast to read |
| Chosen dog | Session memory | You already do this |
| Prices | Shared cache for 5 minutes. Later, load only when the LLM asks. | Public, and the same for all users |
| Free dates and times | **Never use a cache** | Another person can take the place at any second |

With the price cache, 100 messages in 5 minutes make about 1 select, not 100. The cost is small: if an administrator changes a price, the chat can show the old one for up to 5 minutes. You decide if that is acceptable.

And one rule for bookings: the API must make the final check, not the agent. A copy can help the conversation, but it must never decide a booking.

### How a cache looks

**This code is not in your project.** It is a simplified example:

```python
class PriceCache:
    def __init__(self):
        self.text = None
        self.valid_until = 0.0

    async def get(self, tools, me):
        if self.text is not None and time.monotonic() < self.valid_until:
            return self.text  # the copy is still good: no select
        result = await tools.call("services_list", {}, me)
        if result.is_error:
            return None  # never keep an error
        self.text = result.text
        self.valid_until = time.monotonic() + 300  # 5 minutes
        return self.text
```

It keeps the **complete** list, which is the same for everybody. `prices_for` then filters it for each dog, in Python, without a select.

## Repetition 2: sending the tools and the history

### Why it is necessary

**The LLM has no memory.** Each call starts from zero. If you do not send the history, it does not know what was said. If you do not send a tool, it does not know that the tool exists.

<div class="flow"><b>Call 1</b><i></i><span>rules + tools + message 1</span></div>
<div class="flow"><b>Call 2</b><i></i><span>rules + tools + message 1 + reply 1 + message 2</span></div>

When a chat seems to remember, a program is sending the old messages again. Some services keep the history for you, but the model still reads it in every call.

Your agent does not send tools today, because `tools=()`. If you build the agent loop, you will send them in every call, and that will be correct.

Do not confuse these two things:

- **Asking the MCP server for its list of tools.** Your project already keeps this list for 5 minutes, in `tools/catalog.py`. It does not ask for every message.
- **Sending the tool descriptions to the LLM.** This happens in every call.

### How to make it cheap

**1. Send fewer tools.** Offer 4 useful tools, not 23.

**2. Use prompt caching.** OpenAI keeps the beginning of a prompt that it has already read, and reading it again costs less. By OpenAI's documentation:

- it is on by default for supported models;
- the prompt needs at least 1,024 tokens;
- the **beginning must be exactly the same**, and it includes the tools.

So the order is important. Put what never changes first:

<div class="flow"><b>Rules</b><i></i><b>Tools</b><i></i><b>History</b><i></i><b>Data and new message</b></div>

If you put the current time in the first line of the rules, the beginning changes in every call, and nothing is reused. This is a common mistake.

Your prompt already has a good order: the rules first, and the dog and prices at the end. But it is still small. Your two messages used 1,089 and 1,124 tokens in total, and the repeated part is only a piece of that. So you probably get no discount yet.

**3. Do not let the history grow forever.** In long conversations, send only the last messages, or a summary of the old ones.

## The new design

<div class="flow"><b>list_dogs</b><i></i><b>choose_dog</b><i></i><b>ask_model</b><i>only if needed</i><b>run_tools</b></div>

| The user writes | Today | New design |
|---|---|---|
| "oi" | profile + dogs + prices | dogs |
| "Quanto custa o banho?" | profile + dogs + prices | dogs + prices (from the cache) |
| "Tem vaga sábado?" | profile + dogs + prices, and it cannot answer | dogs + free times |

This is why the agent loop is useful: the LLM reads the message and asks **only** for the data it needs. The loop has a cost too: a message that needs a tool uses two LLM calls, not one.

## What to remember

- Repeating a select is not wrong. Loading data **without a reason** is wrong.
- For each piece of data, ask: is it needed, how often does it change, and what if it is old?
- The LLM forgets everything after each call, so you must send the context again.
- Measure first. In your agent, the slow part is the LLM, not the database.

*Source for prompt caching: developers.openai.com/api/docs/guides/prompt-caching*
