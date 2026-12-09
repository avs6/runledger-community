"""Run every golden case (cases/*.json) against the selected engine (README.md)."""

from __future__ import annotations

import json
import os
from typing import Any

import pytest
from harness import (
    Case,
    World,
    apply_counters,
    compare,
    expected_for,
    load_cases,
    materialize,
)

CASES = load_cases()


async def _cleanup(db_factory: Any, redis: Any, world: World) -> None:
    from runledger_api.services import gateway_snapshot
    from sqlalchemy import text

    user_ids = [v for k, v in world.refs.items() if k.startswith("user")]
    async with db_factory() as db:
        await db.execute(text("DELETE FROM workspaces WHERE id = :id"), {"id": world.workspace_id})
        await db.execute(text("DELETE FROM tenants WHERE id = :id"), {"id": world.tenant_id})
        for uid in user_ids:
            await db.execute(text("DELETE FROM users WHERE id = :id"), {"id": uid})
        await db.commit()
    await gateway_snapshot.drain()
    # The workspace is gone: publishing removes its Redis snapshot and key index.
    await gateway_snapshot.publish_workspace(world.workspace_id, trigger="golden.cleanup")


async def _run(golden: Any, case: Case) -> tuple[World, dict[str, Any], dict[str, Any]]:
    from runledger_api.services import gateway_snapshot

    redis = golden.redis
    async with golden.db_factory() as db:
        world = await materialize(db, case)
    try:
        await gateway_snapshot.drain()
        result = await gateway_snapshot.publish_workspace(world.workspace_id, trigger="golden")
        assert result.version is not None, "snapshot not published"
        envelope = await gateway_snapshot.read_published(redis, world.workspace_id)
        assert envelope is not None and gateway_snapshot.verify(envelope), "bad snapshot"
        world.envelope = {k: v for k, v in envelope.items() if k != "published_at"}
        body = json.loads(envelope["body"])
        async with golden.db_factory() as db:
            await apply_counters(db, redis, world, case.counters)
        if golden.parity:
            # Shadow mode: the engine decides first without committing, then Python
            # decides the same state; the engine's comparator checks the two answers.
            raw = await golden.engine.raw(world, case, dry_run=True)
            observed = golden.engine.normalize(world, raw)
            if raw.get("outcome") != "fallback":
                python_answer = await golden.python.raw(world, case)
                observed["parity_mismatches"] = golden.engine.compare(raw, python_answer)
            return world, body, observed
        observed = await golden.engine.decide(world, case)
        return world, body, observed
    except BaseException:
        await _cleanup(golden.db_factory, redis, world)
        raise


@pytest.mark.golden
@pytest.mark.parametrize("case", CASES, ids=[c.id for c in CASES])
def test_golden_case(case: Case, golden: Any, runner: Any) -> None:
    from runledger_api.core.config import settings

    previous = settings.trusted_proxies
    settings.trusted_proxies = ",".join(case.snapshot.get("trusted_proxies", []))
    try:
        world, body, observed = runner.run(_run(golden, case))
    finally:
        settings.trusted_proxies = previous
    try:
        if os.environ.get("RUNLEDGER_GOLDEN_DUMP"):
            print(f"\n{case.id} observed:\n{json.dumps(observed, indent=2, sort_keys=True)}")
        # The snapshot says what a second engine can't decide alone.
        markers = {m["reason"] for m in body["requires_python"] if m["scope"] != "request"}
        markers |= {
            f"request:{m['reason']}" for m in body["requires_python"] if m["scope"] == "request"
        }
        missing = [m for m in case.expect.get("snapshot_markers", []) if m not in markers]
        assert not missing, f"snapshot lacks fallback markers {missing}; has {sorted(markers)}"
        absent = [m for m in case.expect.get("snapshot_markers_absent", []) if m in markers]
        assert not absent, f"snapshot has unexpected fallback markers {absent}"
        mismatches = observed.pop("parity_mismatches", [])
        assert not mismatches, (
            f"{case.id}: the engine's answer differs from the Python preflight's at {mismatches}"
        )
        problems = compare(expected_for(golden.engine.name, case), observed)
        assert not problems, (
            f"{case.id} ({case.source}): {case.description}\n  "
            + "\n  ".join(problems)
            + f"\nobserved: {json.dumps(observed, indent=2, sort_keys=True)}"
        )
    finally:
        runner.run(_cleanup(golden.db_factory, golden.redis, world))
