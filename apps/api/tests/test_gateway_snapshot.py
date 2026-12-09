"""Gateway rule snapshot (W5-A): invalidation contract, signing, markers, schema.

The enumeration tests here are the guard against a missed hook: every snapshot section
has a source, every source's audit actions are ones the code really emits, and every
module that writes a source model emits one of them (or is listed below with the reason
it doesn't need to). DB-backed behaviour (publish, versions, hook latency) is covered by
``tests/e2e/test_gateway_snapshot.py`` (inproc) and ``tests/golden``.
"""

from __future__ import annotations

import json
import re
import uuid
from pathlib import Path
from typing import Any

import pytest
from runledger_api.models.audit import AuditEvent
from runledger_api.models.gateway import GatewayRoute
from runledger_api.schemas.gateway_snapshot import (
    GatewayRuleSnapshotBody,
    render_json_schema,
)
from runledger_api.services import gateway_snapshot as gs
from sqlalchemy.orm import Session

API_ROOT = Path(__file__).resolve().parents[1] / "runledger_api"
REPO_ROOT = Path(__file__).resolve().parents[3]
SCHEMA_FILE = REPO_ROOT / "docs" / "gateway" / "rule-snapshot.schema.json"

# Modules that write a snapshot model without emitting a snapshot audit action, and why
# that is safe. Adding a writer means adding an audit call (preferred) or a line here.
UNAUDITED_WRITERS: dict[tuple[str, str], str] = {
    ("routers/auth.py", "Workspace"): "sign-up creates an empty workspace; the reconciler "
    "publishes any workspace that has no snapshot yet",
    (
        "services/sessions.py",
        "ApiKey",
    ): "dashboard session keys (is_session) are not in the snapshot",
    ("workers/retention.py", "ApiKey"): "purges expired session keys only",
    ("services/security.py", "WorkspaceSecuritySettings"): "get_or_create writes the defaults, "
    "which equal the snapshot's no-row defaults",
    ("workers/budget_overrides.py", "BudgetOverride"): "lifecycle moves are queued with "
    "queue_workspaces() and flushed by the task",
    ("routers/providers.py", "Budget"): "reads provider-profile budget counts only",
    ("services/pricing_import.py", "ProviderPricing"): "its callers in routers/providers.py "
    "audit pricing.imported / pricing.synced",
    ("services/gateway_engine.py", "ApiKey"): "stamps last_used_at only (not in the snapshot)",
    ("services/guardrails.py", "PartnerGuardrail"): "counts partner calls (total_calls, not in "
    "the snapshot)",
}


def _sources() -> list[Path]:
    return [p for p in API_ROOT.rglob("*.py") if "models" not in p.relative_to(API_ROOT).parts]


def _matches(action: str, pattern: str) -> bool:
    return action.startswith(pattern) if pattern.endswith((".", "_")) else action == pattern


def _literal_actions(text: str) -> set[str]:
    return set(re.findall(r'"([a-z_]+(?:\.[a-z_]+)+)"', text))


# ── The invalidation contract ─────────────────────────────────────────────────


def test_every_snapshot_section_has_a_source() -> None:
    sections = {
        (field.alias or name) for name, field in GatewayRuleSnapshotBody.model_fields.items()
    } - gs.DERIVED_SECTIONS
    covered = {source.section for source in gs.SNAPSHOT_SOURCES}
    assert sections - covered == set(), "a snapshot section has no invalidation source"
    assert covered - sections == set(), "a source names a section the body doesn't have"


def test_every_source_action_is_emitted_somewhere() -> None:
    emitted: set[str] = set()
    for path in _sources():
        emitted |= _literal_actions(path.read_text(encoding="utf-8"))
    for source in gs.SNAPSHOT_SOURCES:
        for pattern in source.actions:
            assert any(_matches(a, pattern) for a in emitted), (
                f"{source.section}: no audit call emits '{pattern}' — the hook would never fire"
            )


