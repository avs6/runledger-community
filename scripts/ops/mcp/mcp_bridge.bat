@echo off
rem Launches the stdio MCP bridge with the repo virtualenv (uv sync --all-packages).
rem Without a repo checkout, use "runledger mcp-bridge" from the Python SDK instead.
"%~dp0..\..\..\.venv\Scripts\python.exe" -u "%~dp0mcp_stdio_bridge.py" %*
