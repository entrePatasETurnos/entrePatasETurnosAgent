from langchain_core.messages import AIMessage
from langgraph.graph import END, START, MessagesState, StateGraph

async def model(state: MessagesState):
    last = state["messages"][-1]
    return {"messages":[AIMessage(f"Você disse: {last.text}")]}

def build_graph():
    builder = StateGraph(MessagesState)
    builder.add_node("model", model)
    builder.add_edge(START, "model")
    builder.add_edge("model", END)
    return builder.compile()