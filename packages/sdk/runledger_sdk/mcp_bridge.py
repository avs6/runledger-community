"""stdio ↔ streamable-HTTP bridge for RunLedger's MCP endpoint.

Some IDEs and desktop agents can only launch local stdio MCP servers. ``runledger
mcp-bridge`` is such a server: it reads JSON-RPC messages from stdin, forwards each to
``<base-url>/mcp/`` with the workspace API key, and writes the responses to stdout.

* Notifications (no ``id``) are forwarded and never answered, as JSON-RPC requires.
* The streamable-HTTP session id from ``initialize`` is sent on every later message; if
  the server forgets the session (a RunLedger restart), the bridge replays the client's
  ``initialize`` once and retries.
* Failures come back to the client as JSON-RPC errors (code -32000); stdout carries
  nothing but JSON-RPC, diagnostics go to stderr.
"""

from __future__ import annotations

import json
import sys
from typing import TYPE_CHECKING, Any, TextIO

import httpx

if TYPE_CHECKING:
    from collections.abc import Iterable

JSONRPC_PARSE_ERROR = -32700
JSONRPC_SERVER_ERROR = -32000


def jsonrpc_error(message_id: Any, code: int, message: str) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": message_id if message_id is not None else 0,
        "error": {"code": code, "message": message},
    }


class McpBridge:
    """Forwards JSON-RPC messages to one RunLedger MCP endpoint."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        host_header: str | None = None,
        timeout: float = 30.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.url = f"{base_url.rstrip('/')}/mcp/"
        self.api_key = api_key
        self.host_header = host_header or None
        self.session_id: str | None = None
        self._init_payload: dict[str, Any] | None = None
        # trust_env=False: never send the workspace key through an HTTP(S)_PROXY.
        self._http = httpx.Client(timeout=timeout, transport=transport, trust_env=False)

    def close(self) -> None:
        self._http.close()

    def _send(self, payload: Any) -> dict[str, Any] | None:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "Authorization": f"Bearer {self.api_key}",
        }
        if self.host_header:
            # The MCP server only accepts localhost Host headers (DNS-rebinding
            # protection); set this when RunLedger runs on another machine.
            headers["Host"] = self.host_header
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        resp = self._http.post(self.url, content=json.dumps(payload), headers=headers)
        resp.raise_for_status()
        self.session_id = resp.headers.get("mcp-session-id") or self.session_id
        raw = resp.text
        if not raw.strip():
            return None
        if "text/event-stream" in resp.headers.get("content-type", ""):
            # SSE: skip keep-alive comments and return the first data event.
            for line in raw.splitlines():
                if line.startswith("data:"):
                    data: dict[str, Any] = json.loads(
                        line.removeprefix("data:").strip()
                    )
                    return data
            return None
        body: dict[str, Any] = json.loads(raw)
        return body

    @staticmethod
    def _session_lost(exc: httpx.HTTPStatusError) -> bool:
        code = exc.response.status_code
        return code == 404 or (code == 400 and "session" in exc.response.text.lower())

    def forward(self, payload: Any) -> dict[str, Any] | None:
        """Forward one message, reopening the session once if the server lost it."""
        if isinstance(payload, dict) and payload.get("method") == "initialize":
            self._init_payload = payload
        try:
            return self._send(payload)
        except httpx.HTTPStatusError as exc:
            if (
                self.session_id
                and self._init_payload is not None
                and payload is not self._init_payload
                and self._session_lost(exc)
            ):
                print(
                    "runledger mcp-bridge: session expired, reconnecting",
                    file=sys.stderr,
                )
                self.session_id = None
                self._send(self._init_payload)
                self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
                return self._send(payload)
            raise

    def handle_line(self, line: str) -> dict[str, Any] | None:
        """Process one stdin line; return the response to print, if any."""
        if not line.strip():
            return None
        payload: Any = None
        try:
            payload = json.loads(line)
            message_id = payload.get("id") if isinstance(payload, dict) else None
            if message_id is None:
                # Notification: forward it, never answer it.
                try:
                    self.forward(payload)
                except Exception as exc:  # noqa: BLE001 - a notification has no reply
                    print(
                        f"runledger mcp-bridge: notification failed: {exc}",
                        file=sys.stderr,
                    )
                return None
            return self.forward(payload)
        except json.JSONDecodeError as exc:
            return jsonrpc_error(0, JSONRPC_PARSE_ERROR, f"Invalid JSON: {exc}")
        except httpx.HTTPStatusError as exc:
            reason = exc.response.reason_phrase or exc.response.text[:200]
            message = f"RunLedger MCP returned {exc.response.status_code}: {reason}"
            return jsonrpc_error(_id_of(payload), JSONRPC_SERVER_ERROR, message)
        except Exception as exc:  # noqa: BLE001 - the client must hear about every failure
            return jsonrpc_error(_id_of(payload), JSONRPC_SERVER_ERROR, str(exc))

    def run(self, lines: Iterable[str], out: TextIO) -> None:
        for line in lines:
            response = self.handle_line(line)
            if response is not None:
                out.write(json.dumps(response) + "\n")
                out.flush()


def _id_of(payload: Any) -> Any:
    if isinstance(payload, dict) and payload.get("id") is not None:
        return payload["id"]
    return 0
