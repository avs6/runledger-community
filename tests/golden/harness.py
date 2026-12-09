"""
Golden decision-test harness (W5-A).

A case is ``request + snapshot + counter state → decision, status, headers and the
X-RunLedger-Decision trace``. The harness turns one case into a real workspace (the
snapshot fixture is materialized as rows of a throwaway tenant, then the real snapshot
is built and published exactly as production does), sets the counter state in Redis,
asks an **engine** to decide, normalizes the answer and compares it to the case.

Engines (README.md has the full contract):

* ``python``: the Python preflight, run in process over ASGI
  (``POST /gateway/runtime/internal/preflight``), with the client address resolved by
  ``services/security.get_client_ip`` under the case's trusted proxies.
* ``cmd:<command>``: any program that speaks the JSON contract on stdin/stdout. W5-B
  points this at the Rust decision engine (``cmd:target/release/golden-engine``); it
  receives the signed snapshot envelope and the Redis URL, never the database.
"""

from __future__ import annotations

import json
import re
import shlex
import subprocess
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

CASES_DIR = Path(__file__).resolve().parent / "cases"
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
# Response headers that are part of a decision (compared when a case names them).
DECISION_HEADERS = ("x-", "retry-after")


# ── Cases ────────────────────────────────────────────────────────────────────


@dataclass
class Case:
    id: str
    description: str
    snapshot: dict[str, Any]
    request: dict[str, Any]
    expect: dict[str, Any]
    counters: dict[str, Any] = field(default_factory=dict)
    source: str = ""


def load_cases() -> list[Case]:
    cases: list[Case] = []
    seen: set[str] = set()
    for path in sorted(CASES_DIR.glob("*.json")):
        for raw in json.loads(path.read_text(encoding="utf-8"))["cases"]:
            case = Case(
                id=raw["id"],
                description=raw.get("description", ""),
                snapshot=raw.get("snapshot", {}),
                request=raw["request"],
                expect=raw["expect"],
                counters=raw.get("counters", {}),
                source=path.name,
            )
            if case.id in seen:
                raise ValueError(f"duplicate golden case id {case.id}")
            seen.add(case.id)
            cases.append(case)
    return cases


# ── Materialize a case ───────────────────────────────────────────────────────


@dataclass
class World:
    """One materialized case: the workspace, its ids by ref, and the raw API keys."""

    workspace_id: uuid.UUID
    tenant_id: uuid.UUID
    refs: dict[str, uuid.UUID] = field(default_factory=dict)
    raw_keys: dict[str, str] = field(default_factory=dict)
    envelope: dict[str, Any] | None = None

    def ref_of(self, value: str) -> str:
        names = {str(v): k for k, v in self.refs.items()}
        names[str(self.workspace_id)] = "$workspace"
        return names.get(value, value)

    def symbolize(self, value: Any) -> Any:
        """Replace every known UUID in ``value`` with its case ref."""
        if isinstance(value, str):
            return UUID_RE.sub(lambda m: self.ref_of(m.group(0)), value)
        if isinstance(value, list):
            return [self.symbolize(v) for v in value]
        if isinstance(value, dict):
            return {self.symbolize(k): self.symbolize(v) for k, v in value.items()}
        return value


def _resolve(world: World, row: dict[str, Any], ref_fields: dict[str, str]) -> dict[str, Any]:
    out = {k: v for k, v in row.items() if k != "ref" and k not in ref_fields}
    for key, column in ref_fields.items():
        if row.get(key) is not None:
            out[column] = world.refs[row[key]]
    return out


