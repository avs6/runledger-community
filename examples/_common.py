"""
Shared helper for the RunLedger examples (stdlib + httpx only).

Every example uses the same conventions:

  RUNLEDGER_BASE_URL     the API / control plane          (default http://localhost:8201)
  RUNLEDGER_GATEWAY_URL  the gateway runtime (gateway-rs) (default http://localhost:8210)
  RUNLEDGER_EMAIL        a dashboard user, for management calls (budgets, routes, keys …)
  RUNLEDGER_PASSWORD     their password
  RUNLEDGER_API_KEY      optional workspace API key for data-plane calls (SDK, ingest,
                         OTLP, gateway). When unset, the example mints a short-lived key
                         with the signed-in session and revokes it on exit.

Two credentials, two jobs:

* ``management()`` signs in with email and password (POST /auth/login). The session
  key lives 15 minutes; the client refreshes it with the refresh token (POST
  /auth/refresh) shortly before it expires, and signs out on exit.
* ``api_key()`` is the workspace API key. Use it only for data-plane traffic:
  the SDK, /ingest, /v1/traces, and the gateway's /gateway/chat/completions.

Model calls go through the gateway to an alias created by ``ensure_chat_route()``.
By default the alias points at an ``ollama`` route (a local Ollama, or the mock
OpenAI-compatible provider the CI smoke job runs); set RUNLEDGER_EXAMPLE_PROVIDER /
RUNLEDGER_EXAMPLE_MODEL to use a real provider configured on the gateway.

Examples exit non-zero on failure: ``check()`` raises, and ``run()`` turns any error
into exit code 1 after running the registered clean-ups.
"""

from __future__ import annotations

import atexit
import logging
import os
import sys
import time
import traceback
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

try:  # optional: read examples/.env when python-dotenv is installed
    from dotenv import load_dotenv

    load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))
except ImportError:  # pragma: no cover
    pass

if hasattr(sys.stdout, "reconfigure"):  # Windows consoles: print → and ✓ safely
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# Some SDKs (mcp, litellm) turn on per-request httpx logging; keep example output readable.
for _noisy in ("httpx", "httpcore", "mcp", "LiteLLM"):
    logging.getLogger(_noisy).setLevel(logging.WARNING)

BASE_URL = os.getenv("RUNLEDGER_BASE_URL", "http://localhost:8201").rstrip("/")
GATEWAY_URL = os.getenv("RUNLEDGER_GATEWAY_URL", "http://localhost:8210").rstrip("/")
DASHBOARD_URL = os.getenv("RUNLEDGER_DASHBOARD_URL", "http://localhost:3201").rstrip("/")
EXAMPLE_PROVIDER = os.getenv("RUNLEDGER_EXAMPLE_PROVIDER", "ollama")
EXAMPLE_MODEL = os.getenv("RUNLEDGER_EXAMPLE_MODEL", "llama3")
TIMEOUT = float(os.getenv("RUNLEDGER_EXAMPLE_TIMEOUT", "30"))

_cleanups: list[tuple[str, Callable[[], Any]]] = []


class ExampleError(RuntimeError):
    """A check in an example failed."""


# ── Output and checks ─────────────────────────────────────────────────────────


def step(title: str) -> None:
    print(f"\n── {title}")


def check(condition: Any, message: str) -> None:
    """Fail the example (exit 1) when ``condition`` is falsy."""
    if not condition:
        raise ExampleError(message)


def expect(resp: httpx.Response, *statuses: int) -> Any:
    """Return the JSON body when the status is expected; fail with the body otherwise."""
    wanted = statuses or (200, 201)
    if resp.status_code not in wanted:
        raise ExampleError(
            f"{resp.request.method} {resp.request.url.path} -> {resp.status_code} "
            f"(expected {'/'.join(map(str, wanted))}): {resp.text[:400]}"
        )
    if resp.status_code == 204 or not resp.content:
        return None
    try:
        return resp.json()
    except ValueError:
        return resp.text


def suffix() -> str:
    """A short random suffix so names never collide between runs."""
    return uuid.uuid4().hex[:6]


def on_exit(label: str, fn: Callable[[], Any]) -> None:
    """Register a clean-up; they run in reverse order, even when the example fails."""
    _cleanups.append((label, fn))


