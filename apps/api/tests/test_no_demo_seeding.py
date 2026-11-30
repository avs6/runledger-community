"""Wave 3 (W3-A): the product ships no demo seeding.

The old Settings demo routes ran repo ``scripts/`` in a subprocess with the API's full
environment. They are gone; demo traffic now comes from the external runledger-demo
repository, through public surfaces only. These tests keep it that way:

* the three demo routes return 404 and are not in the OpenAPI schema;
* nothing in the API package or the dashboard source imports, spawns or links to the
  repository's top-level ``scripts/`` directory (user-facing copy may name the operator
  tools under ``scripts/ops/``);
* the development bootstrap admin only exists in development.
"""

from __future__ import annotations

import importlib.util
import re
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import ASGITransport, AsyncClient
from runledger_api.core.db import get_db
from runledger_api.core.deps import get_current_workspace, require_platform_admin
from runledger_api.core.redis import get_redis
from runledger_api.main import app

API_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = API_ROOT.parents[1]
WEB_ROOT = REPO_ROOT / "apps" / "web"

DEMO_ROUTES = [
    ("GET", "/settings/demo-status"),
    ("POST", "/settings/demo-seed"),
    ("POST", "/settings/demo-reset"),
]


# ── Demo routes are gone ────────────────────────────────────────────────────────


@pytest.fixture
async def platform_authed_client(
    mock_workspace: Any,
    mock_db_session: AsyncMock,
    mock_redis_client: AsyncMock,
) -> AsyncGenerator[AsyncClient]:
    """A platform admin: the role the old demo routes required."""
    mock_redis_client.incr = AsyncMock(return_value=1)
    mock_redis_client.expire = AsyncMock(return_value=True)
    mock_redis_client.ttl = AsyncMock(return_value=60)

    async def override_get_db() -> AsyncGenerator[AsyncMock]:
        yield mock_db_session

    async def override_get_redis() -> AsyncMock:
        return mock_redis_client

    async def override_get_workspace() -> Any:
        return mock_workspace

    async def override_require_platform_admin() -> tuple[Any, None, None]:
        return (mock_workspace, None, None)

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_redis] = override_get_redis
    app.dependency_overrides[get_current_workspace] = override_get_workspace
    app.dependency_overrides[require_platform_admin] = override_require_platform_admin
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac
    app.dependency_overrides.clear()


@pytest.mark.parametrize(("method", "path"), DEMO_ROUTES)
async def test_demo_routes_return_404(
    platform_authed_client: AsyncClient, method: str, path: str
) -> None:
    resp = await platform_authed_client.request(method, path)
    assert resp.status_code == 404


def test_demo_routes_absent_from_openapi() -> None:
    paths = app.openapi()["paths"]
    for _method, path in DEMO_ROUTES:
        assert path not in paths
    assert not [p for p in paths if "demo" in p.lower()]


def test_demo_mode_module_removed() -> None:
    assert importlib.util.find_spec("runledger_api.services.demo_mode") is None
    assert not (API_ROOT / "scripts" / "demo_mode.py").exists()


# ── No product code reaches into the repo's scripts/ directory ──────────────────

# Python: imports of a `scripts` package, `-m scripts...`, or paths built from "scripts".
_PY_SCRIPTS_REF = re.compile(
    r"""(^\s*(from|import)\s+scripts\b)"""
    r"""|(['"]scripts[./'"])"""
    r"""|(/\s*['"]scripts['"])""",
    re.MULTILINE,
)


def _python_sources() -> list[Path]:
    return sorted((API_ROOT / "runledger_api").rglob("*.py"))


def test_api_package_never_references_scripts_dir() -> None:
    offenders = [
        str(path.relative_to(API_ROOT))
        for path in _python_sources()
        if _PY_SCRIPTS_REF.search(path.read_text(encoding="utf-8"))
    ]
    assert offenders == []


def test_api_package_does_not_locate_repo_root_by_scripts_marker() -> None:
    from runledger_api.services import backup_ops

    assert not hasattr(backup_ops, "REPO_ROOT")
    # The backup command runs from the directory holding the runledger_api package,
    # so `python -m runledger_api.services.pg_backup` resolves without the repo.
    assert (Path(backup_ops.BACKUP_WORKDIR) / "runledger_api").is_dir()


# Dashboard: the web app's own build helpers live in apps/web/scripts/ and are fine.
# Copy shown to users may name the operator tools in scripts/ops/; nothing else.
_WEB_OWN_SCRIPTS = {
    "scripts/check-routes.mjs",
    "scripts/gen-routes.mjs",
    "scripts/vendor-redoc.mjs",
}
_WEB_SCRIPTS_REF = re.compile(r"scripts/[\w./-]*")


