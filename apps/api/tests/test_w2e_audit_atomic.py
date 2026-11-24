"""Audit events are written in the same transaction as the change (review S-02).

A router that commits its change and only then emits the audit event can lose the
event (or record an event for a change that rolled back). This guard walks every
router and service function and fails when an audit call comes after a commit in
the same function, outside the reviewed exceptions below.
"""

from __future__ import annotations

import ast
import pathlib

PKG = pathlib.Path(__file__).resolve().parents[1] / "runledger_api"

# Reviewed: the audit call and the earlier commit sit on different code paths, or the
# audit belongs to a second, separately committed change.
ALLOWED = {
    # try: …audit; commit / except: …audit; commit — separate branches.
    ("routers/budgets.py", "test_notification"),
    # upsert branch commits and returns before the insert branch audits.
    ("routers/agents.py", "store_memory"),
    # recommendations commit first; auto-apply + its audit commit together afterwards.
    ("services/flywheel.py", "run_analysis"),
}


def _call_name(node: ast.Call) -> str | None:
    func = node.func
    if isinstance(func, ast.Attribute):
        return func.attr
    if isinstance(func, ast.Name):
        return func.id
    return None


def _violations() -> list[str]:
    found: list[str] = []
    for path in sorted(
        [*PKG.joinpath("routers").rglob("*.py"), *PKG.joinpath("services").rglob("*.py")]
    ):
        rel = path.relative_to(PKG).as_posix()
        tree = ast.parse(path.read_text(encoding="utf8"))
        for fn in ast.walk(tree):
            if not isinstance(fn, ast.AsyncFunctionDef | ast.FunctionDef):
                continue
            commits: list[int] = []
            audits: list[int] = []
            for node in ast.walk(fn):
                if isinstance(node, ast.Call):
                    name = _call_name(node)
                    if name == "commit":
                        commits.append(node.lineno)
                    elif name and "audit" in name.lower() and not name.startswith("_resolve"):
                        audits.append(node.lineno)
            late = [line for line in audits if any(c < line for c in commits)]
            if late and (rel, fn.name) not in ALLOWED:
                found.append(f"{rel}:{fn.name} audit at {late} after commit at {commits}")
    return found


def test_no_audit_event_is_emitted_after_its_change_commits():
    assert _violations() == []


async def test_guardrail_delete_audits_before_commit(monkeypatch):
    """Behavioural check on one converted router: the event joins the open transaction."""
    import uuid
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock

    from runledger_api.routers import guardrails as gr

    order: list[str] = []
    rule = SimpleNamespace(id=uuid.uuid4(), name="pii", workspace_id=uuid.uuid4())
    db = AsyncMock()
    result = MagicMock()
    result.scalar_one_or_none.return_value = rule
    db.execute = AsyncMock(return_value=result)
    db.delete = AsyncMock(side_effect=lambda *_: order.append("delete"))
    db.flush = AsyncMock(side_effect=lambda *_: order.append("flush"))
    db.commit = AsyncMock(side_effect=lambda *_: order.append("commit"))

    async def fake_emit(*_a, **_k):
        order.append("audit")

    monkeypatch.setattr(gr, "emit_audit_event", fake_emit)
    workspace = SimpleNamespace(id=rule.workspace_id)
    await gr.delete_guardrail(rule.id, (workspace, None), db)
    assert order.index("audit") < order.index("commit")
    assert order.count("commit") == 1
