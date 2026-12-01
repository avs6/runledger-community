"""
11 · OpenAI SDK: two ways to get OpenAI-compatible calls into RunLedger.

  A. Through the gateway (recommended). Point the OpenAI client at the gateway with the
     workspace API key. The gateway routes the alias, enforces budgets and policies,
     and records the run itself. Works for any OpenAI-compatible SDK.
  B. SDK instrumentation, provider called directly. rl.instrument() patches the OpenAI
     client so every call is recorded as a run; rl.context() attaches the end user,
     session and feature tag. Two turns in one session show up as a multi-turn session.

Part A uses a gateway route created for this run (an Ollama route by default: a local
Ollama or the mock provider; see RUNLEDGER_EXAMPLE_PROVIDER). Part B calls the provider
named by OPENAI_BASE_URL / OPENAI_API_KEY (any OpenAI-compatible server, including a
local Ollama at http://localhost:11434/v1). Part B is skipped when OPENAI_API_KEY is unset.

Docs: docs/instrumentation/python-sdk.mdx, docs/gateway/overview.mdx · Dashboard: Runs (/runs, Sessions tab)
"""

from __future__ import annotations

import os

from _common import (
    BASE_URL,
    EXAMPLE_MODEL,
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
from openai import OpenAI
from runledger_sdk import RunLedger


def main() -> None:
    s = management()
    tag = f"openai-example-{suffix()}"

    step("A. OpenAI client -> RunLedger gateway")
    route = ensure_chat_route()
    client = OpenAI(base_url=openai_base_url(), api_key=api_key())
    reply = client.chat.completions.create(
        model=route["alias"],
        messages=[{"role": "user", "content": "Say hello in five words."}],
        max_tokens=20,
        # Gateway-specific fields ride in extra_body: attribution and caching.
        extra_body={"metadata": {"feature_tag": tag}, "cache": False},
        extra_headers={"X-RunLedger-End-User-Id": "user-42"},
    )
    print(f"reply: {reply.choices[0].message.content!r}  usage: {reply.usage.total_tokens} tokens")
    runs = wait_for(lambda: s.get("/runs", params={"feature_tag": tag}).json().get("items"))
    check(runs, f"no gateway run recorded for feature_tag={tag}")
    print(
        f"gateway recorded run {runs[0]['id']}: {runs[0]['total_input_tokens']} in / "
        f"{runs[0]['total_output_tokens']} out tokens, model {runs[0]['primary_model']}"
    )

    if not os.getenv("OPENAI_API_KEY"):
        print("\nPart B skipped: set OPENAI_API_KEY (and OPENAI_BASE_URL for a non-OpenAI server).")
        return

    step("B. rl.instrument(): direct provider calls recorded by the SDK")
    rl = RunLedger(api_key=api_key(), base_url=BASE_URL)
    rl.instrument()
    direct = OpenAI()  # OPENAI_API_KEY / OPENAI_BASE_URL from the environment
    model = os.getenv("OPENAI_MODEL", EXAMPLE_MODEL if os.getenv("OPENAI_BASE_URL") else "gpt-4o-mini")
    session_id = f"session-{suffix()}"
    history = [{"role": "system", "content": "You are a terse assistant."}]
    with rl.context(end_user_id="user-42", session_id=session_id, feature_tag=tag + "-direct"):
        for question in ["What is RunLedger?", "And in one word?"]:
            history.append({"role": "user", "content": question})
            answer = direct.chat.completions.create(model=model, messages=history, max_tokens=30)
            text = answer.choices[0].message.content
            history.append({"role": "assistant", "content": text})
            print(f"  {question!r} -> {text!r}")
    rl.flush()

    session = wait_for(lambda: (r := s.get(f"/sessions/{session_id}")).status_code == 200 and r.json())
    check(session, f"session {session_id} was not recorded")
    turns = session.get("runs") or session.get("items") or []
    print(f"session {session_id} recorded ({len(turns) or 'see dashboard'} run(s); both turns share the context's run)")
    print(f"open it: {dashboard('/runs?tab=sessions')}")


if __name__ == "__main__":
    run(main)
