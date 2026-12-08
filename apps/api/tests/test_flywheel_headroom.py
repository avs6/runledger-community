"""W4-C: Headroom as a Flywheel action dimension.

The gateway_requests Headroom columns come from W4-A; these tests mock them (the
aggregation is driven by ``headroom_recorded()``, patched here).
"""

from __future__ import annotations

import importlib.util
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from runledger_api.services import flywheel as fw

APPS = Path(__file__).resolve().parents[2]


def _obs(config: dict[str, Any], quality: float | None, n: int = 50) -> dict[str, Any]:
    return {"config": config, "n": n, "avg_cost_per_req": 0.01, "quality": quality}


BASE = {"model": "gpt-x", "semantic_cache": False, "context_compiler": True, "routing": False}


def _rec(kind: str, proposed_mode: str, quality: float | None, n: int) -> dict[str, Any]:
    return {
        "segment_key": "chat",
        "kind": kind,
        "current_config": {**BASE, "headroom": "off"},
        "proposed_config": {**BASE, "headroom": proposed_mode},
        "proposed_quality": quality,
        "current_quality": 0.9,
        "sample_size": n,
        "confidence": "high",
        "rationale": "Cheaper config holds the SLA.",
    }


# ── action space ────────────────────────────────────────────────────────────────


def test_compression_rate_maps_to_headroom() -> None:
    assert fw.effective_action_space(["model", "compression_rate"]) == ["model", "headroom"]
    assert fw.effective_action_space(["headroom", "compression_rate"]) == ["headroom"]
    assert fw.effective_action_space(["model"]) == ["model"]
    assert fw.effective_action_space(None) == []


# ── quality gate (spike threshold: ≥95% of baseline, n ≥ 30) ────────────────────


def test_gate_passes_at_threshold_with_enough_samples() -> None:
    obs = [_obs({**BASE, "headroom": "off"}, 0.80), _obs({**BASE, "headroom": "token"}, 0.78)]
    out = fw.apply_headroom_gate(_rec("switch", "token", 0.78, 40), obs)
    assert out is not None and out["kind"] == "switch"
    check = out["proposed_config"]["_headroom_check"]
    assert check["passed"] is True
    assert check["baseline_quality"] == 0.80
    assert check["quality_ratio"] == pytest.approx(0.975)
    assert "of the uncompressed baseline" in out["rationale"]


def test_gate_drops_below_threshold() -> None:
    obs = [_obs({**BASE, "headroom": "off"}, 0.80)]
    # 0.75 / 0.80 = 93.75% < 95%
    assert fw.apply_headroom_gate(_rec("switch", "token", 0.75, 200), obs) is None


def test_gate_downgrades_undersampled_switch_to_explore() -> None:
    obs = [_obs({**BASE, "headroom": "off"}, 0.80)]
    out = fw.apply_headroom_gate(_rec("switch", "cache", 0.80, 12), obs)
    assert out is not None
    assert out["kind"] == "explore" and out["confidence"] == "low"
    assert out["proposed_config"]["_headroom_check"]["passed"] is False
    assert "n=12" in out["rationale"]


def test_gate_without_baseline_explores_and_refuses_guardrail() -> None:
    out = fw.apply_headroom_gate(_rec("switch", "token", None, 100), [])
    assert out is not None and out["kind"] == "explore"
    assert fw.apply_headroom_gate(_rec("guardrail", "token", None, 100), []) is None


def test_gate_leaves_non_headroom_and_turn_off_alone() -> None:
    same = _rec("switch", "off", 0.5, 1)
    assert fw.apply_headroom_gate(same, []) is same
    off = {**_rec("guardrail", "off", 0.9, 40), "current_config": {**BASE, "headroom": "token"}}
    assert fw.apply_headroom_gate(off, []) is off


def test_gate_mode_change_is_judged_against_uncompressed_baseline() -> None:
    rec = {
        **_rec("switch", "token", 0.70, 60),
        "current_config": {**BASE, "headroom": "cache"},
    }
    obs = [_obs({**BASE, "headroom": "off"}, 0.80), _obs({**BASE, "headroom": "cache"}, 0.79)]
    assert fw.apply_headroom_gate(rec, obs) is None  # 87.5% of the off baseline


# ── apply to the route ──────────────────────────────────────────────────────────


def _route(**cfg: Any) -> SimpleNamespace:
    return SimpleNamespace(
        target_model="gpt-x",
        semantic_cache_enabled=False,
        context_compiler_enabled=False,
        context_compiler_config=cfg or None,
    )


def test_apply_turns_headroom_on_and_keeps_other_settings() -> None:
    route = _route(headroom={"enabled": False, "kompress": True, "min_tokens": 800})
    fw._apply_config_to_route(route, {"headroom": "token", "_headroom_check": {"passed": True}})
    assert route.context_compiler_enabled is True
    assert route.context_compiler_config["headroom"] == {
        "enabled": True,
        "mode": "token",
        "kompress": True,
        "min_tokens": 800,
    }


def test_apply_turns_headroom_off() -> None:
    route = _route(headroom={"enabled": True, "mode": "cache"})
    route.context_compiler_enabled = True
    fw._apply_config_to_route(route, {"headroom": "off"})
    assert route.context_compiler_config["headroom"]["enabled"] is False
    assert route.context_compiler_enabled is True  # other stages keep running


