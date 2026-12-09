"""Fixtures for the golden decision tests (README.md in this folder).

The harness runs the API in process against the Postgres and Redis in ``DATABASE_URL`` /
``REDIS_URL`` (a throwaway database you own, migrated to head), like
``tests/e2e -m inproc``. Every case gets its own tenant and workspace, removed afterwards.

    uv run pytest tests/golden                       # the Python preflight
    uv run pytest tests/golden --golden-engine "cmd:path/to/engine"   # another engine
    uv run pytest tests/golden --golden-engine "cmd:path/to/engine" --golden-parity
        # also: the whole answer must match the Python preflight's (shadow comparison)
"""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

os.environ.setdefault("ADMIN_SECRET", "golden-admin-secret")
os.environ.setdefault("SECRET_KEY", "golden-secret-key-0123456789abcdef-0123456789")
os.environ.setdefault("RUNLEDGER_GATEWAY_HOTPATH_TTL_S", "0")
os.environ.setdefault("ENVIRONMENT", "development")

API_DIR = Path(__file__).resolve().parents[2] / "apps" / "api"
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))
GOLDEN_DIR = Path(__file__).resolve().parent
if str(GOLDEN_DIR) not in sys.path:
    sys.path.insert(0, str(GOLDEN_DIR))


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.getgroup("runledger-golden").addoption(
        "--golden-engine",
        default=os.environ.get("RUNLEDGER_GOLDEN_ENGINE", "python"),
        help="engine to check: python (default) or cmd:<command> (README.md › Engine contract)",
    )
    parser.getgroup("runledger-golden").addoption(
        "--golden-parity",
        action="store_true",
        default=bool(os.environ.get("RUNLEDGER_GOLDEN_PARITY")),
        help="with a cmd engine: the engine decides without committing, then the Python "
        "preflight decides, and the engine's shadow comparator must find the two full "
        "answers equal (every case the engine decides)",
    )


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "golden: golden decision case (tests/golden)")


@pytest.fixture(scope="session")
def runner() -> Iterator[asyncio.Runner]:
    """One event loop for the session: the API's engine and Redis client bind to it."""
    with asyncio.Runner() as r:
        yield r
        from runledger_api.core.db import engine

        r.run(engine.dispose())


@pytest.fixture(scope="session")
def golden(runner: asyncio.Runner, pytestconfig: pytest.Config) -> Any:
    """The app, an ASGI client, Redis and the selected engine."""
    import httpx
    from harness import CommandEngine, PythonEngine
    from runledger_api.core.config import settings
    from runledger_api.core.db import AsyncSessionLocal, engine
    from runledger_api.core.redis import get_redis
    from runledger_api.main import app
    from runledger_api.services import gateway_snapshot
    from sqlalchemy import text

    engine.sync_engine.echo = False

    async def _open() -> Any:
        try:
            async with AsyncSessionLocal() as db:
                head = (await db.execute(text("SELECT version_num FROM alembic_version"))).scalar()
        except Exception as exc:  # noqa: BLE001
            reason = f"golden tests need DATABASE_URL (a migrated throwaway DB): {exc}"
            # CI sets RUNLEDGER_GOLDEN_REQUIRE_DB=1: a missing database fails, never skips.
            if os.environ.get("RUNLEDGER_GOLDEN_REQUIRE_DB") == "1":
                pytest.fail(reason)
            pytest.skip(reason)
        redis = await get_redis()
        await redis.ping()
        return head, redis

    _head, redis = runner.run(_open())
    # Publish snapshots in process, as the API does (workers queue them instead).
    gateway_snapshot.enable_publish_on_commit(True)
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://golden")
    choice = str(pytestconfig.getoption("--golden-engine"))
    python_engine = PythonEngine(client, settings.effective_admin_secret)
    if choice == "python":
        engine_impl: Any = python_engine
    elif choice.startswith("cmd:"):
        engine_impl = CommandEngine(choice[4:], settings.redis_url)
    else:
        raise pytest.UsageError(f"unknown --golden-engine {choice!r}")

    parity = bool(pytestconfig.getoption("--golden-parity"))
    if parity and choice == "python":
        raise pytest.UsageError("--golden-parity needs --golden-engine cmd:<command>")

    class Golden:
        db_factory = AsyncSessionLocal
        engine = engine_impl
        python = python_engine

    Golden.redis = redis  # type: ignore[attr-defined]
    Golden.parity = parity  # type: ignore[attr-defined]
    yield Golden
    runner.run(client.aclose())
    runner.run(gateway_snapshot.drain())
    gateway_snapshot.enable_publish_on_commit(False)
