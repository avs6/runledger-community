# End-to-end verification

One pytest module per product area. Each replays what a user or integrator does through
the public API, web app and gateway, and asserts every step.

| Marker   | Needs                                                   | Run with             |
|----------|---------------------------------------------------------|----------------------|
| `live`   | a running stack: API, Celery workers (default and ingest queues) and beat, web, gateway-rs | `make verify` |
| `inproc` | a throwaway Postgres and Redis (`DATABASE_URL`, `REDIS_URL`) | `make verify-inproc` |

The live tests create throwaway orgs, keys, routes and runs and delete them afterwards,
but they still write data. Run them only against a stack you own. They refuse non-local
hosts unless `RUNLEDGER_E2E_ALLOW_REMOTE=1`.

## Configuration

| Variable | Default | Purpose |
|----------|---------|---------|
| `RUNLEDGER_E2E_API_URL` | `http://localhost:8201` | control-plane API |
| `RUNLEDGER_E2E_WEB_URL` | `http://localhost:3201` | web app (BFF proxy, redirects, API docs) |
| `RUNLEDGER_E2E_GATEWAY_URL` | unset | gateway-rs; gateway checks are skipped without it |
| `RUNLEDGER_E2E_GATEWAY_ALIAS` | unset | route alias for the live gateway calls |
| `RUNLEDGER_E2E_ADMIN_EMAIL` / `_PASSWORD` | `admin@runledger.local` / `runledger` | platform admin (the development bootstrap admin) |
| `RUNLEDGER_E2E_ADMIN_SECRET` | `ADMIN_SECRET`, then `.env` | internal endpoints (bootstrap, provider execute) |
| `RUNLEDGER_E2E_MOCK_PROVIDER_PORT` | unset | start [the mock provider](helpers/mock_openai_provider.py) on this port (or use the one already there) and make real gateway calls |
| `RUNLEDGER_E2E_KEEP` | unset | `1` keeps what the tests create, to inspect it in the UI |

For the gateway checks that need a successful provider call, point the gateway's
`OLLAMA_BASE_URL` at the mock, for example `http://host.docker.internal:11990/v1`, and set
`RUNLEDGER_E2E_MOCK_PROVIDER_PORT=11990`.

```bash
make verify                                   # all live areas
uv run pytest tests/e2e/test_budgets.py -v    # one area
DATABASE_URL=... REDIS_URL=... uv run pytest tests/e2e -m inproc --bench   # gateway hot path + p50/p99
```

A failing test prints every check with ✓ or ✗; the failed ones are listed at the end of
the captured output.