def test_every_writer_of_a_snapshot_model_is_audited() -> None:
    """Static scan: construction, Core insert/update/delete of each source model."""
    missing: list[str] = []
    for source in gs.SNAPSHOT_SOURCES:
        for model in source.models:
            name = model.__name__
            writes = re.compile(rf"(?<![\w.]){name}\((?!\))|(?:insert|update|delete)\(\s*{name}\b")
            for path in _sources():
                text = path.read_text(encoding="utf-8")
                if not writes.search(text):
                    continue
                rel = path.relative_to(API_ROOT).as_posix()
                if rel == "services/gateway_snapshot.py":
                    continue
                audited = any(gs.is_snapshot_action(action) for action in _literal_actions(text))
                if not audited and (rel, name) not in UNAUDITED_WRITERS:
                    missing.append(f"{rel} writes {name} without a snapshot audit action")
    assert missing == []


def test_unaudited_writer_allowlist_is_not_stale() -> None:
    for rel, name in UNAUDITED_WRITERS:
        text = (API_ROOT / rel).read_text(encoding="utf-8")
        assert name in text, f"{rel} no longer mentions {name}; drop it from the allowlist"


@pytest.mark.parametrize(
    ("action", "expected"),
    [
        ("gateway_route.created", True),
        ("gateway_route.auto_disabled", True),
        ("gateway_policy.promoted", True),
        ("budget.updated", True),
        ("budget_tier.assigned", True),
        ("budget_override.created", True),
        ("ip_acl.deleted", True),
        ("guardrail.partner_created", True),
        ("guardrail.feedback", False),
        ("security.settings_updated", True),
        ("api_key.revoked", True),
        ("auto_tag_rule.updated", True),
        ("agent.retired", True),
        ("tool_registry.upserted", True),
        ("response_cache.updated", True),
        ("flywheel.recommendation_applied", True),
        ("flywheel.run", False),
        ("workspace.status_changed", True),
        ("workspace.member.added", False),
        ("billing.period.closed", False),
        ("gateway_snapshot.rebuilt", False),
        ("approval.approved", False),
        (None, False),
    ],
)
def test_is_snapshot_action(action: str | None, expected: bool) -> None:
    assert gs.is_snapshot_action(action) is expected


# ── Session hooks ─────────────────────────────────────────────────────────────


def test_audit_event_marks_workspace_and_publishes_after_commit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scheduled: list[dict[str, str]] = []
    monkeypatch.setattr(gs, "schedule_publish", lambda dirty, **_: scheduled.append(dirty))
    monkeypatch.setattr(gs, "_publish_on_commit", True)
    ws = uuid.uuid4()
    session = Session()
    session.add(AuditEvent(workspace_id=ws, action="gateway_route.updated"))
    session.add(AuditEvent(workspace_id=uuid.uuid4(), action="billing.period.closed"))
    session.add(AuditEvent(workspace_id=None, tenant_id=None, action="ip_acl.created"))
    gs._before_flush(session, None, None)
    gs._after_commit(session)
    assert scheduled == [{f"ws:{ws}": "gateway_route.updated", "global": "ip_acl.created"}]
    # Nothing is left behind for the next transaction.
    gs._after_commit(session)
    assert len(scheduled) == 1


def test_rollback_discards_marks(monkeypatch: pytest.MonkeyPatch) -> None:
    scheduled: list[dict[str, str]] = []
    monkeypatch.setattr(gs, "schedule_publish", lambda dirty, **_: scheduled.append(dirty))
    monkeypatch.setattr(gs, "_publish_on_commit", True)
    session = Session()
    session.add(AuditEvent(workspace_id=uuid.uuid4(), action="budget.created"))
    gs._before_flush(session, None, None)
    gs._after_rollback(session)
    gs._after_commit(session)
    assert scheduled == []


def test_unaudited_orm_write_is_still_published(monkeypatch: pytest.MonkeyPatch) -> None:
    scheduled: list[dict[str, str]] = []
    warnings: list[Any] = []
    monkeypatch.setattr(gs, "schedule_publish", lambda dirty, **_: scheduled.append(dirty))
    monkeypatch.setattr(gs, "_publish_on_commit", True)
    monkeypatch.setattr(gs.log, "warning", lambda *a, **k: warnings.append((a, k)))
    ws = uuid.uuid4()
    session = Session()
    session.add(GatewayRoute(workspace_id=ws, alias="chat", provider="openai", target_model="m"))
    gs._before_flush(session, None, None)
    gs._after_commit(session)
    assert scheduled == [{f"ws:{ws}": "orm:GatewayRoute"}]
    assert warnings and warnings[0][0][0] == "gateway_snapshot_unaudited_change"


