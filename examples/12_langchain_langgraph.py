"""
12 · LangChain and LangGraph: chain and graph structure in RunLedger, model calls
through the gateway.

  1. A LangChain prompt | llm | parser chain with rl.callback_handler(): each invoke is
     a run with chain → llm spans linked parent to child.
  2. A two-node LangGraph (classify → answer) with the handler baked into the compiled
     graph's config: every node is a span.
  3. Read one run's span graph back.

ChatOpenAI talks to the gateway (base_url + workspace API key), so the gateway routes,
enforces and prices each model call. The handler uses track_llm_cost=False so the same
model call isn't counted twice; drop that flag when the LLM calls a provider directly.

Docs: docs/instrumentation/python-sdk.mdx · Dashboard: /runs
"""

from __future__ import annotations

from typing import TypedDict

from _common import (
    BASE_URL,
    api_key,
    check,
    dashboard,
    ensure_chat_route,
    management,
    openai_base_url,
    run,
    step,
    suffix,
    wait_for,
)
from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import ChatPromptTemplate
from langchain_openai import ChatOpenAI
from langgraph.graph import END, StateGraph
from runledger_sdk import RunLedger


class TicketState(TypedDict, total=False):
    ticket: str
    category: str
    answer: str


def main() -> None:
    s = management()
    tag = f"langchain-example-{suffix()}"
    route = ensure_chat_route()
    rl = RunLedger(api_key=api_key(), base_url=BASE_URL)
    handler = rl.callback_handler(track_llm_cost=False)
    llm = ChatOpenAI(
        model=route["alias"], base_url=openai_base_url(), api_key=api_key(), temperature=0, max_tokens=40
    )

    step("1. LangChain chain with the RunLedger callback")
    chain = (
        ChatPromptTemplate.from_messages(
            [("system", "Explain things in one sentence."), ("human", "Explain {topic}.")]
        )
        | llm
        | StrOutputParser()
    )
    for topic in ["idempotency", "back-pressure"]:
        with rl.context(end_user_id="user-carol", feature_tag=tag):
            print(f"  {topic}: {chain.invoke({'topic': topic}, config={'callbacks': [handler]})!r}")

    step("2. LangGraph: classify -> answer, every node a span")

    def classify(state: TicketState) -> TicketState:
        reply = llm.invoke(f"One word category for: {state['ticket']}")
        return {"category": str(reply.content).strip()}

    def answer(state: TicketState) -> TicketState:
        reply = llm.invoke(f"Reply to a {state['category']} ticket: {state['ticket']}")
        return {"answer": str(reply.content)}

    builder = StateGraph(TicketState)
    builder.add_node("classify", classify)
    builder.add_node("answer", answer)
    builder.set_entry_point("classify")
    builder.add_edge("classify", "answer")
    builder.add_edge("answer", END)
    graph = builder.compile().with_config({"callbacks": [handler]})
    with rl.context(end_user_id="user-carol", feature_tag=tag):
        result = graph.invoke({"ticket": "My invoice is wrong"})
    print(f"  category={result['category']!r} answer={result['answer']!r}")
    rl.flush()

    step("3. Read a run's span graph")
    runs = wait_for(lambda: s.get("/runs", params={"feature_tag": tag}).json().get("items"), timeout=30)
    check(runs, f"no runs recorded for {tag}")
    graph_data = s.get(f"/runs/{runs[0]['id']}/graph").json()
    nodes = graph_data.get("nodes") or graph_data.get("spans") or []
    print(f"  {len(runs)} runs for {tag}; latest has {len(nodes)} spans")
    print(f"open it: {dashboard('/runs/' + runs[0]['id'])}")


if __name__ == "__main__":
    run(main)
