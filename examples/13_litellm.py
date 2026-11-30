"""
13 · LiteLLM: record every litellm.completion() call, whichever provider it goes to.

  1. rl.instrument_litellm() patches litellm.completion / acompletion. Each call becomes a
     run with a provider_call event; the provider comes from the model prefix
     (openai/, anthropic/, gemini/, ollama/ …) and LiteLLM's own response_cost is kept as
     a second cost signal.
  2. Calls inside rl.context() carry the end user, session and feature tag.
  3. Read the runs back.

By default the calls use LiteLLM's mock_response (no provider, no key), so the example
runs anywhere. Set LITELLM_MODEL (e.g. gpt-4o-mini with OPENAI_API_KEY, or
ollama/llama3.2) to make real calls.

Running a LiteLLM Proxy instead? Point an OpenAI client at the proxy and use
rl.instrument() (see 11_openai_sdk), or put RunLedger's gateway in front of your
providers and skip the proxy (20_gateway_routes).

Docs: docs/litellm.md · Dashboard: /runs
"""

from __future__ import annotations

import os

import litellm
from _common import BASE_URL, api_key, check, management, run, step, suffix, wait_for
from runledger_sdk import RunLedger

REAL_MODEL = os.getenv("LITELLM_MODEL", "")


def main() -> None:
    s = management()
    tag = f"litellm-example-{suffix()}"
    rl = RunLedger(api_key=api_key(), base_url=BASE_URL)

    step("1. Instrument LiteLLM")
    rl.instrument_litellm()

    step("2. Calls inside a context")
    model = REAL_MODEL or "gpt-4o-mini"
    extra = {} if REAL_MODEL else {"mock_response": "RunLedger records this call."}
    with rl.context(end_user_id="user-dana", session_id=f"s-{tag}", feature_tag=tag):
        for question in ["What does a gateway do?", "Why track cost per workflow?"]:
            resp = litellm.completion(
                model=model,
                messages=[{"role": "user", "content": question}],
                max_tokens=40,
                **extra,
            )
            print(f"  {question!r} -> {resp.choices[0].message.content!r}")
    rl.flush()

    step("3. Read the runs")
    runs = wait_for(lambda: s.get("/runs", params={"feature_tag": tag}).json().get("items"), timeout=30)
    check(runs, f"no runs recorded for {tag}")
    for r in runs:
        print(f"  run {r['id'][:8]} model={r['primary_model']} tokens={r['total_input_tokens']}/{r['total_output_tokens']}")


if __name__ == "__main__":
    run(main)