def test_worker_process_queues_instead_of_publishing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gs, "_publish_on_commit", False)
    monkeypatch.setattr(gs, "_worker_pending", {})
    ws = uuid.uuid4()
    session = Session()
    session.add(AuditEvent(workspace_id=ws, action="gateway_route.auto_disabled"))
    gs._before_flush(session, None, None)
    gs._after_commit(session)
    assert gs._worker_pending == {f"ws:{ws}": "gateway_route.auto_disabled"}
    gs.queue_workspaces([ws], trigger="budget_override.lifecycle")
    assert gs._worker_pending[f"ws:{ws}"] == "budget_override.lifecycle"


# ── Canonical form and signature ──────────────────────────────────────────────


def test_canonical_json_is_order_independent() -> None:
    a = gs.canonical_json({"b": 1, "a": {"y": [1, 2], "x": "é"}})
    b = gs.canonical_json({"a": {"x": "é", "y": [1, 2]}, "b": 1})
    assert a == b == '{"a":{"x":"é","y":[1,2]},"b":1}'


def test_signature_round_trip_and_tamper_detection() -> None:
    body = gs.canonical_json({"schema": "runledger.gateway.rule_snapshot", "routes": []})
    envelope = {
        "workspace_id": str(uuid.uuid4()),
        "version": 7,
        "built_at": "2026-12-08T10:00:00+00:00",
        "body": body,
    }
    envelope["signature"] = gs.sign(
        envelope["workspace_id"], 7, envelope["built_at"], envelope["body"]
    )
    assert gs.verify(envelope)
    assert gs.verify({**envelope, "version": "7"})  # Redis hands strings back
    assert not gs.verify({**envelope, "version": 8})
    assert not gs.verify({**envelope, "body": body.replace("[]", "[1]")})
    assert not gs.verify({**envelope, "workspace_id": str(uuid.uuid4())})
    assert not gs.verify({k: v for k, v in envelope.items() if k != "signature"})


def test_signature_uses_the_gateway_event_signing_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """Same key gateway-rs signs runtime events with (RUNLEDGER_GATEWAY_EVENT_SIGNING_SECRET
    = INGEST_SIGNING_SECRET, else ADMIN_SECRET): no new secret."""
    import hashlib
    import hmac

    from runledger_api.core.config import settings

    monkeypatch.setattr(settings, "ingest_signing_secret", "k-test")
    expected = hmac.new(b"k-test", b"ws.3.t.{}", hashlib.sha256).hexdigest()
    assert gs.sign("ws", 3, "t", "{}") == expected


# ── Fallback markers ──────────────────────────────────────────────────────────


def _empty_body() -> dict[str, Any]:
    return {
        "cache_profile": {"is_enabled": False},
        "tool_policies": [],
        "ip_acl": [],
        "budgets": [],
        "access_groups": [],
        "guardrails": {"rules": [], "partner": []},
        "routing_policies": [],
        "routing_groups": [],
        "routes": [],
        "agents": [],
    }


def _route(alias: str, **extra: Any) -> dict[str, Any]:
    return {
        "route_id": str(uuid.uuid4()),
        "alias": alias,
        "region": None,
        "semantic_cache_enabled": False,
        "context_compiler_enabled": False,
        "intelligent_routing_enabled": False,
        "daily_cost_limit_usd": None,
        "monthly_cost_limit_usd": None,
        **extra,
    }


def test_markers_for_a_plain_workspace_are_only_the_static_request_ones() -> None:
    reasons = {m["reason"] for m in gs._markers(_empty_body())}
    assert reasons == {
        "prompt_ref",
        "oidc_bearer",
        "unknown_api_key",
        "runaway_hold_lookup",
        "context_compiler",
        "semantic_cache",
        "intelligent_routing",
    }
    assert {m["scope"] for m in gs._markers(_empty_body())} == {"request"}