def _run_cleanups() -> None:
    while _cleanups:
        label, fn = _cleanups.pop()
        try:
            fn()
        except Exception as exc:  # clean-up is best effort
            print(f"   (clean-up '{label}' skipped: {exc})")


atexit.register(_run_cleanups)


def run(main: Callable[[], Any]) -> None:
    """Run an example's ``main()``: exit 0 on success, 1 on any failure."""
    try:
        result = main()
    except ExampleError as exc:
        print(f"\nFAILED: {exc}", file=sys.stderr)
        _run_cleanups()
        sys.exit(1)
    except Exception:
        traceback.print_exc()
        _run_cleanups()
        sys.exit(1)
    _run_cleanups()
    if isinstance(result, int) and result != 0:
        sys.exit(result)
    print("\nOK")
    sys.exit(0)


def wait_for(fn: Callable[[], Any], *, timeout: float = 20, interval: float = 1) -> Any:
    """Poll ``fn`` until it returns something truthy (the async pipeline needs a moment)."""
    deadline = time.monotonic() + timeout
    while True:
        value = fn()
        if value or time.monotonic() > deadline:
            return value
        time.sleep(interval)


def dashboard(path: str) -> str:
    return f"{DASHBOARD_URL}{path}"


# ── Management: email/password session with refresh ───────────────────────────


class Session(httpx.Client):
    """An httpx client signed in as a dashboard user; refreshes its 15-minute key."""

    def __init__(self, email: str, password: str) -> None:
        super().__init__(base_url=BASE_URL, timeout=TIMEOUT)
        self.refresh_token: str | None = None
        resp = self.post("/auth/login", json={"email": email, "password": password})
        body = expect(resp, 200)
        self.login = body  # user_id, workspace_id, tenant_id, roles, …
        self._adopt(body)

    def _adopt(self, body: dict[str, Any]) -> None:
        self.session_key = body["api_key"]
        self.refresh_token = body.get("refresh_token") or self.refresh_token
        expires = body.get("access_expires_at")
        self.expires_at = (
            datetime.fromisoformat(expires) if expires else datetime.now(UTC) + timedelta(minutes=15)
        )
        self.headers["Authorization"] = f"Bearer {self.session_key}"

    def refresh(self) -> None:
        """Trade the refresh token for a new session key (POST /auth/refresh)."""
        resp = httpx.post(
            f"{BASE_URL}/auth/refresh", json={"refresh_token": self.refresh_token}, timeout=TIMEOUT
        )
        self._adopt(expect(resp, 200))

    def request(self, method: str, url: Any, **kwargs: Any) -> httpx.Response:  # type: ignore[override]
        path = str(url)
        if (
            self.refresh_token
            and not path.startswith("/auth/")
            and datetime.now(UTC) > self.expires_at - timedelta(seconds=60)
        ):
            self.refresh()
        return super().request(method, url, **kwargs)

    def logout(self) -> None:
        super().request("POST", "/auth/logout")


_session: Session | None = None


def management() -> Session:
    """The signed-in management client (one per process)."""
    global _session
    if _session is None:
        email = os.getenv("RUNLEDGER_EMAIL", "")
        password = os.getenv("RUNLEDGER_PASSWORD", "")
        if not email or not password:
            print(
                "Set RUNLEDGER_EMAIL and RUNLEDGER_PASSWORD (a dashboard user) for management "
                "calls. On a development stack the bootstrap admin is admin@runledger.local.",
                file=sys.stderr,
            )
            sys.exit(2)
        _session = Session(email, password)
        on_exit("sign out", _session.logout)
    return _session


# ── Data plane: the workspace API key ─────────────────────────────────────────

def teammate(role: str = "member") -> Session:
    """A second signed-in user in this workspace (removed on exit).

    Approvals enforce separation of duties: whoever asks can't approve. Examples use a
    teammate as the requester and the main user as the reviewer.
    """
    s = management()
    email = f"teammate-{suffix()}@example.com"
    member = expect(
        s.post("/org/members/invite", json={"email": email, "role": "org_member", "skip_verification": True})
    )
    on_exit(f"remove {email}", lambda: s.delete(f"/org/members/{member['user_id']}"))
    expect(s.post(f"/org/workspaces/{s.login['workspace_id']}/members", json={"user_id": member["user_id"], "role": role}))
    first = Session(email, member["temporary_password"])
    password = f"Example-{uuid.uuid4().hex[:10]}-pw1"
    expect(first.put("/users/me", json={"current_password": member["temporary_password"], "password": password}))
    first.close()
    mate = Session(email, password)
    on_exit(f"sign out {email}", mate.logout)
    return mate


