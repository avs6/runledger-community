"""End-to-end verification of inferred outcomes, run replay and add-to-dataset
(Wave 5.5 #16 and #13), against a running API, worker, beat and gateway.

  1. Signs in, mints a workload key, creates a route on the mock provider and a FULL
     capture scope for a unique workflow (so the gateway run keeps its conversation).
  2. Inferred outcomes: ingests three finished runs that ended ten minutes ago (past
     the grace period): one succeeded, one failed, one succeeded with a tool error. The
     ``outcomes.infer`` beat task (every 2 minutes) gives each an inferred ``run``
     outcome: success, run_failed, tool_error. ``source=inferred`` filters them.
  3. An explicit outcome for a run replaces its inferred one; editing an inferred
     outcome makes it explicit.
  4. Replay: a gateway call for the workflow is recorded with its conversation;
     ``POST /experiments/from-run`` replays it on the alias it was sent to, as a
     ``replay`` experiment that completes with one gateway call. An ingested run that
     never went through the gateway needs models (422).
  5. Add to dataset: the run starts a dataset; adding it again changes nothing; a run
     with no captured conversation is a 422.

Needs RUNLEDGER_E2E_GATEWAY_URL and RUNLEDGER_E2E_MOCK_PROVIDER_PORT (the ollama
provider pointed at the mock). Step 2 waits for the beat task, up to three minutes.
Everything created is deleted at the end (RUNLEDGER_E2E_KEEP=1 keeps it).
"""

from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from conftest import E2EConfig

pytestmark = pytest.mark.live


def _iso(dt: datetime) -> str:
    return dt.isoformat().replace("+00:00", "Z")


def _ended_run(
    feature: str, status: str, *, tool_status: str | None = None
) -> tuple[str, list[dict[str, Any]]]:
    run_id, span_id = str(uuid.uuid4()), str(uuid.uuid4())
    start = datetime.now(UTC) - timedelta(minutes=10)
    end = start + timedelta(seconds=1)
    events: list[dict[str, Any]] = [
        {
            "event_type": "run_start",
            "run_id": run_id,
            "started_at": _iso(start),
            "feature_tag": feature,
        },
        {
            "event_type": "span_start",
            "span_id": span_id,
            "run_id": run_id,
            "span_type": "tool",
            "name": "lookup",
            "started_at": _iso(start),
        },
    ]
    if tool_status:
        events.append(
            {
                "event_type": "tool_call",
                "run_id": run_id,
                "span_id": span_id,
                "tool_name": "lookup",
                "tool_type": "read",
                "status": tool_status,
            }
        )
    events += [
        {
            "event_type": "span_end",
            "span_id": span_id,
            "run_id": run_id,
            "status": status,
            "ended_at": _iso(end),
        },
        {"event_type": "run_end", "run_id": run_id, "status": status, "ended_at": _iso(end)},
    ]
    return run_id, events


def _wait(predicate: Any, timeout: float, every: float = 2.0) -> Any:
    deadline = time.monotonic() + timeout
    value = predicate()
    while not value and time.monotonic() < deadline:
        time.sleep(every)
        value = predicate()
    return value