async def materialize(db: Any, case: Case) -> World:
    """Write the case's snapshot fixture as rows of a fresh tenant and workspace."""
    from runledger_api.models.access_groups import AccessGroup, AccessGroupMember
    from runledger_api.models.agents import Agent
    from runledger_api.models.budget_tiers import BudgetTier
    from runledger_api.models.budgets import Budget
    from runledger_api.models.cache_config import ResponseCacheConfig
    from runledger_api.models.gateway import GatewayRoute, GatewayRoutingGroup, RoutingPolicy
    from runledger_api.models.guardrails import GuardrailRule, PartnerGuardrail
    from runledger_api.models.security import IpAclRule, WorkspaceSecuritySettings
    from runledger_api.models.tags import AutoTaggingRule
    from runledger_api.models.tenant import ApiKey, EnvironmentEnum, Tenant, User, Workspace
    from runledger_api.models.tool_policies import ToolPolicy
    from runledger_api.services.auth import generate_api_key

    fx = case.snapshot
    suffix = uuid.uuid4().hex[:10]
    tenant = Tenant(slug=f"golden-{suffix}", name=f"golden {case.id}")
    db.add(tenant)
    await db.flush()
    workspace = Workspace(tenant_id=tenant.id, name=f"golden-{suffix}", **fx.get("workspace", {}))
    db.add(workspace)
    await db.flush()
    world = World(workspace_id=workspace.id, tenant_id=tenant.id)
    ws = {"workspace_id": workspace.id}

    def add(ref: str | None, obj: Any) -> Any:
        db.add(obj)
        if ref:
            world.refs[ref] = obj.id
        return obj

    for row in fx.get("users", []):
        user = User(
            id=uuid.uuid4(),
            email=f"{row['ref']}-{suffix}@golden.test",
            full_name=row["ref"],
            password_hash="!",
        )
        add(row["ref"], user)
    for row in fx.get("budget_tiers", []):
        add(row.get("ref"), BudgetTier(id=uuid.uuid4(), **ws, **_resolve(world, row, {})))
    await db.flush()
    for row in fx.get("api_keys", []):
        raw, key_hash, prefix = generate_api_key(EnvironmentEnum.dev)
        values = _resolve(world, row, {"budget_tier": "budget_tier_id", "user": "user_id"})
        values.setdefault("scopes", ["gateway"])
        values.setdefault("name", row["ref"])
        add(
            row["ref"],
            ApiKey(id=uuid.uuid4(), **ws, key_hash=key_hash, key_prefix=prefix, **values),
        )
        world.raw_keys[row["ref"]] = raw
    for row in fx.get("access_groups", []):
        members = row.get("members", [])
        values = _resolve(world, {k: v for k, v in row.items() if k != "members"}, {})
        group = add(row["ref"], AccessGroup(id=uuid.uuid4(), **ws, **values))
        for member in members:
            db.add(AccessGroupMember(group_id=group.id, user_id=world.refs[member]))
    for row in fx.get("routing_groups", []):
        add(row.get("ref"), GatewayRoutingGroup(id=uuid.uuid4(), **ws, **_resolve(world, row, {})))
    await db.flush()
    for row in fx.get("routes", []):
        values = _resolve(world, row, {"routing_group": "routing_group_id"})
        if values.pop("cooldown", False):
            values["cooldown_until"] = datetime.now(UTC) + timedelta(minutes=10)
        add(row.get("ref"), GatewayRoute(id=uuid.uuid4(), **ws, **values))
    for row in fx.get("routing_policies", []):
        add(row.get("ref"), RoutingPolicy(id=uuid.uuid4(), **ws, **_resolve(world, row, {})))
    for row in fx.get("ip_acl", []):
        values = _resolve(world, row, {"api_key": "api_key_id", "access_group": "access_group_id"})
        add(row.get("ref"), IpAclRule(id=uuid.uuid4(), **ws, **values))
    for row in fx.get("budgets", []):
        values = _resolve(world, row, {"api_key": "api_key_id"})
        if "scope" in values:  # scope_id names a case ref (an API key, a user...)
            values["scope_id"] = str(world.refs[values.pop("scope")])
        values["limit_usd"] = Decimal(str(values["limit_usd"]))
        add(row.get("ref"), Budget(id=uuid.uuid4(), **ws, **values))
    for row in fx.get("guardrails", []):
        add(row.get("ref"), GuardrailRule(id=uuid.uuid4(), **ws, **_resolve(world, row, {})))
    for row in fx.get("partner_guardrails", []):
        add(row.get("ref"), PartnerGuardrail(id=uuid.uuid4(), **ws, **_resolve(world, row, {})))
    for row in fx.get("agents", []):
        values = _resolve(world, row, {})
        if values.get("budget_envelope") is not None:
            values["budget_envelope"] = Decimal(str(values["budget_envelope"]))
        add(row.get("ref"), Agent(id=uuid.uuid4(), **ws, **values))
    for row in fx.get("tool_policies", []):
        add(row.get("ref"), ToolPolicy(id=uuid.uuid4(), **ws, **_resolve(world, row, {})))
    for row in fx.get("auto_tag_rules", []):
        add(row.get("ref"), AutoTaggingRule(id=uuid.uuid4(), **ws, **_resolve(world, row, {})))
    # Every case states its cache profile; the default is off so the exact cache never
    # turns a decision into a cache lookup unless the case asks for one.
    cache = fx.get("cache_profile", {"name": "golden", "is_enabled": False})
    db.add(ResponseCacheConfig(id=uuid.uuid4(), **ws, **cache))
    if "required_metadata" in fx:
        db.add(
            WorkspaceSecuritySettings(
                **ws,
                required_metadata_fields=fx["required_metadata"]["fields"],
                required_metadata_mode=fx["required_metadata"]["mode"],
            )
        )
    await db.commit()
    return world


