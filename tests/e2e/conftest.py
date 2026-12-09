"""Shared fixtures for the end-to-end verification suite.

Two kinds of test live here:

* ``live``: talk to a running stack (API, Celery workers and beat, web, gateway-rs) over
  HTTP, exactly as an integrator would. Configure them with environment variables:

  ===============================  ==========================  =========================
  variable                         default                     used for
  ===============================  ==========================  =========================
  RUNLEDGER_E2E_API_URL            http://127.0.0.1:8201       control-plane API
  RUNLEDGER_E2E_WEB_URL            http://localhost:3201       web app (BFF, redirects)
  RUNLEDGER_E2E_GATEWAY_URL        unset (gateway checks off)  gateway-rs
  RUNLEDGER_E2E_GATEWAY_ALIAS      unset (picked per test)     route alias for live calls
  RUNLEDGER_E2E_ADMIN_EMAIL        admin@runledger.local       platform admin sign-in
  RUNLEDGER_E2E_ADMIN_PASSWORD     runledger                   platform admin sign-in
  RUNLEDGER_E2E_ADMIN_SECRET       ADMIN_SECRET, then .env     internal endpoints
  RUNLEDGER_E2E_MOCK_PROVIDER_PORT unset                       start the mock provider
  RUNLEDGER_E2E_KEEP               unset                       keep created data (=1)
  RUNLEDGER_E2E_ALLOW_REMOTE       unset                       allow non-local hosts
  ===============================  ==========================  =========================

  The API default is 127.0.0.1, not localhost: on Windows "localhost" tries IPv6 first and
  Docker's published ports answer only on IPv4, so every new connection waited about 2 s
  (the API health sweep took 8 minutes). Use 127.0.0.1 for a gateway URL too.

  The defaults are the development bootstrap admin (``ENVIRONMENT=development`` only).
  The tests create throwaway orgs, keys and routes and remove them afterwards, but they
  still write data: they refuse any host that is not local unless
  ``RUNLEDGER_E2E_ALLOW_REMOTE=1``.

* ``inproc``: import ``runledger_api`` and run the FastAPI app in process against the
  Postgres and Redis in ``DATABASE_URL`` / ``REDIS_URL`` (a throwaway database).

Run them with ``make verify`` (live) or ``pytest tests/e2e -m inproc``.
"""

from __future__ import annotations

import argparse
import dataclasses
import os
import socket
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import httpx
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

# Snapshot the environment before any test module is imported: the in-process gateway
# module sets throwaway defaults (ADMIN_SECRET among them) when it is collected.
_ENV = dict(os.environ)

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "host.docker.internal"}


def _env(name: str, default: str | None = None) -> str | None:
    value = _ENV.get(name)
    return value if value else default


