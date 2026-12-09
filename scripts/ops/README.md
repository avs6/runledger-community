# Operator tools

Small tools for running a RunLedger deployment. Each one is run directly; none of them
seeds demo data.

| Tool | What it does |
|------|--------------|
| [`backup.py`](backup.py) | Back up or restore the control-plane Postgres (and the memory DB) to S3-compatible storage. The same code as the dashboard's backup jobs (`runledger_api.services.pg_backup`). |
| [`restore.sh`](restore.sh) | Restore any subset of the stores written by the Helm backup CronJob: control plane, memory DB, Qdrant, Kùzu, skills. |
| [`bench/run_benchmark.py`](bench/run_benchmark.py) | Drive a workload through the gateway, optionally against a direct provider, and print overhead and throughput (`--processes` splits high concurrency across client processes). |
| [`bench/gateway_e2e_bench.py`](bench/gateway_e2e_bench.py) | End-to-end gateway overhead (Python and Rust decision engines; non-streamed, streamed, exact-cache hit) and req/s per API core against the throwaway stack in [`bench/ci/compose.yml`](bench/ci/compose.yml), with thresholds; the CI job gateway-e2e-bench. [`bench/fast_mock_provider.py`](bench/fast_mock_provider.py) is its provider. |
| [`bench/report.py`](bench/report.py) | Print the gateway's stored benchmark comparison per alias. |
| [`mcp/validate_mcp_connection.py`](mcp/validate_mcp_connection.py) | Check the MCP endpoint's handshake and that the control-plane tools are listed. |
| [`mcp/mcp_stdio_bridge.py`](mcp/mcp_stdio_bridge.py), [`mcp/mcp_bridge.bat`](mcp/mcp_bridge.bat) | Thin wrappers around `runledger mcp-bridge` (Python SDK) for configs that launch the file. |
| [`kafka_consumer.py`](kafka_consumer.py) | Tail the Kafka/Redpanda export topic from the local `runledger-redpanda` container. |

```bash
# Back up (network pg_dump with DATABASE_URL, upload to the configured bucket)
cd apps/api && DATABASE_URL=postgresql://runledger:...@localhost:5432/runledger \
    uv run python ../../scripts/ops/backup.py backup

# Restore from the Helm CronJob's bucket
S3_BUCKET=s3://my-bucket/runledger-backups DATABASE_URL=... ./scripts/ops/restore.sh --control-plane

# Gateway overhead
python scripts/ops/bench/run_benchmark.py --base-url http://localhost:8210 --api-key rl_... --alias chat
python scripts/ops/bench/report.py --base-url http://localhost:8201 --api-key rl_... --days 7

# MCP
python scripts/ops/mcp/validate_mcp_connection.py --endpoint http://localhost:8201/mcp --api-key rl_...
runledger mcp-bridge            # stdio bridge for IDEs (pip install runledger-sdk)

# Kafka export
python scripts/ops/kafka_consumer.py --offset start
```

Each tool prints its full options with `--help` (`restore.sh` documents them in its
header).

## Where the rest went

- **Verification** lives in [`tests/e2e/`](../../tests/e2e/README.md): `make verify` runs it
  against a running stack.
- **Demo material** (scenarios, labs, traffic generators, the simulator) lives in the
  separate `runledger-demo` repository. It drives a normal RunLedger install through its
  public APIs only.