async def apply_counters(db: Any, redis: Any, world: World, counters: dict[str, Any]) -> None:
    """Set the per-request state a decision reads (Redis / Postgres), through the same
    functions the API uses, so a second engine sees exactly what Python saw.

    ``budget_spend``: {budget_ref: usd}; ``tier_rpm_used`` / ``tier_tpm_used``:
    {key_ref: n}; ``route_rpm_used``: {route_ref: {"subject": "key:<ref>" | "user:<id>",
    "count": n, "limit": n}}; ``runaway_holds``: [{"subject_type", "subject_id"}];
    ``cache_entries``: [{"body": <request body>, "model", "response", "prompt_tokens",
    "completion_tokens"}], stored with ``store_cache`` (Postgres and the Redis mirror)
    under the key the request body makes."""
    from runledger_api.models.budgets import Budget, RunawayHold
    from runledger_api.services.budget_tier_enforcement import _take
    from runledger_api.services.budgets import _holds_cache_key, set_budget_spend
    from runledger_api.services.gateway_controls import check_per_user_rpm

    for ref, usd in counters.get("budget_spend", {}).items():
        budget = await db.get(Budget, world.refs[ref])
        await set_budget_spend(db, redis, budget.id, budget.period_type, Decimal(str(usd)), 1)
    for ref, n in counters.get("tier_rpm_used", {}).items():
        for _ in range(int(n)):
            await _take(redis, f"rl:tier:rpm:{world.refs[ref]}", 10**9, 1)
    for ref, n in counters.get("tier_tpm_used", {}).items():
        await _take(redis, f"rl:tier:tpm:{world.refs[ref]}", 10**12, int(n))
    for ref, spec in counters.get("route_rpm_used", {}).items():
        subject = re.sub(r"key:(\w+)", lambda m: f"key:{world.refs[m.group(1)]}", spec["subject"])
        for _ in range(int(spec["count"])):
            await check_per_user_rpm(
                redis,
                world.workspace_id,
                subject,
                world.refs[ref],
                int(spec["limit"]),
                consume=True,
            )
    for spec in counters.get("cache_entries", []):
        from runledger_api.routers.gateway_runtime import _cache_params
        from runledger_api.schemas.gateway import GatewayCompletionRequest
        from runledger_api.services.gateway import make_cache_key, store_cache

        req_body = GatewayCompletionRequest(**spec["body"])
        await store_cache(
            db,
            world.workspace_id,
            make_cache_key(req_body.model, spec["body"]["messages"], _cache_params(req_body)),
            spec["model"],
            spec["response"],
            spec.get("prompt_tokens"),
            spec.get("completion_tokens"),
            scope_model=req_body.model,
        )
    holds = counters.get("runaway_holds", [])
    for hold in holds:
        db.add(
            RunawayHold(
                workspace_id=world.workspace_id,
                subject_type=hold["subject_type"],
                subject_id=hold["subject_id"],
                reason="golden",
                details={},
                expires_at=datetime.now(UTC) + timedelta(minutes=30),
            )
        )
    await db.commit()
    await redis.delete(_holds_cache_key(world.workspace_id))