def _admin_secret() -> str:
    """The admin secret from the environment or the repo's .env. Never printed."""
    value = _env("RUNLEDGER_E2E_ADMIN_SECRET") or _env("ADMIN_SECRET")
    if value:
        return value
    try:
        for line in (REPO_ROOT / ".env").read_text(encoding="utf-8").splitlines():
            if line.startswith("ADMIN_SECRET="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    except OSError:
        pass
    return ""


def _is_local(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return host in LOCAL_HOSTS or host.endswith(".localhost") or host.startswith("127.")


@dataclass(frozen=True)
class E2EConfig:
    api_url: str
    web_url: str
    gateway_url: str | None
    gateway_alias: str | None
    admin_email: str
    admin_password: str
    admin_secret: str
    keep: bool = False
    mock_provider_url: str | None = None

    def args(self, parser: argparse.ArgumentParser) -> argparse.Namespace:
        """Parse a check's own defaults, then point it at the configured stack."""
        ns = parser.parse_args([])
        overrides = {
            "base_url": self.api_url,
            "web_url": self.web_url,
            "gateway_url": self.gateway_url,
            "alias": self.gateway_alias,
            "email": self.admin_email,
            "password": self.admin_password,
            "admin_email": self.admin_email,
            "admin_password": self.admin_password,
            "admin_secret": self.admin_secret,
            "keep": self.keep,
            # Real gateway calls need a provider that answers: the mock.
            "live_calls": bool(self.gateway_url and self.mock_provider_url),
        }
        for name, value in overrides.items():
            # Unset optional values keep the check's own default (security's gateway).
            if hasattr(ns, name) and value is not None:
                setattr(ns, name, value)
        return ns


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("runledger-e2e")
    group.addoption("--bench", action="store_true", help="also run the gateway p50/p99 bench")
    group.addoption("--bench-only", action="store_true", help="only run the gateway bench")
    group.addoption("--bench-iterations", type=int, default=200, help="bench iterations")


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "live: needs a running RunLedger stack (make verify)")
    config.addinivalue_line(
        "markers", "inproc: runs the API in process against DATABASE_URL / REDIS_URL"
    )


def pytest_ignore_collect(collection_path: Path, config: pytest.Config) -> bool | None:
    # The in-process module imports runledger_api (and sets throwaway env defaults) at
    # import time; skip importing it at all when only live tests are selected.
    markexpr = config.getoption("markexpr") or ""
    inproc_only = {"test_gateway_runtime.py", "test_gateway_snapshot.py"}
    if collection_path.name in inproc_only and markexpr and "inproc" not in markexpr:
        return True
    return None


@pytest.fixture(scope="session")
def e2e_config() -> E2EConfig:
    config = E2EConfig(
        api_url=(_env("RUNLEDGER_E2E_API_URL", "http://127.0.0.1:8201") or "").rstrip("/"),
        web_url=(_env("RUNLEDGER_E2E_WEB_URL", "http://localhost:3201") or "").rstrip("/"),
        gateway_url=(_env("RUNLEDGER_E2E_GATEWAY_URL") or "").rstrip("/") or None,
        gateway_alias=_env("RUNLEDGER_E2E_GATEWAY_ALIAS"),
        admin_email=_env("RUNLEDGER_E2E_ADMIN_EMAIL", "admin@runledger.local") or "",
        admin_password=_env("RUNLEDGER_E2E_ADMIN_PASSWORD", "runledger") or "",
        admin_secret=_admin_secret(),
        keep=_env("RUNLEDGER_E2E_KEEP") == "1",
    )
    if _env("RUNLEDGER_E2E_ALLOW_REMOTE") != "1":
        for url in (config.api_url, config.web_url, config.gateway_url):
            if url and not _is_local(url):
                pytest.exit(
                    f"refusing to run the e2e suite against non-local {url}; "
                    "set RUNLEDGER_E2E_ALLOW_REMOTE=1 if you really mean it",
                    returncode=2,
                )
    return config


@pytest.fixture(scope="session")
def admin_token(e2e_config: E2EConfig) -> str:
    """Sign in as the platform admin once, proving the stack is up and reachable."""
    try:
        resp = httpx.post(
            f"{e2e_config.api_url}/auth/login",
            json={"email": e2e_config.admin_email, "password": e2e_config.admin_password},
            timeout=30,
        )
    except httpx.HTTPError as exc:
        pytest.fail(f"API at {e2e_config.api_url} is not reachable: {exc}")
    if resp.status_code != 200:
        pytest.fail(f"admin sign-in failed ({resp.status_code}): {resp.text[:200]}")
    return str(resp.json()["api_key"])


@pytest.fixture
def e2e(e2e_config: E2EConfig, admin_token: str, mock_provider: str | None) -> E2EConfig:
    """Config for a live API test, after checking the stack answers sign-in."""
    _ = admin_token
    return dataclasses.replace(e2e_config, mock_provider_url=mock_provider)


@pytest.fixture
def e2e_web(e2e_config: E2EConfig) -> E2EConfig:
    """Config for a test that only needs the web app (no sign-in)."""
    try:
        httpx.get(f"{e2e_config.web_url}/login", timeout=30)
    except httpx.HTTPError as exc:
        pytest.fail(f"web app at {e2e_config.web_url} is not reachable: {exc}")
    return e2e_config


@pytest.fixture(scope="session")
def mock_provider() -> Iterator[str | None]:
    """Start the mock OpenAI provider on RUNLEDGER_E2E_MOCK_PROVIDER_PORT if asked to.

    The gateway must already be configured to reach it (for example
    ``OLLAMA_BASE_URL=http://host.docker.internal:<port>/v1``). If something already
    listens on the port, it is assumed to be the mock and left alone.
    """
    port = _env("RUNLEDGER_E2E_MOCK_PROVIDER_PORT")
    if not port:
        yield None
        return
    host = _env("RUNLEDGER_E2E_MOCK_PROVIDER_HOST", "127.0.0.1") or "127.0.0.1"
    # Binding to every interface (0.0.0.0, so Docker can reach it) is not an address a
    # client can connect to on Windows: tests talk to it on loopback.
    client_host = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    with socket.socket() as probe:
        busy = probe.connect_ex((client_host, int(port))) == 0
    if busy:
        yield f"http://{client_host}:{port}/v1"
        return
    from helpers.mock_openai_provider import Handler

    server = ThreadingHTTPServer((host, int(port)), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://{client_host}:{port}/v1"
    finally:
        server.shutdown()
        server.server_close()
