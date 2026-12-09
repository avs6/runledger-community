"""
61 · Evaluations: score runs, build a dataset, compare models with an experiment.

  1. Gateway traffic for a workflow, so there are runs to evaluate.
  2. Scores: attach a human score to a run (POST /evaluations/scores; rl.score() in the
     SDK does the same).
  3. A rule evaluator (no model needed): pass when the run succeeded and cost less than
     a threshold. Run it over the recent runs; edit it; delete it at the end.
     (llm_judge evaluators work the same way with a judge model alias.)
  4. A dataset of test cases (input + expected output). POST /datasets/from-runs turns
     captured runs into one instead — runs recorded by the SDK with
     RunLedger(privacy_mode=PrivacyMode.FULL) carry the conversation it needs.
  5. An eval experiment through the gateway: the dataset against two route aliases,
     with score, match rate, latency and cost per model, and the deltas between them.
     A route recommendation can be raised from the result (Optimization › Flywheel).
  6. Score summary and regressions for the workspace.
  7. Replay a run and add it to a dataset (Run detail › Replay / Add to dataset): FULL
     capture for one workflow keeps the gateway run's conversation; POST
     /experiments/from-run replays it on the alias it was sent to; POST /datasets/{id}/runs
     adds it to the golden dataset.

Docs: docs/governance/evaluations.mdx, docs/observability/replay-lab.mdx
Dashboard: Evaluation (/evaluation: Scores, Experiments, Datasets, Evaluators)
"""

from __future__ import annotations

from _common import (
    check,
    ensure_chat_route,
    expect,
    management,
    on_exit,
    price_example_model,
    run,
    send_traffic,
    step,
    suffix,
    wait_for,
)


def main() -> None:
    s = management()
    workflow = f"eval-example-{suffix()}"

    step("1. Runs to evaluate")
    price_example_model()
    route_a = ensure_chat_route()
    route_b = ensure_chat_route()
    run_ids = send_traffic(route_a["alias"], workflow, count=3)

    step("2. A human score on a run")
    score = expect(s.post("/evaluations/scores", json={"run_id": run_ids[0], "name": "helpfulness", "value": 0.9, "label": "good", "source": "human"}))
    print(f"  {score['name']}={score['value']} on run {run_ids[0][:8]}")

    step("3. A rule evaluator")
    ev = expect(
        s.post(
            "/evaluations/evaluators",
            json={
                "name": f"cheap-and-successful-{suffix()}",
                "type": "rule",
                "config": {
                    "rules": [
                        {"field": "status", "op": "eq", "value": "succeeded"},
                        {"field": "total_cost_usd", "op": "lt", "value": 0.01},
                    ],
                    "aggregation": "min",
                },
            },
        )
    )
    on_exit("delete evaluator", lambda: s.delete(f"/evaluations/evaluators/{ev['id']}"))
    result = expect(s.post(f"/evaluations/evaluators/{ev['id']}/run", json={"run_ids": run_ids, "wait": True}))
    print(f"  evaluated {result['evaluated']} run(s), {result['scores_created']} score(s), {result['errors']} error(s)")
    expect(s.put(f"/evaluations/evaluators/{ev['id']}", json={"description": "Gate for the support workflow"}))

    step("4. A dataset")
    ds = expect(
        s.post(
            "/datasets",
            json={
                "name": f"{workflow}-golden",
                "items": [
                    {"input": "What is 2+2? Answer with a number.", "expected_output": "4"},
                    {"input": "Capital of France? One word.", "expected_output": "Paris"},
                    {"input": "Reply with the word pong.", "expected_output": "pong"},
                ],
            },
        )
    )
    on_exit("delete dataset", lambda: s.delete(f"/datasets/{ds['id']}"))
    print(f"  dataset {ds['name']}: {ds['item_count']} item(s)")

    step("5. Eval experiment: two aliases on the dataset")
    exp = expect(
        s.post(
            "/experiments",
            json={"name": f"{workflow}-compare", "mode": "eval", "dataset_id": ds["id"], "models": [{"model": route_a["alias"]}, {"model": route_b["alias"]}]},
        )
    )
    on_exit("delete experiment", lambda: s.delete(f"/experiments/{exp['id']}"))
    exp = expect(s.post(f"/experiments/{exp['id']}/run", params={"wait": "true"}), 200, 201, 202)
    summary = exp["results"]["summary"]
    print(f"  status={exp['status']} calls={summary['calls']} errors={summary['errors']} via={summary['via']}")
    for row in exp["results"]["models"]:
        print(f"  {row['label']:<24} score={row['avg_score']} match={row['expected_match_rate']} latency={row['avg_latency_ms']}ms")
    check(summary["calls"] > 0 and summary["errors"] == 0, "the experiment should call both aliases without errors")

    step("6. Score summary and regressions")
    for item in expect(s.get("/analytics/scores/summary"))["items"]:
        if item["name"] in (ev["name"], "helpfulness"):
            print(f"  {item['name']}: avg {float(item['avg_value']):.2f} over {item['sample_count']} score(s)")
    regressions = expect(s.get("/analytics/scores/regressions"))
    print(f"  regressions: {len(regressions.get('items', regressions) if isinstance(regressions, dict) else regressions)}")

    step("7. Replay a run, add it to a dataset")
    captured = f"{workflow}-captured"
    expect(s.put("/settings/capture-policy/scopes", json={"scope_type": "feature_tag", "scope_id": captured, "privacy_mode": "FULL"}))
    on_exit("delete capture scope", lambda: s.delete("/settings/capture-policy/scopes", params={"scope_type": "feature_tag", "scope_id": captured}))
    [run_id] = send_traffic(route_a["alias"], captured, count=1)
    last: dict = {}

    def try_replay():  # noqa: ANN202
        r = s.post("/experiments/from-run", params={"run_id": run_id}, json={})
        last.update(status=r.status_code, body=r.text[:300])
        return r.status_code == 201 and r.json()

    replay = wait_for(try_replay, timeout=30)
    check(replay, f"the captured run should replay (last answer: {last.get('status')} {last.get('body')})")
    on_exit("delete replay", lambda: s.delete(f"/experiments/{replay['id']}"))
    on_exit("delete replay dataset", lambda: s.delete(f"/datasets/{replay['dataset_id']}"))
    done = wait_for(lambda: (e := expect(s.get(f"/experiments/{replay['id']}")))["status"] in ("completed", "failed") and e, timeout=60)
    print(f"  replay of run {run_id[:8]} on {replay['models'][0]['model']}: {done['status']}, {done['results']['summary']['calls']} call(s)")
    grown = expect(s.post(f"/datasets/{ds['id']}/runs", json={"run_ids": [run_id], "use_output_as_expected": True}))
    print(f"  added to {grown['name']}: {grown['item_count']} item(s)")


if __name__ == "__main__":
    run(main)
