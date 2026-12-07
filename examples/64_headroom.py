"""
64 · Headroom: compress tool-heavy requests in the gateway and read the recorded savings.

Headroom is a stage of the Context Compiler. It compresses what goes into the model (JSON
tool output, logs, search results, diffs, HTML, and prose with the Kompress model) inside
your deployment, fails open, and records tokens and dollars saved on every request.

  1. A route with the compiler on and a context_compiler_config.headroom block. Headroom is
     off until a route turns it on; the default mode is "cache".
  2. A tool-heavy request (an agent turn with a large JSON tool result), forced to token
     mode per request with the X-RunLedger-Headroom header. The X-RunLedger-Decision
     header carries headroom=<status>/<mode> and headroom_saved=<tokens>; the decision
     trace and the gateway request record carry the full outcome.
  3. Cache mode (the default): two turns of one conversation (metadata.session_id). The
     second turn resends what was forwarded last turn byte for byte and compresses only
     what is new, so the provider's prompt cache keeps hitting.
  4. X-RunLedger-Headroom: off skips the stage for one request.

Fail-open: if the compiler or the Headroom stage isn't running, requests are served
unchanged and this example says so instead of failing.

Docs: docs/optimization/headroom.mdx, docs/optimization/context-compiler.mdx
Dashboard: /gateway (route › optimization), Runs › Requests, FinOps › Savings
"""

from __future__ import annotations

import json
import re

from _common import (
    check,
    ensure_chat_route,
    expect,
    gateway,
    management,
    run,
    step,
    suffix,
    wait_for,
)

OUTCOMES = {"applied", "skipped", "failed_open"}


def tool_heavy_messages(question: str) -> list[dict]:
    """An agent turn: the model called a tool and got back a large JSON result."""
    rows = [
        {
            "request_id": f"req-{i:05d}",
            "status": "error" if i % 23 == 0 else "ok",
            "region": ["eu-west-1", "us-east-1", "ap-south-1"][i % 3],
            "latency_ms": 40 + (i * 7) % 300,
            "route": "support-bot",
            "tokens": {"input": 900 + i % 50, "output": 120 + i % 30},
        }
        for i in range(400)
    ]
    return [
        {"role": "system", "content": "You are an operations assistant. Answer from the tool output."},
        {"role": "user", "content": "List yesterday's gateway requests."},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {"id": "call_1", "type": "function", "function": {"name": "list_requests", "arguments": "{\"day\": \"yesterday\"}"}}
            ],
        },
        {"role": "tool", "tool_call_id": "call_1", "content": json.dumps(rows)},
        {"role": "user", "content": question},
    ]


def header_headroom(resp) -> dict[str, str]:
    """headroom=<status>[/<mode>]; headroom_saved=<n>; headroom_saved_usd=<usd> from the header."""
    raw = resp.headers.get("x-runledger-decision") or ""
    return dict(re.findall(r"(headroom(?:_saved(?:_usd)?)?)=([^;\s]+)", raw))


def records_for(s, workflow: str) -> list[dict]:
    return wait_for(lambda: s.get("/gateway/requests", params={"workflow": workflow}).json().get("items"), timeout=30)


def decision_for(s, workflow: str) -> dict:
    runs = wait_for(lambda: s.get("/runs", params={"feature_tag": workflow}).json().get("items"), timeout=30)
    check(runs, f"no run for {workflow}")
    return expect(s.get(f"/gateway/runs/{runs[0]['id']}/decision"))["decision"]


def report(s, resp, workflow: str) -> dict | None:
    """Print the header, decision trace and request record for one request; return the trace entry."""
    hdr = header_headroom(resp)
    print(f"  X-RunLedger-Decision headroom: {hdr or '(none)'}")
    hr = decision_for(s, workflow).get("headroom")
    record = records_for(s, workflow)[0]
    if not hr:
        print("  served unchanged: the Headroom stage isn't running here (fail-open)")
        return None
    print(
        f"  trace: {hr.get('status')} mode={hr.get('mode')} saved={hr.get('tokens_saved')} tokens "
        f"(${hr.get('cost_saved_usd')}) reason={hr.get('reason')}"
    )
    print(
        f"  record: status={record.get('headroom_status')} {record.get('headroom_tokens_before')} -> "
        f"{record.get('headroom_tokens_after')} tokens, saved ${record.get('headroom_cost_saved_usd')}"
    )
    check(hr.get("status") in OUTCOMES, f"unexpected headroom status {hr.get('status')}")
    check(record.get("headroom_status") == hr.get("status"), "the request record should match the trace")
    if hr.get("status") == "applied":
        check((hr.get("tokens_saved") or 0) > 0, "an applied compression should save tokens")
        check(record.get("headroom_tokens_saved") == hr.get("tokens_saved"), "recorded tokens saved should match")
        check(hdr.get("headroom", "").startswith("applied"), "the header should say applied")
    return hr


def main() -> None:
    s = management()
    gw = gateway()

    step("1. A route with Headroom on")
    route = ensure_chat_route(
        context_compiler_enabled=True,
        context_compiler_config={
            "token_threshold": 0,
            "headroom": {
                "enabled": True,
                "mode": "cache",  # the default: per-session replay keeps provider prefix caches valid
                "kompress": True,  # ONNX ModernBERT for prose; baked into the compiler image
                "protect_recent_turns": 2,
                "min_tokens": 500,
            },
        },
    )
    print(f"  route {route['alias']}: headroom {route.get('context_compiler_config', {}).get('headroom')}")

    step("2. A tool-heavy request, token mode for this request")
    workflow = f"headroom-example-{suffix()}"
    resp = gw.post(
        "/gateway/chat/completions",
        json={
            "model": route["alias"],
            "messages": tool_heavy_messages("Which request ids failed?"),
            "cache": False,
            "metadata": {"feature_tag": workflow},
        },
        headers={"X-RunLedger-Headroom": "token"},
    )
    expect(resp, 200)
    hr = report(s, resp, workflow)
    if hr is None:
        return

    step("3. Cache mode across two turns of one conversation")
    session = f"headroom-session-{suffix()}"
    messages = tool_heavy_messages("Which request ids failed?")
    for turn in (1, 2):
        workflow = f"headroom-cache-{turn}-{suffix()}"
        resp = gw.post(
            "/gateway/chat/completions",
            json={
                "model": route["alias"],
                "messages": messages,
                "cache": False,
                "metadata": {"feature_tag": workflow, "session_id": session},
            },
        )
        body = expect(resp, 200)
        print(f"  turn {turn}:")
        report(s, resp, workflow)
        answer = body["choices"][0]["message"].get("content") or ""
        messages = [*messages, {"role": "assistant", "content": answer}, {"role": "user", "content": "And which region had the most errors?"}]

    step("4. X-RunLedger-Headroom: off for one request")
    workflow = f"headroom-off-{suffix()}"
    resp = gw.post(
        "/gateway/chat/completions",
        json={"model": route["alias"], "messages": tool_heavy_messages("How many requests were there?"), "cache": False, "metadata": {"feature_tag": workflow}},
        headers={"X-RunLedger-Headroom": "off"},
    )
    expect(resp, 200)
    hr = decision_for(s, workflow).get("headroom") or {}
    print(f"  headroom: {hr.get('status') or 'not run'} ({hr.get('reason')})")
    check(hr.get("status") != "applied", "the off override should skip compression")


if __name__ == "__main__":
    run(main)
