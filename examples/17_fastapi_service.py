"""
17 · A FastAPI service: one run per request, context carried across services.

  1. The front-door service opens a run per request with rl.task(), attributed to the
     caller's user and session headers.
  2. It calls a downstream service with rl.propagation_headers(); the downstream
     service restores the context with RunLedger.from_headers() and records its work
     (a span and a model call) on the same run.
  3. Read the run back: one run, spans from both services.

Both services run in-process here (FastAPI's TestClient) so the example is
self-contained; in production they are separate deployments and the headers travel
over HTTP. The model call is recorded by hand; in a real service you'd send it through
the gateway (11_openai_sdk) or instrument the client with rl.instrument().

Run either app for real with:  uvicorn 17_fastapi_service:frontdoor --port 8080

Docs: docs/instrumentation/python-sdk.mdx · Dashboard: /runs
"""

from __future__ import annotations

from contextlib import asynccontextmanager

from _common import BASE_URL, api_key, check, management, run, step, suffix, wait_for
from fastapi import FastAPI, Header, Request
from fastapi.testclient import TestClient
from pydantic import BaseModel
from runledger_sdk import RunLedger, get_run_id

rl = RunLedger(api_key=api_key(), base_url=BASE_URL)
TAG = f"fastapi-example-{suffix()}"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    yield
    rl.flush()  # send anything still buffered when the service stops


class ChatRequest(BaseModel):
    message: str


# ── Downstream service ────────────────────────────────────────────────────────
summariser = FastAPI(title="summariser", lifespan=lifespan)


@summariser.post("/summarise")
def summarise(body: ChatRequest, request: Request) -> dict:
    with RunLedger.from_headers(dict(request.headers)):
        helper = rl.agent_helper()
        span = helper.record_span(run_id=get_run_id(), name="summarise", span_type="llm")
        helper.record_model_call(
            run_id=get_run_id(),
            span_id=span,
            provider="openai",
            model="gpt-4o-mini",
            input_tokens=180,
            output_tokens=24,
            latency_ms=420,
            cost_usd="0.0003",
        )
        return {"summary": body.message[:40], "run_id": get_run_id()}


summariser_client = TestClient(summariser)

# ── Front-door service ────────────────────────────────────────────────────────
frontdoor = FastAPI(title="frontdoor", lifespan=lifespan)


@frontdoor.post("/chat")
def chat(
    body: ChatRequest,
    x_user_id: str | None = Header(default=None),
    x_session_id: str | None = Header(default=None),
) -> dict:
    with rl.task("chat-api", end_user_id=x_user_id or "anonymous", session_id=x_session_id, feature_tag=TAG) as task:
        rl.agent_helper().record_span(run_id=task.run_id, name="route-request", span_type="chain")
        downstream = summariser_client.post(
            "/summarise", json=body.model_dump(), headers=rl.propagation_headers()
        ).json()
        return {"answer": f"Summary: {downstream['summary']}", "run_id": task.run_id, "downstream_run_id": downstream["run_id"]}


def main() -> None:
    s = management()

    step("1-2. Two requests through the front door")
    with TestClient(frontdoor) as client:
        results = [
            client.post(
                "/chat",
                json={"message": text},
                headers={"X-User-Id": "user-gina", "X-Session-Id": f"session-{TAG}"},
            ).json()
            for text in ["My card was charged twice for the same order", "How do I export invoices?"]
        ]
    for r in results:
        print(f"  {r['answer']!r} run={r['run_id'][:8]}")
        check(r["run_id"] == r["downstream_run_id"], "the downstream service should continue the same run")
    rl.flush()

    step("3. One run per request, spans from both services")
    run_id = results[0]["run_id"]
    detail = wait_for(lambda: (r := s.get(f"/runs/{run_id}")).status_code == 200 and r.json(), timeout=30)
    check(detail, f"run {run_id} was not recorded")
    graph = s.get(f"/runs/{run_id}/graph").json()
    names = [n.get("label") for n in graph.get("nodes", [])]
    print(f"  run {run_id[:8]}: end user {detail.get('end_user_id')}, spans {names}")


if __name__ == "__main__":
    run(main)