# ── Engines ──────────────────────────────────────────────────────────────────


def _decision_headers(headers: Any) -> dict[str, str]:
    return {
        k.lower(): v
        for k, v in dict(headers).items()
        if k.lower().startswith(DECISION_HEADERS)
        and k.lower() not in ("x-content-type-options", "x-frame-options", "x-request-id")
        and not k.lower().startswith(("x-ratelimit", "x-xss"))
    }


def normalize_preflight(world: World, status: int, payload: Any, headers: Any) -> dict[str, Any]:
    """The comparable form of a decision: what both engines must agree on."""
    if status != 200:
        detail = payload.get("detail") if isinstance(payload, dict) else payload
        return world.symbolize(
            {
                "outcome": "hold" if status == 202 else "deny",
                "status": status,
                "detail": detail if isinstance(detail, str) else json.dumps(detail, sort_keys=True),
                "headers": _decision_headers(headers),
            }
        )
    trace = payload.get("decision") or {}
    steps = [
        {
            "route": s.get("route_id"),
            "alias": s.get("alias"),
            "trigger": s.get("trigger"),
            "provider": s.get("provider"),
            "target_model": s.get("target_model"),
        }
        for s in payload.get("execution_steps") or []
    ]
    return world.symbolize(
        {
            "outcome": "allow",
            "status": 200,
            "route_alias": payload.get("route_alias"),
            "decision_reason": payload.get("decision_reason"),
            "decision_header": payload.get("decision_header"),
            "cache_hit_kind": payload.get("cache_hit_kind"),
            "cached_response": payload.get("cached_response"),
            "steps": steps,
            "missing_metadata": payload.get("missing_metadata") or [],
            "request_tags": payload.get("request_tags") or [],
            "prepared_messages": payload.get("prepared_messages") or [],
            "effective_tools": payload.get("effective_tools"),
            "buffer_stream": bool(payload.get("buffer_stream")),
            "guardrails_enabled": payload.get("guardrails_enabled"),
            "trace": {
                "route": trace.get("route", {}),
                "budget": trace.get("budget", {}),
                "guardrail": trace.get("guardrail", {}),
                "cache": trace.get("cache", {}),
                "skipped_routes": trace.get("skipped_routes", []),
            },
        }
    )


def engine_request(world: World, case: Case) -> dict[str, Any]:
    """The request half of the engine contract (README.md › Engine contract)."""
    req = case.request
    return {
        "raw_key": world.raw_keys.get(req.get("api_key", ""), req.get("raw_key", "rl-unknown-key")),
        "peer_ip": req.get("peer_ip"),
        "x_forwarded_for": req.get("x_forwarded_for"),
        "end_user_id": req.get("end_user_id"),
        "tags_header": req.get("tags_header"),
        "region_header": req.get("region_header"),
        "body": req["body"],
    }


class PythonEngine:
    """The current Python preflight, in process."""

    name = "python"

    def __init__(self, client: Any, admin_secret: str) -> None:
        self.client = client
        self.headers = {"x-admin-secret": admin_secret}

    async def decide(self, world: World, case: Case) -> dict[str, Any]:
        status, payload, headers = await self.raw(world, case)
        return normalize_preflight(world, status, payload, headers)

    async def raw(self, world: World, case: Case) -> tuple[int, Any, dict[str, str]]:
        """The preflight's answer as served: (status, JSON body, response headers)."""
        from runledger_api.services.security import get_client_ip

        request = engine_request(world, case)
        # The test sets settings.trusted_proxies to the case's list (also in the snapshot).
        client_ip = get_client_ip(request["x_forwarded_for"], request["peer_ip"])
        resp = await self.client.post(
            "/gateway/runtime/internal/preflight",
            headers=self.headers,
            json={
                "raw_key": request["raw_key"],
                "body": request["body"],
                "end_user_id": request["end_user_id"],
                "tags_header": request["tags_header"],
                "region_header": request["region_header"],
                "client_ip": client_ip,
            },
        )
        try:
            payload = resp.json()
        except ValueError:
            payload = resp.text
        return resp.status_code, payload, dict(resp.headers)


