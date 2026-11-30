"""
60 · Prompts: version, compare, promote with an approval, serve from the gateway.

  1. Create a managed prompt; add a dev version and an improved staging version with a
     {{product}} variable. Compare them (diff).
  2. Your app fetches and renders a version with the SDK (rl.get_prompt), cached for
     60 seconds.
  3. Promote staging → production. Writing to production needs an approved
     prompt_promote approval: one user (playing CI) asks for it, a reviewer — a different
     identity — approves, then the promotion goes through.
  4. The gateway serves it: "prompt": "<name>@prod" prepends the production version and
     the run records which prompt version it used. Per-version metrics follow.

Docs: docs/governance/prompts.mdx, docs/governance/approvals.mdx · Dashboard: /prompts
"""

from __future__ import annotations

from _common import (
    BASE_URL,
    api_key,
    chat,
    check,
    ensure_chat_route,
    expect,
    gateway,
    management,
    on_exit,
    run,
    step,
    suffix,
    teammate,
)
from runledger_sdk import RunLedger


def main() -> None:
    s = management()
    name = f"support-agent-{suffix()}"

    step("1. Versions and a diff")
    expect(s.post("/prompts", json={"name": name, "description": "Support agent system prompt"}))
    on_exit("delete prompt", lambda: s.delete(f"/prompts/{name}"))
    v1 = expect(s.post(f"/prompts/{name}/versions", json={"content": "You answer support tickets.", "environment": "dev", "commit_message": "first draft"}))
    v2 = expect(
        s.post(
            f"/prompts/{name}/versions",
            json={
                "content": "You answer support tickets for {{product}}. Cite the help-centre article you used.",
                "variables": [{"name": "product", "required": True}],
                "environment": "staging",
                "commit_message": "cite sources",
            },
        )
    )
    print(f"  v{v1['version']} ({v1['environment']}), v{v2['version']} ({v2['environment']})")
    diff = expect(s.get(f"/prompts/{name}/diff", params={"from": v1["version"], "to": v2["version"]}))
    print(f"  diff v{v1['version']}..v{v2['version']}: +{diff['added']} / -{diff['removed']} line(s)")

    step("2. Fetch and render with the SDK")
    rl = RunLedger(api_key=api_key(), base_url=BASE_URL)
    rendered = rl.get_prompt(name, environment="staging", variables={"product": "RunLedger"})
    print(f"  v{rendered['version']}: {rendered['content']!r}")
    check("RunLedger" in rendered["content"], "the variable should be rendered")

    step("3. Promote staging -> production with an approval")
    ci = teammate()  # whoever requests can't approve: a second user plays CI
    blocked = s.post(f"/prompts/{name}/promote", json={"source_environment": "staging", "target_environment": "production"})
    print(f"  promote without approval -> {blocked.status_code}")
    req = expect(ci.post(f"/prompts/{name}/promotion-requests", json={"source_environment": "staging", "version": v2["version"], "reason": "Eval suite passed"}))
    approval_id = req.get("approval_id") or req["id"]
    print(f"  CI requested approval {approval_id[:8]} ({req.get('status')})")
    decided = expect(s.put(f"/approvals/{approval_id}/approve", json={"note": "Eval results look good"}))
    print(f"  approved by {decided['decided_by']}")
    prod = expect(
        s.post(f"/prompts/{name}/promote", json={"source_environment": "staging", "target_environment": "production", "approval_id": approval_id})
    )
    print(f"  production is now v{prod['version']}")

    step("4. Served by the gateway")
    route = ensure_chat_route()
    resp = chat(gateway(), route["alias"], "Where is my invoice?", cache=False, prompt=f"{name}@prod")
    expect(resp, 200)
    print(f"  X-RunLedger-Decision: {resp.headers.get('x-runledger-decision')}")
    check(f"prompt={name}@" in resp.headers.get("x-runledger-decision", ""), "the run should record the prompt version")
    metrics = expect(s.get(f"/prompts/{name}/metrics"))
    for m in metrics["items"]:
        print(f"  v{m['version']} ({m['environment']}): {m['run_count']} run(s), avg score {m['avg_score']}")


if __name__ == "__main__":
    run(main)