def test_apply_never_reenables_retired_stages() -> None:
    route = _route(stages={"tools": True})
    fw._apply_config_to_route(
        route, {"context_compiler": True, "stages": ["compress", "tool_output", "dedup"]}
    )
    assert route.context_compiler_config["stages"] == {"tools": True, "dedup": True}


# ── aggregation: recorded Headroom mode and its own quality ─────────────────────


def test_observation_quality_rules() -> None:
    hr_q = {("gpt-x", "token"): 0.77, ("gpt-x", "off"): 0.81}
    assert fw._observation_quality("gpt-x", "token", 0.9, hr_q) == 0.77
    assert fw._observation_quality("gpt-x", "off", 0.9, hr_q) == 0.81
    assert fw._observation_quality("gpt-x", "cache", 0.9, hr_q) is None
    assert fw._observation_quality("gpt-x", "off", 0.9, {}) == 0.9


async def test_aggregate_adds_headroom_dimension() -> None:
    groups = [
        SimpleNamespace(
            seg="chat", fp=dict(BASE), model="gpt-x", hr="off", n=40, in_tok=4000, out_tok=400
        ),
        SimpleNamespace(
            seg="chat", fp=dict(BASE), model="gpt-x", hr="token", n=35, in_tok=2500, out_tok=400
        ),
    ]
    result = MagicMock()
    result.all.return_value = groups
    db = AsyncMock()
    db.execute = AsyncMock(return_value=result)
    settings = SimpleNamespace(
        lookback_days=30, segment_by="alias", quality_metric={"type": "outcome_success"}
    )
    with (
        patch.object(fw, "headroom_recorded", return_value=True),
        patch.object(fw, "_provider_by_model", AsyncMock(return_value={})),
        patch.object(fw, "_quality_by_model", AsyncMock(return_value={"gpt-x": 0.9})),
        patch.object(
            fw,
            "_quality_by_model_headroom",
            AsyncMock(return_value={("gpt-x", "off"): 0.82, ("gpt-x", "token"): 0.8}),
        ),
    ):
        segments = await fw._aggregate(db, uuid.uuid4(), settings)
    sql = str(db.execute.await_args.args[0])
    assert "headroom_status = 'applied'" in sql
    (seg,) = segments
    by_mode = {o["config"]["headroom"]: o for o in seg["observations"]}
    assert by_mode["off"]["quality"] == 0.82
    assert by_mode["token"]["quality"] == 0.8
    assert by_mode["token"]["avg_cost_per_req"] < by_mode["off"]["avg_cost_per_req"]


async def test_aggregate_before_columns_exist_marks_everything_off() -> None:
    groups = [
        SimpleNamespace(
            seg="chat", fp=dict(BASE), model="gpt-x", hr="off", n=5, in_tok=1, out_tok=1
        )
    ]
    result = MagicMock()
    result.all.return_value = groups
    db = AsyncMock()
    db.execute = AsyncMock(return_value=result)
    settings = SimpleNamespace(lookback_days=30, segment_by="alias", quality_metric={})
    with (
        patch.object(fw, "headroom_recorded", return_value=False),
        patch.object(fw, "_provider_by_model", AsyncMock(return_value={})),
        patch.object(fw, "_quality_by_model", AsyncMock(return_value={})),
    ):
        segments = await fw._aggregate(db, uuid.uuid4(), settings)
    assert "headroom_status" not in str(db.execute.await_args.args[0])
    assert segments[0]["observations"][0]["config"]["headroom"] == "off"


# ── analyzer service honours the dimension ──────────────────────────────────────


def _load_flywheel_svc(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", "t")
    spec = importlib.util.spec_from_file_location(
        "svc_flywheel_hr", APPS / "flywheel-svc" / "app.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    return module


def test_analyzer_proposes_headroom_only_when_permitted(monkeypatch: pytest.MonkeyPatch) -> None:
    svc = _load_flywheel_svc(monkeypatch)
    seg = svc.Segment(
        segment_key="chat",
        observations=[
            svc.Observation(
                config={**BASE, "headroom": "off"}, n=100, avg_cost_per_req=0.010, quality=0.85
            ),
            svc.Observation(
                config={**BASE, "headroom": "token"}, n=60, avg_cost_per_req=0.007, quality=0.84
            ),
        ],
    )
    allowed = svc.AnalyzeRequest(segments=[seg], min_quality=0.8, action_space=["headroom"])
    rec = svc._analyze_segment(seg, allowed)
    assert rec is not None and rec.kind == "switch"
    assert rec.proposed_config["headroom"] == "token"
    denied = svc.AnalyzeRequest(segments=[seg], min_quality=0.8, action_space=["model"])
    assert svc._analyze_segment(seg, denied) is None


async def test_settings_reject_unknown_action(authed_client: Any) -> None:
    settings_row = SimpleNamespace(action_space=["model"])
    with patch.object(fw, "get_settings", AsyncMock(return_value=settings_row)):
        resp = await authed_client.put(
            "/gateway/flywheel/settings", json={"action_space": ["model", "teleport"]}
        )
    assert resp.status_code == 422
    assert "teleport" in resp.text
