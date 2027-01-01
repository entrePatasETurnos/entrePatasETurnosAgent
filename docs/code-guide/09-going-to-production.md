# Going to production: why a push was not enough

*Added 1 January 2027. This chapter explains the deployment, not the agent's code.*

## Two different things: the file and the cluster

You changed `LLM_MODEL` in `deployment.yaml` and pushed it. But Nerinho still used the old model.

- The **repository** says what you **want**.
- The **cluster** runs what was last **applied**.

`git push` changes only the first one. Something must run `kubectl apply` to change the second.

| Part | Who applies it |
|---|---|
| New agent image | The `cd` workflow, when you merge the agent to `main` |
| New agent setting, such as the model | You start it: `gh workflow run cd.yaml -f component=agent` |
| MCP server | You, by hand. The `cd` workflow does not support it |

## The order matters

The agent uses the tool `services_list`, which is on the new MCP server. So the MCP server went first. **Deploy the part that gives something before the part that needs it.**

The image is fixed by a tag and a digest:

```yaml
newTag: "sha-95b154d5ef6c461e1001b164129a48b33b2f75d0"
digest: "sha256:b0b8e38b..."
```

The tag is a name, and a name can move. The **digest** is calculated from the content, so it always means the same image.

## The check that failed

After it applies a change, the `cd` workflow tests the real address. This is called a **gate**. If the gate fails, the workflow puts the old version back. This is a **rollback**.

The first try was rolled back:

```text
FAIL agent-chat-auth   no token -> 404; expected 401
```

| Number | Meaning |
|---|---|
| 401 | "I know this address, but you must sign in" |
| 404 | "This address does not exist" |

The old agent accepted `POST` and WebSocket. The new one accepts only WebSocket, so a `POST` gets 404. The agent was right, and the **check was old**.

## The new check

The file `scripts/lib/ws_probe.py` opens a WebSocket, as your site does, and sends one message. The gate uses it twice:

| Message | Expected |
|---|---|
| A chat, without signing in | Closed with code `4401` |
| A sign-in with a false token | Closed with code `4401` |

The false token is well written, but signed with the wrong key. So the check proves that the agent really verifies the **signature**.

I also tested the check with a **valid** token, on a local agent. The probe printed `event=ready`, which the gate does not accept. This is important: a check that can never fail is useless.

## What the gate does not prove

The gate never asks the LLM a question, because that needs a real user and costs money. So it does not prove that:

- the OpenAI key can use the model `gpt-6-luna`;
- the answers are good.

Only a real question on the site proves this. "The pod is running" and "the product works" are two different things.

## What to remember

- A push saves what you want. An apply makes it real.
- Deploy the MCP server before an agent that needs its new tools.
- When you remove a feature, look for the checks that use it.
- When a check fails, first find out who is wrong: the code or the check.
