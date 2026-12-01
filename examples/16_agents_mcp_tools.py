"""
16 · Agents, tools and MCP: register tools, govern MCP servers, record tool calls.

  1. Tool registry: register a tool with a policy ("allow" / "require_approval" /
     "block") and ask the runtime check what a call to it would get.
  2. MCP registry: register an MCP server, then allow-list two of its tools with tool
     policies scoped to the server (one evaluator for MCP calls, /tools/check and the
     gateway). Everything else on that server is blocked.
  3. SDK-side MCP tracking: rl.instrument_mcp(session) on an mcp.ClientSession records
     every call_tool() as a tool call on the current run. The MCP server here is a tiny
     in-process FastMCP server, so nothing needs to be installed beyond `mcp`.
  4. Optional: RunLedger's MCP gateway (set RUNLEDGER_MCP_URL, e.g.
     http://localhost:8206/mcp). Calls without an API key are refused; with one, memory
     tools are scoped to the key's workspace.

The RunLedger MCP server for Claude Desktop / Claude Code (list_runs, check_budget, …)
is set up with `runledger mcp-bridge`; see docs/integration-options-mcp.md.

Docs: docs/governance/tool-governance.mdx, docs/administration/mcp-registry.mdx,
      docs/agentic/agents.mdx · Dashboard: Tool Governance (/tool-registry), MCP Registry (/mcp-registry)
"""

from __future__ import annotations

import asyncio
import os

from _common import BASE_URL, api_key, check, expect, management, on_exit, run, step, suffix, wait_for
from mcp.server.fastmcp import FastMCP
from mcp.shared.memory import create_connected_server_and_client_session
from runledger_sdk import RunLedger

MCP_URL = os.getenv("RUNLEDGER_MCP_URL", "")


def tiny_mcp_server() -> FastMCP:
    server = FastMCP("orders")

    @server.tool()
    def lookup_order(order_id: str) -> str:
        """Look up an order's status."""
        return f"order {order_id}: shipped"

    @server.tool()
    def refund_order(order_id: str) -> str:
        """Refund an order."""
        return f"order {order_id}: refunded"

    return server


async def mcp_calls(rl: RunLedger, tag: str) -> str:
    async with create_connected_server_and_client_session(tiny_mcp_server()._mcp_server) as session:
        rl.instrument_mcp(session)
        tools = await session.list_tools()
        print(f"  tools on the server: {[t.name for t in tools.tools]}")
        # rl.task() opens the run; the instrumented session adds each call_tool to it.
        with rl.task("order-assistant", end_user_id="user-frank", feature_tag=tag) as task:
            result = await session.call_tool("lookup_order", {"order_id": "A-1001"})
            print(f"  lookup_order -> {result.content[0].text!r}")
            return task.run_id or ""


async def mcp_gateway(url: str, key: str) -> None:
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client

    async with streamablehttp_client(url, headers={"Authorization": f"Bearer {key}"}) as (r, w, _):
        async with ClientSession(r, w) as session:
            await session.initialize()
            tools = await session.list_tools()
            print(f"  MCP gateway tools: {[t.name for t in tools.tools][:8]}")


def main() -> None:
    s = management()
    tag = f"tools-example-{suffix()}"

    step("1. Tool registry and the runtime check")
    tool = f"delete_records_{suffix()}"
    expect(s.post("/tools/registry", json={"tool_name": tool, "policy": "block", "description": "Deletes customer records"}))
    on_exit("unregister tool", lambda: s.delete(f"/tools/registry/{tool}"))
    # The check answers 200 when the call may run and 403 (with the reason) when it may not.
    verdict = s.get(f"/tools/check/{tool}", params={"feature_tag": tag})
    print(f"  /tools/check/{tool} -> {verdict.status_code} {verdict.json().get('detail', verdict.json())}")
    check(verdict.status_code == 403, "a tool registered with policy 'block' should be refused")

    step("2. MCP registry with a per-server allow-list")
    server = expect(
        s.post(
            "/mcp-registry",
            json={
                "name": f"Orders MCP {suffix()}",
                "description": "Order lookups and refunds",
                "transport": "http",
                "url": "https://orders.example.internal/mcp",
                "auth_type": "bearer",
            },
        )
    )
    on_exit("delete MCP server", lambda: s.delete(f"/mcp-registry/{server['id']}"))
    for name, tool_name, action, priority in [
        ("allow lookup_order", "lookup_order", "allow", 10),
        ("block everything else", "*", "block", 1000),
    ]:
        policy = expect(
            s.post(
                "/tool-policies",
                json={
                    "name": f"{server['name']}: {name}",
                    "tool_name": tool_name,
                    "action": action,
                    "scope_type": "mcp_server",
                    "scope_id": server["id"],
                    "priority": priority,
                },
            )
        )
        on_exit(f"delete policy {name}", lambda pid=policy["id"]: s.delete(f"/tool-policies/{pid}"))
    servers = expect(s.get("/mcp-registry"))["items"]
    print(f"  {len(servers)} MCP server(s) registered; '{server['name']}' allows lookup_order only")

    step("3. Record MCP tool calls from your own agent (SDK)")
    rl = RunLedger(api_key=api_key(), base_url=BASE_URL)
    run_id = asyncio.run(mcp_calls(rl, tag))
    rl.flush()
    detail = wait_for(
        lambda: (r := s.get(f"/runs/{run_id}")).status_code == 200 and r.json(), timeout=30
    )
    check(detail, f"run {run_id} with the MCP tool call was not recorded")
    calls = detail.get("tool_calls") or []
    print(f"  run {run_id[:8]} recorded with {len(calls)} tool call(s)")

    step("4. RunLedger MCP gateway (optional)")
    if not MCP_URL:
        print("  skipped: set RUNLEDGER_MCP_URL (e.g. http://localhost:8206/mcp) to try it")
        return
    asyncio.run(mcp_gateway(MCP_URL, api_key()))


if __name__ == "__main__":
    run(main)