_api_key: str | None = None


def api_key() -> str:
    """RUNLEDGER_API_KEY, or a temporary workspace key minted (and revoked) for this run."""
    global _api_key
    if _api_key:
        return _api_key
    env_key = os.getenv("RUNLEDGER_API_KEY", "").strip()
    if env_key and not env_key.endswith("..."):
        _api_key = env_key
        return _api_key
    s = management()
    created = expect(
        s.post("/settings/api-keys", json={"name": f"example-{suffix()}"}), 200, 201
    )
    _api_key = created.get("key") or created.get("api_key") or created.get("raw_key")
    check(_api_key, f"key creation returned no key: {created}")
    key_id = created["id"]
    on_exit("revoke the temporary API key", lambda: s.delete(f"/settings/api-keys/{key_id}"))
    return _api_key


def data_plane() -> httpx.Client:
    """An httpx client for the API authenticated with the workspace API key."""
    client = httpx.Client(
        base_url=BASE_URL, headers={"Authorization": f"Bearer {api_key()}"}, timeout=TIMEOUT
    )
    on_exit("close data-plane client", client.close)
    return client


# ── Gateway ───────────────────────────────────────────────────────────────────


def ensure_chat_route(alias: str | None = None, **route: Any) -> dict[str, Any]:
    """Create a gateway route for ``alias`` (deleted on exit) and return it."""
    s = management()
    alias = alias or f"examples-chat-{suffix()}"
    body = {
        "alias": alias,
        "provider": EXAMPLE_PROVIDER,
        "target_model": EXAMPLE_MODEL,
        "priority": 10,
        **route,
    }
    created = expect(s.post("/gateway/routes", json=body), 200, 201)
    on_exit(f"delete route {alias}", lambda: s.delete(f"/gateway/routes/{created['id']}"))
    return created


def gateway() -> httpx.Client:
    """An httpx client for the gateway runtime, authenticated with the workspace key."""
    client = httpx.Client(
        base_url=GATEWAY_URL, headers={"Authorization": f"Bearer {api_key()}"}, timeout=60
    )
    on_exit("close gateway client", client.close)
    return client


def chat(
    client: httpx.Client, model: str, content: str, *, headers: dict[str, str] | None = None, **extra: Any
) -> httpx.Response:
    """POST one user message to the gateway's OpenAI-compatible endpoint."""
    return client.post(
        "/gateway/chat/completions",
        json={"model": model, "messages": [{"role": "user", "content": content}], **extra},
        headers=headers,
    )


def price_example_model(input_per_1m: str = "100", output_per_1m: str = "100") -> dict[str, Any]:
    """Give the example model a workspace price (removed on exit) so its calls cost money.

    A local model has no list price; FinOps examples need spend to show anything.
    """
    s = management()
    price = expect(
        s.post(
            "/providers/pricing",
            json={
                "provider": EXAMPLE_PROVIDER,
                "model": EXAMPLE_MODEL,
                "input_cost_per_1m": input_per_1m,
                "output_cost_per_1m": output_per_1m,
                "effective_from": datetime.now(UTC).isoformat(),
            },
        )
    )
    on_exit("delete example price", lambda: s.delete(f"/providers/pricing/{price['id']}"))
    return price


def send_traffic(alias: str, workflow: str, count: int = 3, **extra: Any) -> list[str]:
    """Send ``count`` gateway calls attributed to ``workflow``; return the run ids."""
    client = gateway()
    s = management()
    for i in range(count):
        expect(chat(client, alias, f"Ticket {i}: summarise", cache=False, metadata={"feature_tag": workflow}, **extra), 200)
    runs = wait_for(
        lambda: (items := s.get("/runs", params={"feature_tag": workflow}).json().get("items"))
        and len(items) >= count
        and items,
        timeout=30,
    )
    check(runs, f"the {count} gateway runs for {workflow} were not recorded")
    return [r["id"] for r in runs]


def openai_base_url() -> str:
    """The base_url to give an OpenAI-compatible SDK so it talks to the gateway."""
    return f"{GATEWAY_URL}/gateway"