@pytest.mark.skipif(not WEB_ROOT.is_dir(), reason="dashboard source not present")
def test_dashboard_never_references_repo_scripts() -> None:
    offenders: list[str] = []
    for folder in ("app", "components", "lib", "types", "hooks", "e2e"):
        root = WEB_ROOT / folder
        if not root.is_dir():
            continue
        for path in root.rglob("*"):
            if path.suffix not in {".ts", ".tsx", ".js", ".mjs"} or "node_modules" in path.parts:
                continue
            text = path.read_text(encoding="utf-8")
            for match in _WEB_SCRIPTS_REF.finditer(text):
                ref = match.group(0)
                if ref in _WEB_OWN_SCRIPTS or ref.startswith("scripts/ops/"):
                    continue
                # Playwright fixture comment naming the mock provider: W3-B repoints it
                # when the mock moves to tests/e2e/helpers/.
                if path.name == "seed-traffic.ts" and "mock_openai_provider" in ref:
                    continue
                offenders.append(f"{path.relative_to(WEB_ROOT)}: {ref}")
    assert offenders == []


@pytest.mark.skipif(not WEB_ROOT.is_dir(), reason="dashboard source not present")
def test_dashboard_has_no_demo_seed_client() -> None:
    needles = ("demo-seed", "demo-status", "demo-reset", "triggerDemoSeed", "DemoModeStatus")
    offenders: list[str] = []
    for folder in ("app", "components", "lib", "types"):
        for path in (WEB_ROOT / folder).rglob("*.ts*"):
            text = path.read_text(encoding="utf-8")
            offenders += [f"{path.relative_to(WEB_ROOT)}: {n}" for n in needles if n in text]
    assert offenders == []


# ── The development bootstrap admin only exists in development ──────────────────


def _load_seed_module() -> object:
    spec = importlib.util.spec_from_file_location("seed_script", API_ROOT / "scripts" / "seed.py")
    assert spec and spec.loader
    seed = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(seed)
    return seed


async def test_dev_admin_seeded_in_development(monkeypatch: pytest.MonkeyPatch) -> None:
    from runledger_api.core.config import settings

    seed = _load_seed_module()
    monkeypatch.setattr(settings, "environment", "development")
    monkeypatch.setattr(settings, "seed_dev_admin", True)
    session = MagicMock()
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=None)
    result = MagicMock()
    result.scalar_one_or_none.return_value = object()
    session.execute = AsyncMock(return_value=result)
    monkeypatch.setattr(seed, "AsyncSessionLocal", MagicMock(return_value=session))
    monkeypatch.setattr(seed, "_seed_tenant", AsyncMock())
    seed_user = AsyncMock()
    monkeypatch.setattr(seed, "_seed_user", seed_user)

    await seed.seed()  # type: ignore[attr-defined]
    seed_user.assert_awaited_once()


async def test_seed_dev_admin_false_skips_admin(monkeypatch: pytest.MonkeyPatch) -> None:
    from runledger_api.core.config import settings

    seed = _load_seed_module()
    monkeypatch.setattr(settings, "environment", "development")
    monkeypatch.setattr(settings, "seed_dev_admin", False)
    session = MagicMock()
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=None)
    result = MagicMock()
    result.scalar_one_or_none.return_value = object()
    session.execute = AsyncMock(return_value=result)
    monkeypatch.setattr(seed, "AsyncSessionLocal", MagicMock(return_value=session))
    monkeypatch.setattr(seed, "_seed_tenant", AsyncMock())
    seed_user = AsyncMock()
    monkeypatch.setattr(seed, "_seed_user", seed_user)

    await seed.seed()  # type: ignore[attr-defined]
    seed_user.assert_not_awaited()


@pytest.mark.parametrize("environment", ["production", "staging"])
async def test_dev_admin_never_seeded_outside_development(
    monkeypatch: pytest.MonkeyPatch, environment: str
) -> None:
    from runledger_api.core.config import settings

    seed = _load_seed_module()
    monkeypatch.setattr(settings, "environment", environment)
    monkeypatch.setattr(settings, "seed_dev_admin", True)
    session_factory = MagicMock(side_effect=AssertionError("must not open a session"))
    monkeypatch.setattr(seed, "AsyncSessionLocal", session_factory)
    await seed.seed()  # type: ignore[attr-defined]
    session_factory.assert_not_called()


def test_dev_admin_constant_is_named_for_development() -> None:
    from runledger_api.core import config

    assert config.DEV_SEED_ADMIN_EMAIL == "admin@runledger.local"
    assert not [name for name in vars(config) if "DEMO" in name.upper()]