def test_outcomes_and_replay(e2e: E2EConfig) -> None:
    if not e2e.gateway_url or not e2e.mock_provider_url:
        pytest.skip("needs RUNLEDGER_E2E_GATEWAY_URL and RUNLEDGER_E2E_MOCK_PROVIDER_PORT")
    api = httpx.Client(base_url=e2e.api_url, timeout=30)
    gateway = e2e.gateway_url.rstrip("/")
    suffix = uuid.uuid4().hex[:8]
    feature = f"verify-outcomes-{suffix}"
    alias = f"verify-replay-{suffix}"
    created: dict[str, list[str]] = {"routes": [], "keys": [], "datasets": [], "experiments": []}

    login = api.post("/auth/login", json={"email": e2e.admin_email, "password": e2e.admin_password})
    assert login.status_code == 200, login.text
    session = {"Authorization": f"Bearer {login.json()['api_key']}"}
    window = {
        "from": _iso(datetime.now(UTC) - timedelta(hours=1)),
        "to": _iso(datetime.now(UTC) + timedelta(hours=1)),
    }

    def outcomes(**params: Any) -> list[dict[str, Any]]:
        r = api.get("/outcomes", headers=session, params={**window, "limit": 50, **params})
        assert r.status_code == 200, r.text
        return list(r.json()["items"])

    try:
        # ── 1. setup ────────────────────────────────────────────────────────
        key = api.post("/settings/api-keys", headers=session, json={"name": f"verify-{feature}"})
        assert key.status_code in (200, 201), key.text
        created["keys"].append(key.json()["id"])
        raw_key = key.json()["key"]
        route = api.post(
            "/gateway/routes",
            headers=session,
            json={"alias": alias, "provider": "ollama", "target_model": f"{alias}-model"},
        )
        assert route.status_code == 201, route.text
        created["routes"].append(route.json()["id"])
        scope = api.put(
            "/settings/capture-policy/scopes",
            headers=session,
            json={"scope_type": "feature_tag", "scope_id": feature, "privacy_mode": "FULL"},
        )
        assert scope.status_code == 200, scope.text

        # ── 2. inferred outcomes ────────────────────────────────────────────
        ok_run, e_ok = _ended_run(feature, "succeeded")
        failed_run, e_failed = _ended_run(feature, "failed")
        tool_run, e_tool = _ended_run(feature, "succeeded", tool_status="error")
        sent = api.post(
            "/ingest/v1/batch",
            headers={"Authorization": f"Bearer {raw_key}"},
            json={"events": e_ok + e_failed + e_tool},
        )
        assert sent.status_code == 202, sent.text
        mine = {ok_run, failed_run, tool_run}

        def inferred() -> dict[str, dict[str, Any]] | None:
            items = {
                o["run_id"]: o
                for o in outcomes(
                    source="inferred",
                    outcome_type="run",
                    **{"from": _iso(datetime.now(UTC) - timedelta(hours=1))},
                )
                if o["run_id"] in mine
            }
            return items if len(items) == 3 else None

        found = _wait(inferred, timeout=180, every=5)
        assert found, "the outcomes.infer task inferred the three runs (needs the beat)"
        assert (found[ok_run]["success"], found[ok_run]["labels"]["inferred_from"]) == (
            True,
            "run_succeeded",
        )
        assert (found[failed_run]["success"], found[failed_run]["labels"]["inferred_from"]) == (
            False,
            "run_failed",
        )
        assert (found[tool_run]["success"], found[tool_run]["labels"]["inferred_from"]) == (
            False,
            "tool_error",
        )
        assert all(o["source"] == "inferred" for o in found.values())
        explicit_only = outcomes(source="explicit", run_id=ok_run)
        assert explicit_only == [], "source=explicit leaves inferred outcomes out"

        # ── 3. explicit replaces inferred; editing confirms ────────────────
        r = api.post(
            "/outcomes",
            headers=session,
            json={"run_id": ok_run, "outcome_type": f"resolved-{suffix}", "success": False},
        )
        assert r.status_code == 201, r.text
        left = outcomes(run_id=ok_run)
        assert [(o["source"], o["outcome_type"]) for o in left] == [
            ("explicit", f"resolved-{suffix}")
        ], left
        tool_outcome = found[tool_run]
        r = api.put(
            f"/outcomes/{tool_outcome['id']}",
            headers=session,
            json={
                "run_id": tool_run,
                "outcome_type": "run",
                "success": True,
                "labels": tool_outcome["labels"],
            },
        )
        assert r.status_code == 200 and r.json()["source"] == "explicit", r.text

        # ── 4. replay a gateway run ────────────────────────────────────────
        chat = httpx.post(
            f"{gateway}/gateway/chat/completions",
            headers={"Authorization": f"Bearer {raw_key}"},
            json={
                "model": alias,
                "messages": [{"role": "user", "content": f"replay me {suffix}"}],
                "metadata": {"workflow": feature},
                "cache": False,
            },
            timeout=60,
        )
        assert chat.status_code == 200, chat.text

        def gateway_run() -> str | None:
            r = api.get("/gateway/requests", headers=session, params={"alias": alias, "limit": 5})
            items = (
                [i for i in r.json().get("items", []) if i.get("run_id")]
                if r.status_code == 200
                else []
            )
            return items[0]["run_id"] if items else None

        run_id = _wait(gateway_run, timeout=30, every=1)
        assert run_id, "the gateway call is recorded as a run"

        def replayed() -> httpx.Response | None:
            r = api.post(f"/experiments/from-run?run_id={run_id}", headers=session, json={})
            # The captured conversation is written with the run; retry until it is.
            return r if r.status_code != 422 else None

        replay = _wait(replayed, timeout=30, every=1)
        assert replay is not None and replay.status_code == 201, (
            replay.text if replay else "no capture"
        )
        exp = replay.json()
        created["experiments"].append(exp["id"])
        created["datasets"].append(exp["dataset_id"])
        assert exp["mode"] == "replay" and exp["models"] == [
            {"model": alias, "label": "original alias"}
        ]

        def finished() -> dict[str, Any] | None:
            got = api.get(f"/experiments/{exp['id']}", headers=session).json()
            return got if got["status"] in ("completed", "failed") else None

        done = _wait(finished, timeout=60, every=1)
        assert done and done["status"] == "completed", done
        assert done["results"]["summary"]["calls"] == 1 and done["run_count"] == 1, done["results"]
        no_models = api.post(f"/experiments/from-run?run_id={failed_run}", headers=session, json={})
        assert no_models.status_code == 422, no_models.text

        # ── 5. add to dataset ──────────────────────────────────────────────
        ds = api.post(
            "/datasets/from-runs",
            headers=session,
            json={
                "name": f"verify-runs-{suffix}",
                "run_ids": [run_id],
                "use_output_as_expected": True,
            },
        )
        assert ds.status_code == 201, ds.text
        created["datasets"].append(ds.json()["id"])
        again = api.post(
            f"/datasets/{ds.json()['id']}/runs", headers=session, json={"run_ids": [run_id]}
        )
        assert again.status_code == 200 and again.json()["item_count"] == 1, again.text
        uncaptured = api.post(
            f"/datasets/{ds.json()['id']}/runs", headers=session, json={"run_ids": [failed_run]}
        )
        assert uncaptured.status_code == 422, uncaptured.text
    finally:
        if not e2e.keep:
            for eid in created["experiments"]:
                api.delete(f"/experiments/{eid}", headers=session)
            for did in created["datasets"]:
                api.delete(f"/datasets/{did}", headers=session)
            for rid in created["routes"]:
                api.delete(f"/gateway/routes/{rid}", headers=session)
            for kid in created["keys"]:
                api.delete(f"/settings/api-keys/{kid}", headers=session)
            api.delete(
                "/settings/capture-policy/scopes",
                headers=session,
                params={"scope_type": "feature_tag", "scope_id": feature},
            )
            # Runs and their outcomes are workspace history, kept like any recorded run.
