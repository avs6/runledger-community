#!/usr/bin/env python3
"""Proxy a local stdio MCP client to RunLedger's streamable HTTP MCP endpoint.

Thin wrapper around ``runledger mcp-bridge`` from the Python SDK, kept so existing
client configs that launch this file keep working. New setups should run
``runledger mcp-bridge`` directly (``pip install runledger-sdk``).

Environment:
  RUNLEDGER_BASE_URL         defaults to http://localhost:8201
  RUNLEDGER_API_KEY          workspace-scoped RunLedger API key
  RUNLEDGER_MCP_HOST_HEADER  e.g. "localhost:8201" when RunLedger runs elsewhere
"""

from __future__ import annotations

import json
import os
import sys

try:
    from runledger_sdk.mcp_bridge import JSONRPC_SERVER_ERROR, McpBridge, jsonrpc_error
except ImportError:
    print("runledger-sdk is not installed: pip install runledger-sdk", file=sys.stderr)
    raise SystemExit(1) from None


def main() -> int:
    api_key = os.getenv("RUNLEDGER_API_KEY", "")
    if not api_key:
        error = jsonrpc_error(0, JSONRPC_SERVER_ERROR, "RUNLEDGER_API_KEY is required")
        print(json.dumps(error), flush=True)
        return 1
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(line_buffering=True)
    bridge = McpBridge(
        os.getenv("RUNLEDGER_BASE_URL", "http://localhost:8201"),
        api_key,
        host_header=os.getenv("RUNLEDGER_MCP_HOST_HEADER") or None,
    )
    try:
        bridge.run(sys.stdin, sys.stdout)
    finally:
        bridge.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
