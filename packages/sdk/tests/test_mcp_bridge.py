"""Tests for ``runledger mcp-bridge`` (stdio ↔ streamable-HTTP MCP bridge)."""

from __future__ import annotations

import io
import json
from typing import Any

import httpx
import pytest

from runledger_sdk.mcp_bridge import McpBridge


class FakeMcpServer:
    """A RunLedger MCP endpoint stand-in that records every request."""

    def __init__(self, *, sse: bool = False) -> None:
        self.sse = sse
        self.requests: list[httpx.Request] = []
        self.sessions = 0
        self.live_session: str | None = None

    def forget_session(self) -> None:
        self.live_session = None

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        body = json.loads(request.content)
        if body.get("method") == "initialize":
            self.sessions += 1
            self.live_session = f"sess-{self.sessions}"
            return self._reply(
                body, {"protocolVersion": "2025-03-26"}, self.live_session
            )
        if request.headers.get("mcp-session-id") != self.live_session:
            return httpx.Response(404, text="unknown session")
        if "id" not in body:
            return httpx.Response(202)
        if body.get("method") == "tools/list":
            return self._reply(body, {"tools": [{"name": "runledger.budget_check"}]})
        return httpx.Response(500, text="boom")

    def _reply(
        self, body: dict[str, Any], result: dict[str, Any], session: str | None = None
    ) -> httpx.Response:
        headers = {"mcp-session-id": session} if session else {}
        message = {"jsonrpc": "2.0", "id": body["id"], "result": result}
        if self.sse:
            headers["content-type"] = "text/event-stream"
            return httpx.Response(
                200, text=f": ping\n\ndata: {json.dumps(message)}\n\n", headers=headers
            )
        return httpx.Response(200, json=message, headers=headers)


def _bridge(server: FakeMcpServer, **kwargs: Any) -> McpBridge:
    return McpBridge(
        "http://rl.test:8201/",
        "rl_test_key",
        transport=httpx.MockTransport(server.handler),
        **kwargs,
    )


def _run(bridge: McpBridge, *messages: Any) -> list[dict[str, Any]]:
    lines = [m if isinstance(m, str) else json.dumps(m) for m in messages]
    out = io.StringIO()
    bridge.run(iter(line + "\n" for line in lines), out)
    return [json.loads(line) for line in out.getvalue().splitlines()]


INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}
INITIALIZED = {"jsonrpc": "2.0", "method": "notifications/initialized"}
LIST = {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}


@pytest.mark.parametrize("sse", [False, True])
def test_forwards_requests_and_keeps_the_session(sse: bool) -> None:
    server = FakeMcpServer(sse=sse)
    out = _run(_bridge(server), INIT, INITIALIZED, "", LIST)

    # One response per request; the notification and the blank line get none.
    assert [m["id"] for m in out] == [1, 2]
    assert out[1]["result"]["tools"][0]["name"] == "runledger.budget_check"
    first, *rest = server.requests
    assert str(first.url) == "http://rl.test:8201/mcp/"
    assert first.headers["authorization"] == "Bearer rl_test_key"
    assert "text/event-stream" in first.headers["accept"]
    assert "mcp-session-id" not in first.headers
    assert all(r.headers["mcp-session-id"] == "sess-1" for r in rest)


def test_reopens_a_lost_session_once() -> None:
    server = FakeMcpServer()
    bridge = _bridge(server)
    _run(bridge, INIT, INITIALIZED)
    server.forget_session()  # e.g. RunLedger restarted

    out = _run(bridge, LIST)

    assert out[0]["id"] == 2 and "result" in out[0]
    assert server.sessions == 2
    assert bridge.session_id == "sess-2"


def test_errors_come_back_as_jsonrpc_errors() -> None:
    server = FakeMcpServer()
    out = _run(
        _bridge(server),
        INIT,
        "{not json",
        {"jsonrpc": "2.0", "id": 7, "method": "tools/call"},
    )

    assert out[1]["id"] == 0 and out[1]["error"]["code"] == -32700
    assert out[2]["id"] == 7 and out[2]["error"]["code"] == -32000
    assert "500" in out[2]["error"]["message"]


def test_host_header_override() -> None:
    server = FakeMcpServer()
    _run(_bridge(server, host_header="localhost:8201"), INIT)
    assert server.requests[0].headers["host"] == "localhost:8201"


def test_cli_requires_an_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    typer_testing = pytest.importorskip("typer.testing")
    from runledger_sdk.cli import app

    monkeypatch.delenv("RUNLEDGER_API_KEY", raising=False)
    result = typer_testing.CliRunner().invoke(app, ["mcp-bridge"], input="")
    assert result.exit_code == 1
    assert "API key required" in result.output
    # Nothing but JSON-RPC may reach stdout; the complaint goes to stderr.
    assert result.stdout.strip() == ""


def test_cli_bridges_stdin_to_stdout(monkeypatch: pytest.MonkeyPatch) -> None:
    typer_testing = pytest.importorskip("typer.testing")
    import runledger_sdk.mcp_bridge as mod
    from runledger_sdk.cli import app

    server = FakeMcpServer()
    real_init = mod.McpBridge.__init__

    def init_with_mock(self: McpBridge, *args: Any, **kwargs: Any) -> None:
        kwargs["transport"] = httpx.MockTransport(server.handler)
        real_init(self, *args, **kwargs)

    monkeypatch.setattr(mod.McpBridge, "__init__", init_with_mock)
    stdin = "\n".join(json.dumps(m) for m in (INIT, INITIALIZED, LIST)) + "\n"
    result = typer_testing.CliRunner().invoke(
        app,
        ["mcp-bridge", "--api-key", "rl_test_key", "--base-url", "http://rl.test:8201"],
        input=stdin,
    )

    assert result.exit_code == 0, result.output
    replies = [json.loads(line) for line in result.stdout.splitlines() if line.strip()]
    assert [r["id"] for r in replies] == [1, 2]
