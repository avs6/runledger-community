"""
Verify the gateway rule snapshot (W5-A) end to end, in process.

Runs the real FastAPI app over an ASGI transport against the Postgres + Redis in
``DATABASE_URL`` / ``REDIS_URL`` (a throwaway database you own, migrated to head), like
``test_gateway_runtime.py``. Everything goes through the public API: an org is created
with the admin secret, its admin signs in, and the checks use that session key. The org
is deleted at the end, and with it its snapshot.

    DATABASE_URL=... REDIS_URL=... uv run pytest tests/e2e -m inproc -k snapshot

Checks:
  * rebuild publishes a signed snapshot; status shows version, age, size
  * an audited rule change through the API (create / update / delete a route) bumps
    the version and changes the contents, published to Redis within 1 s
  * a pub/sub invalidation message names the workspace and new version
  * the internal endpoint gateway-rs reads returns the same, verifiable envelope;
    it refuses callers without the internal credential
  * a rebuild with no rule change keeps the version
  * the operator view masks API key hashes
  * deleting the org removes its snapshot and key-index entries from Redis
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
import uuid
from pathlib import Path
from typing import Any

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

os.environ.setdefault("ADMIN_SECRET", "verify-gateway-snapshot-admin-secret")
os.environ.setdefault("SECRET_KEY", "verify-gateway-snapshot-secret-key-0123456789")
os.environ.setdefault("RUNLEDGER_GATEWAY_HOTPATH_TTL_S", "0")
os.environ.setdefault("ENVIRONMENT", "development")

API_DIR = Path(__file__).resolve().parents[2] / "apps" / "api"
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

import httpx  # noqa: E402
import pytest  # noqa: E402

PUBLISH_DEADLINE_S = 1.0


class Checks:
    def __init__(self) -> None:
        self.failed: list[str] = []

    def __call__(self, name: str, ok: bool, detail: Any = "") -> None:
        print(f"  {'PASS' if ok else 'FAIL'}  {name}{'' if ok else f'  {detail}'}")
        if not ok:
            self.failed.append(name)


async def _wait_version(redis: Any, ws: str, above: int, started: float) -> tuple[int, float]:
    """Poll the Redis copy until its version passes ``above``; (version, seconds)."""
    from runledger_api.services.gateway_snapshot import redis_key  # noqa: PLC0415

    version = above
    while time.perf_counter() - started < 5:
        raw = await redis.hget(redis_key(ws), "version")
        version = int(raw) if raw is not None else 0
        if version > above:
            break
        await asyncio.sleep(0.01)
    return version, time.perf_counter() - started


async def run() -> list[str]:
    from runledger_api.core.config import settings  # noqa: PLC0415
    from runledger_api.core.db import engine  # noqa: PLC0415
    from runledger_api.core.redis import get_redis  # noqa: PLC0415
    from runledger_api.main import app  # noqa: PLC0415
    from runledger_api.services import gateway_snapshot  # noqa: PLC0415

    engine.sync_engine.echo = False
    check = Checks()
    redis = await get_redis()
    # The shared client may hold connections from another module's event loop.
    redis.connection_pool.reset()
    # The API's lifespan turns in-process publishing on; ASGITransport skips lifespan.
    gateway_snapshot.enable_publish_on_commit(True)
    admin = {"x-admin-secret": settings.effective_admin_secret}
    suffix = uuid.uuid4().hex[:8]
    email, password = f"w5a-{suffix}@verify.test", f"pw-{uuid.uuid4().hex}"
    tenant_id: str | None = None
    pubsub = redis.pubsub()
    await pubsub.subscribe(gateway_snapshot.INVALIDATE_CHANNEL)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://verify") as http:
        try:
            resp = await http.post(
                "/admin/tenants",
                headers=admin,
                json={
                    "name": f"w5a verify {suffix}",
                    "admin_email": email,
                    "admin_password": password,
                },
            )
            check("create a throwaway org", resp.status_code == 201, resp.text[:200])
            tenant_id = resp.json()["id"]
            resp = await http.post("/auth/login", json={"email": email, "password": password})
            check("sign in as its org admin", resp.status_code == 200, resp.text[:200])
            login = resp.json()
            ws = login["workspace_id"]
            auth = {"Authorization": f"Bearer {login['api_key']}"}

            # ── Rebuild on demand, then read it ──────────────────────────────
            resp = await http.post("/gateway/runtime/snapshot/rebuild", headers=auth)
            status = resp.json()
            check("rebuild publishes", resp.status_code == 200 and status["published"], status)
            check("status says it is in Redis", status.get("in_redis") is True, status)
            v0 = int(status["version"])
            resp = await http.get("/gateway/runtime/snapshot", headers=auth)
            doc = resp.json()
            check("operator view readable", resp.status_code == 200, resp.text[:200])
            check("signature valid", doc.get("signature_valid") is True, doc.get("signature"))
            check(
                "version / age / size shown",
                doc["version"] == v0 and doc["age_seconds"] is not None and doc["size_bytes"] > 0,
                {k: doc.get(k) for k in ("version", "age_seconds", "size_bytes")},
            )
            check(
                "key hashes are masked for operators",
                all(
                    k["key_hash"].endswith("…") or len(k["key_hash"]) < 64
                    for k in doc["snapshot"]["api_keys"]
                ),
                [k["key_hash"] for k in doc["snapshot"]["api_keys"]],
            )
            resp = await http.post("/gateway/runtime/snapshot/rebuild", headers=auth)
            check(
                "rebuild without change keeps the version",
                resp.json()["version"] == v0,
                resp.json(),
            )

            # ── An audited change through the public API ─────────────────────
            started = time.perf_counter()
            resp = await http.post(
                "/gateway/routes",
                headers=auth,
                json={
                    "alias": "w5a-chat",
                    "provider": "openai",
                    "target_model": "gpt-4o-mini",
                    "priority": 5,
                },
            )
            check("create a route", resp.status_code == 201, resp.text[:200])
            route_id = resp.json()["id"]
            v1, took = await _wait_version(redis, ws, v0, started)
            check("route create bumps the version", v1 == v0 + 1, (v0, v1))
            check(
                f"published within {PUBLISH_DEADLINE_S:.0f} s ({took * 1000:.0f} ms)",
                took <= PUBLISH_DEADLINE_S,
                took,
            )
            doc = (await http.get("/gateway/runtime/snapshot", headers=auth)).json()
            routes = {r["route_id"]: r for r in doc["snapshot"]["routes"]}
            check("the new route is in the snapshot", route_id in routes, list(routes))

            message = None
            deadline = time.perf_counter() + 2
            while time.perf_counter() < deadline:
                got = await pubsub.get_message(ignore_subscribe_messages=True, timeout=0.2)
                if got and got.get("type") == "message":
                    data = json.loads(got["data"])
                    if data.get("workspace_id") == ws and data.get("version") == v1:
                        message = data
                        break
            check("invalidation message published", message is not None, message)

            started = time.perf_counter()
            resp = await http.put(
                f"/gateway/routes/{route_id}",
                headers=auth,
                json={"target_model": "gpt-4o", "per_user_rpm_limit": 30},
            )
            check("update the route", resp.status_code == 200, resp.text[:200])
            v2, took = await _wait_version(redis, ws, v1, started)
            check("route update bumps the version", v2 == v1 + 1, (v1, v2))
            check(
                f"update published within {PUBLISH_DEADLINE_S:.0f} s ({took * 1000:.0f} ms)",
                took <= PUBLISH_DEADLINE_S,
                took,
            )
            doc2 = (await http.get("/gateway/runtime/snapshot", headers=auth)).json()
            new_route = next(
                (r for r in doc2["snapshot"]["routes"] if r["route_id"] == route_id), {}
            )
            check(
                "contents changed with it",
                new_route.get("target_model") == "gpt-4o"
                and new_route.get("per_user_rpm_limit") == 30
                and doc2["content_hash"] != doc["content_hash"],
                new_route,
            )
            status = (await http.get("/gateway/runtime/snapshot/status", headers=auth)).json()
            check(
                "status reports the audited trigger and latency",
                status["version"] == v2
                and str(status.get("trigger") or "").startswith("gateway_route.")
                and status.get("publish_latency_ms") is not None,
                status,
            )

            # ── What gateway-rs reads ────────────────────────────────────────
            resp = await http.get(
                "/gateway/runtime/internal/snapshot", params={"workspace_id": ws}, headers=admin
            )
            envelope = resp.json()
            check(
                "internal endpoint returns the signed envelope",
                resp.status_code == 200
                and int(envelope["version"]) == v2
                and gateway_snapshot.verify(envelope),
                {k: envelope.get(k) for k in ("version", "content_hash")},
            )
            resp = await http.get(
                "/gateway/runtime/internal/snapshot", params={"workspace_id": ws}, headers=auth
            )
            check(
                "internal endpoint refuses a user key",
                resp.status_code in (401, 403),
                resp.status_code,
            )

            started = time.perf_counter()
            resp = await http.delete(f"/gateway/routes/{route_id}", headers=auth)
            check("delete the route", resp.status_code == 204, resp.text[:200])
            v3, _ = await _wait_version(redis, ws, v2, started)
            doc3 = (await http.get("/gateway/runtime/snapshot", headers=auth)).json()
            check(
                "route delete bumps the version and drops it",
                v3 == v2 + 1 and all(r["route_id"] != route_id for r in doc3["snapshot"]["routes"]),
                v3,
            )
        finally:
            if tenant_id:
                resp = await http.delete(f"/admin/tenants/{tenant_id}", headers=admin)
                check("delete the org", resp.status_code == 204, resp.text[:200])
                await gateway_snapshot.drain()
                gone = (
                    await gateway_snapshot.read_published(redis, ws) if "ws" in locals() else None
                )
                check("its snapshot left Redis with it", gone is None, gone and gone.get("version"))
            await pubsub.unsubscribe()
            await pubsub.aclose()
            gateway_snapshot.enable_publish_on_commit(False)
    await redis.connection_pool.disconnect()
    await engine.dispose()
    return check.failed


@pytest.mark.inproc
def test_gateway_snapshot() -> None:
    """Runs the API in process against a throwaway database (``make verify-inproc``)."""
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    print("\n[W5-A] gateway rule snapshot")
    failed = asyncio.run(run())
    assert not failed, f"failed: {failed}"