def test_markers_flag_everything_rust_cannot_decide() -> None:
    body = _empty_body()
    body["cache_profile"]["is_enabled"] = True
    body["tool_policies"] = [{"scope_type": "access_group"}]
    body["guardrails"]["rules"] = [
        {"guardrail_id": "g-custom", "evaluable": False, "mode": "pre_call"},
        {"guardrail_id": "g-post", "evaluable": False, "mode": "post_call"},
        {"guardrail_id": "g-filter", "evaluable": True, "mode": "both"},
    ]
    body["guardrails"]["partner"] = [{"partner_guardrail_id": "p1", "provider": "lakera"}]
    body["routing_policies"] = [{"alias": "chat", "policy_type": "canary"}]
    body["routing_groups"] = [{"alias": "grp", "strategy_type": "round_robin"}]
    body["routes"] = [
        _route("geo", region="eu"),
        _route("geo", region="us"),
        _route("solo", region="eu"),
        _route("smart", semantic_cache_enabled=True, monthly_cost_limit_usd="5"),
    ]
    body["agents"] = [
        {"agent_id": "a1", "budget_envelope_usd": "10"},
        {"agent_id": "a2", "budget_envelope_usd": None},
    ]
    got = {(m["scope"], m["ref"], m["reason"]) for m in gs._markers(body)}
    smart = body["routes"][3]["route_id"]
    assert ("request", None, "exact_cache_lookup") not in got  # Rust reads the mirror
    assert ("request", None, "tool_policies") in got
    assert ("request", None, "end_user_principal") in got
    assert ("guardrail", "g-custom", "custom_guardrail_logic") in got
    assert not any(ref in ("g-post", "g-filter") for _, ref, _ in got)
    assert ("guardrail", "p1", "partner_guardrail") in got
    assert ("alias", "chat", "routing_policy") in got
    assert ("alias", "grp", "routing_group_strategy") in got
    assert ("alias", "geo", "region_latency_ranking") in got
    assert ("alias", "solo", "region_latency_ranking") not in got
    assert ("route", smart, "semantic_cache") in got
    assert ("route", smart, "route_cost_cap") in got
    assert ("agent", "a1", "agent_envelope") in got
    assert ("agent", "a2", "agent_envelope") not in got


# ── Schema ────────────────────────────────────────────────────────────────────


def test_published_json_schema_is_current() -> None:
    """docs/gateway/rule-snapshot.schema.json is generated from the typed model:
    ``uv run python -m runledger_api.schemas.gateway_snapshot > docs/gateway/rule-snapshot.schema.json``"""
    assert SCHEMA_FILE.read_text(encoding="utf-8").replace("\r\n", "\n") == render_json_schema()


def test_schema_lists_every_section() -> None:
    schema = json.loads(render_json_schema())
    assert set(schema["required"]) >= {
        "workspace",
        "api_keys",
        "ip_acl",
        "routes",
        "guardrails",
        "requires_python",
    }
    assert "GatewayRuleSnapshotEnvelope" in schema["$defs"]


# ── Orphans (workspaces removed by a path no hook saw) ───────────────────────


class _ScanRedis:
    def __init__(self, keys: list[str]) -> None:
        self.keys = keys

    async def scan_iter(self, match: str, count: int) -> Any:
        prefix = match.rstrip("*")
        for key in self.keys:
            if key.startswith(prefix):
                yield key.encode()


async def test_orphan_sweep_finds_snapshots_of_missing_workspaces() -> None:
    alive, gone = uuid.uuid4(), uuid.uuid4()
    redis = _ScanRedis(
        [
            gs.redis_key(alive),
            gs._key_set(alive),
            gs.redis_key(gone),
            gs._key_set(gone),
            gs.KEY_INDEX,
            gs.INVALIDATE_CHANNEL,
            f"{gs.REDIS_PREFIX}reconcile-lock",
        ]
    )
    assert await gs.orphaned_workspaces(redis, {alive}) == {gone}
