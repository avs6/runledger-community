"""
10 · Workflow spine: define a workflow, send its traffic, read its health.

  1. Create a workflow linked to a feature tag (409 if another live workflow owns it).
  2. Register an agent with a monthly budget envelope.
  3. Run a function as the workflow with the SDK decorator. Every call is one run,
     attributed to the workflow and the agent at ingest; failures are recorded too.
     The model call is recorded by hand so the example needs no provider; with
     rl.instrument() (11_openai_sdk) or the gateway (20_gateway_routes) it's automatic.
  4. Read the Workflow page data: health card, runs and cost by step.

The same attribution works without the SDK: the X-RunLedger-Workflow header on
/ingest/v1/*, the OTLP attribute runledger.workflow, or metadata.feature_tag on
gateway requests.

Docs: docs/agentic/workflows.mdx · Dashboard: /workflows
"""

from __future__ import annotations

from _common import BASE_URL, api_key, check, dashboard, expect, management, on_exit, run, step, suffix, wait_for
from runledger_sdk import RunLedger, RunLedgerBudgetExceededError, get_run_id


def main() -> None:
    s = management()
    tag = f"support-triage-{suffix()}"

    step("1. Create a workflow linked to a feature tag")
    wf = expect(s.post("/workflows", json={"name": f"Support triage {tag[-6:]}", "feature_tag": tag}))
    on_exit("delete workflow", lambda: s.delete(f"/workflows/{wf['id']}"))
    print(f"workflow {wf['id']} owns tag {tag}")

    step("2. Register an agent with a $5 monthly envelope")
    agent = expect(s.post("/agents", json={"name": f"triage-bot-{tag[-6:]}", "budget_envelope": "5.00"}))
    on_exit("delete agent", lambda: s.delete(f"/agents/{agent['id']}"))

    step("3. Run traffic as the workflow (SDK, workspace API key)")
    rl = RunLedger(api_key=api_key(), base_url=BASE_URL)

    @rl.workflow(tag, agent_id=agent["id"])
    def triage(ticket: str) -> str:
        helper = rl.agent_helper()
        span = helper.record_span(run_id=get_run_id(), name="classify", span_type="llm")
        helper.record_model_call(
            run_id=get_run_id(),
            span_id=span,
            provider="openai",
            model="gpt-4o-mini",
            input_tokens=420,
            output_tokens=60,
            latency_ms=700,
            cost_usd="0.0009",
        )
        if "refund" in ticket:
            raise ValueError("needs a human")
        return "billing"

    for ticket in ["card declined", "invoice copy", "refund please"]:
        try:
            print(f"  {ticket!r} -> {triage(ticket)}")
        except ValueError as exc:
            print(f"  {ticket!r} -> failed ({exc})")
        except RunLedgerBudgetExceededError as exc:
            print(f"  refused by the agent envelope: {exc}")
    rl.flush()

    step("4. Read the workflow's health, runs and cost by step")
    overview = wait_for(
        lambda: (o := s.get(f"/workflows/{wf['id']}/overview").json())["health"]["runs"] >= 3 and o,
        timeout=30,
    )
    check(overview, "the three runs never reached the workflow (is the worker running?)")
    h = overview["health"]
    print(
        f"health: {h['runs']} runs, success {h['success_rate']}, "
        f"cost/success {h['cost_per_success']}, p95 {h['p95_latency_ms']} ms"
    )
    cost = expect(s.get(f"/workflows/{wf['id']}/cost"))
    for item in cost["cost_by_step"]:
        print(f"  step {item['step_name']}: ${item['total_cost']} over {item['invocation_count']} calls")
    print(f"open it: {dashboard('/workflows/' + wf['id'])}")


if __name__ == "__main__":
    run(main)