class CommandEngine:
    """Any engine that speaks the JSON contract on stdin/stdout (the Rust engine, W5-B)."""

    def __init__(self, command: str, redis_url: str) -> None:
        self.command = command
        self.redis_url = redis_url
        self.name = f"cmd:{command}"

    def _call(self, payload: dict[str, Any]) -> dict[str, Any]:
        proc = subprocess.run(  # noqa: S603 — the operator names the engine binary
            shlex.split(self.command, posix=True),
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"engine exited {proc.returncode}: {proc.stderr[-2000:]}")
        return json.loads(proc.stdout)  # type: ignore[no-any-return]

    async def raw(self, world: World, case: Case, *, dry_run: bool = False) -> dict[str, Any]:
        """The engine's own answer. ``dry_run``: decide without committing the counter
        changes (shadow mode), so the Python preflight can decide the same state next."""
        assert world.envelope is not None
        return self._call(
            {
                "contract": 1,
                "case_id": case.id,
                "snapshot": world.envelope,
                "request": engine_request(world, case),
                "redis_url": self.redis_url,
                "now": datetime.now(UTC).isoformat(),
                "dry_run": dry_run,
            }
        )

    def compare(self, rust: dict[str, Any], python: tuple[int, Any, dict[str, str]]) -> list[str]:
        """The engine's shadow comparator on two full answers (paths that differ)."""
        status, body, headers = python
        out = self._call(
            {
                "contract": 1,
                "mode": "compare",
                "rust": rust,
                "python": {"status": status, "body": body, "headers": headers},
            }
        )
        return list(out.get("mismatches") or [])

    async def decide(self, world: World, case: Case) -> dict[str, Any]:
        return self.normalize(world, await self.raw(world, case))

    def normalize(self, world: World, out: dict[str, Any]) -> dict[str, Any]:
        if out.get("outcome") == "fallback":
            return {"outcome": "fallback", "fallback_reason": out.get("fallback_reason")}
        if out.get("outcome") == "allow":
            return normalize_preflight(world, 200, out, {})
        return normalize_preflight(
            world,
            int(out.get("status", 500)),
            {"detail": out.get("detail")},
            out.get("headers") or {},
        )


# ── Compare ──────────────────────────────────────────────────────────────────

_META_KEYS = {"rust", "snapshot_markers", "snapshot_markers_absent"}


def compare(expected: Any, observed: Any, path: str = "") -> list[str]:
    """Differences between ``expected`` (the case) and ``observed`` (an engine).

    Dicts are compared on the keys the case names (subset); lists and scalars exactly.
    A key ending in ``_contains`` checks a substring of the key without the suffix."""
    problems: list[str] = []
    if isinstance(expected, dict):
        if not isinstance(observed, dict):
            return [f"{path or '.'}: expected an object, got {observed!r}"]
        for key, want in expected.items():
            if not path and key in _META_KEYS:
                continue
            if key.endswith("_contains"):
                base = key[: -len("_contains")]
                got = observed.get(base)
                if not isinstance(got, str) or str(want) not in got:
                    problems.append(f"{path}{base}: {want!r} not in {got!r}")
                continue
            if key not in observed:
                problems.append(f"{path}{key}: missing (observed keys {sorted(observed)})")
                continue
            problems.extend(compare(want, observed[key], f"{path}{key}."))
        return problems
    if isinstance(expected, list):
        if not isinstance(observed, list) or len(expected) != len(observed):
            return [f"{path.rstrip('.')}: expected {expected!r}, got {observed!r}"]
        for i, (want, got) in enumerate(zip(expected, observed, strict=True)):
            problems.extend(compare(want, got, f"{path}{i}."))
        return problems
    if expected != observed:
        problems.append(f"{path.rstrip('.')}: expected {expected!r}, got {observed!r}")
    return problems


def expected_for(engine_name: str, case: Case) -> dict[str, Any]:
    """What ``engine_name`` must answer: Python always decides; another engine must
    fall back where the case says Rust can't decide (``expect.rust``)."""
    rust = case.expect.get("rust", "decide")
    if engine_name != "python" and isinstance(rust, dict) and "fallback" in rust:
        return {"outcome": "fallback", "fallback_reason": rust["fallback"]}
    return case.expect
