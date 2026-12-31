# Why the agent cannot answer "Tem vaga sábado?"

*Added 31 December 2026. This chapter explains a real reply from the lab. No code was changed.*

> **Update:** the agent loop was built later the same day. See chapter 7. This chapter describes the graph **before** it.

## What happened

The user asked "Tem vaga sábado?", and the agent replied:

> "Não consigo consultar a disponibilidade por aqui. Para verificar vagas para sábado, acesse o site da Entre Patas e Turnos."

**This is the correct reply for the agent you have today.** It is not useful, but it is honest.

## Why it said that

Your graph loaded the profile, the dogs and the prices. None of these contains free times. The LLM also has no tools, because `tools=()`. So the answer was not in its context, and it had no way to look for it.

This rule in `SYSTEM_PROMPT` told it what to do:

```text
You cannot look anything else up or make changes yet. Never invent prices, dates,
free times or bookings [...] For those, point the person to the Entre Patas e Turnos site.
```

Without this rule, an LLM may invent: "Sim, temos vaga às 10h!" This is called a **hallucination**. The user would arrive on Saturday without a booking. An honest "I cannot check" is much better.

## What is missing

The tools already exist in your MCP server, and your agent is allowed to use them:

| The user wants | Tool | Main input |
|---|---|---|
| A bath | `baths_availability` | `date` |
| A hotel stay | `stays_free_dates` | `start`, `end`, `pets`, `nights` |

Three things are missing:

1. **The LLM must receive these tools.** This is the agent loop from chapter 4.
2. **The LLM must know today's date.** The tool needs `2027-01-02`, but the user says "sábado". The LLM has no calendar, so your code must put today's date in the data. Put it at the **end** of the prompt, not in the first line, because of prompt caching (chapter 5).
3. **The prompt must change.** Today it says "you cannot look anything else up". With tools, that would be false, and the LLM could refuse to use them.

## How it would work

Today is Thursday, 31 December 2026:

| Step | Who | What happens |
|---|---|---|
| 1 | User | "Tem vaga sábado?" |
| 2 | LLM | "Vaga" can be a bath or a stay, so it asks: "Para banho ou hospedagem?" |
| 3 | User | "Banho" |
| 4 | LLM | Requests `baths_availability` with `{"date": "2027-01-02"}` |
| 5 | Your code | Checks the request, and calls the MCP server |
| 6 | LLM | Reads the result and writes the free times |

Look at step 2. A graph with fixed rules needs code for every way of asking. The LLM understands the sentence, and this is where its freedom is useful.

## The question from chapter 5

> The user asks "Tem vaga sábado?", and 2 minutes later says "Então pode marcar". Can the agent use the free times it read 2 minutes ago?

**No.** In those 2 minutes, another person can take the last place. The correct order is:

1. Read the free times again.
2. Show the details, and ask the user to confirm.
3. Create the booking. The API makes the last check.

Step 3 is the most important. Even one second can pass between steps 1 and 3, so only the API can give the final answer.

In your API, the two services make this check at different moments:

| Service | When the API checks for space |
|---|---|
| Hotel stay | When the booking is created. If it is full, it is refused. |
| Bath | When an administrator **approves** it. The request is accepted even if the time is full. |

So for a bath, the agent should say "your request was sent", not "your bath is booked".

## What to remember

- An LLM can only use what is in its context or what its tools can bring.
- "I don't know" is a good reply. An invented reply is a serious bug.
- If a reply is not useful, ask: which **data**, which **tool** or which **rule** is missing?
