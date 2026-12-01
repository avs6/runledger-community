"""
14 · OpenTelemetry in: traces (OpenInference and GenAI conventions) and token metrics.

No RunLedger SDK in the request path: anything that speaks OTLP/HTTP can send to
/v1/traces and /v1/metrics with the workspace API key as a bearer token (directly, or
from an OpenTelemetry Collector's otlphttp exporter).

  1. Traces: a standard OTel TracerProvider with RunLedgerOTLPExporter as an extra
     exporter. One agent → LLM → tool trace in OpenInference attributes, one LLM span
     in OTel GenAI attributes. runledger.feature_tag on the resource attributes the
     runs to a workflow (runledger.workflow works too).
  2. Read the runs those traces became.
  3. Metrics: GenAI token-usage counters (what Claude Code and other OTel-instrumented
     agents emit) and the reported-vs-recorded token coverage.
  4. Unpriced models: calls whose model has no price yet (add one in 23_providers_pricing).

With openinference-instrumentation-openai installed, OpenAIInstrumentor().instrument(
tracer_provider=provider) produces the same LLM spans automatically.

Docs: docs/otlp.md, docs/openinference.md, docs/collector.md · Dashboard: /runs
"""

from __future__ import annotations

import time

import httpx
from _common import BASE_URL, api_key, check, expect, management, run, step, suffix, wait_for
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from runledger_sdk import RunLedgerOTLPExporter


def token_metrics(tag: str, input_tokens: int, output_tokens: int) -> dict:
    """One OTLP/JSON metrics request: delta token counts by type."""
    now = str(time.time_ns())

    def point(value: int, kind: str) -> dict:
        return {
            "asInt": str(value),
            "timeUnixNano": now,
            "attributes": [{"key": "gen_ai.token.type", "value": {"stringValue": kind}}],
        }

    return {
        "resourceMetrics": [
            {
                "resource": {
                    "attributes": [
                        {"key": "service.name", "value": {"stringValue": "support-bot"}},
                        {"key": "runledger.feature_tag", "value": {"stringValue": tag}},
                    ]
                },
                "scopeMetrics": [
                    {
                        "metrics": [
                            {
                                "name": "gen_ai.client.token.usage",
                                "unit": "{token}",
                                "sum": {
                                    "aggregationTemporality": 1,  # delta
                                    "isMonotonic": True,
                                    "dataPoints": [
                                        point(input_tokens, "input"),
                                        point(output_tokens, "output"),
                                    ],
                                },
                            }
                        ]
                    }
                ],
            }
        ]
    }


def main() -> None:
    s = management()
    tag = f"otel-example-{suffix()}"

    step("1. Export OTel spans to RunLedger")
    provider = TracerProvider(
        resource=Resource.create({"service.name": "support-bot", "runledger.feature_tag": tag})
    )
    exporter = RunLedgerOTLPExporter(api_key=api_key(), base_url=BASE_URL)
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    tracer = provider.get_tracer("examples.otel")

    # OpenInference: AGENT → LLM + TOOL
    with tracer.start_as_current_span("support-agent") as agent:
        agent.set_attribute("openinference.span.kind", "AGENT")
        agent.set_attribute("session.id", f"session-{tag}")
        agent.set_attribute("user.id", "user-erin")
        with tracer.start_as_current_span("ChatCompletion") as llm:
            llm.set_attribute("openinference.span.kind", "LLM")
            llm.set_attribute("llm.provider", "openai")
            llm.set_attribute("llm.model_name", "gpt-4o-mini")
            llm.set_attribute("llm.token_count.prompt", 320)
            llm.set_attribute("llm.token_count.completion", 48)
        with tracer.start_as_current_span("lookup_order") as tool:
            tool.set_attribute("openinference.span.kind", "TOOL")
            tool.set_attribute("tool.name", "lookup_order")
            tool.set_attribute("tool.parameters", '{"order_id": "A-1001"}')

    # OTel GenAI semantic conventions
    with tracer.start_as_current_span("chat claude-haiku") as span:
        span.set_attribute("gen_ai.system", "anthropic")
        span.set_attribute("gen_ai.request.model", "claude-3-5-haiku-20241022")
        span.set_attribute("gen_ai.usage.input_tokens", 200)
        span.set_attribute("gen_ai.usage.output_tokens", 85)
    provider.force_flush()
    print("2 traces exported to /v1/traces")

    step("2. The runs those traces became")
    runs = wait_for(
        lambda: (items := s.get("/runs", params={"feature_tag": tag}).json().get("items"))
        and len(items) >= 2
        and items,
        timeout=40,
    )
    check(runs, f"the traces never became runs for {tag} (is the ingest worker running?)")
    for r in runs:
        print(f"  run {r['id'][:8]} model={r['primary_model']} tokens={r['total_input_tokens']}/{r['total_output_tokens']}")

    step("3. OTLP token metrics, reported vs recorded")
    resp = httpx.post(
        f"{BASE_URL}/v1/metrics",
        headers={"Authorization": f"Bearer {api_key()}"},
        json=token_metrics(tag, 1200, 300),
        timeout=30,
    )
    expect(resp, 200, 202)
    usage = expect(s.get("/v1/metrics/usage", params={"days": 1}))
    reported = usage["reported"]["input_tokens"] + usage["reported"]["output_tokens"]
    recorded = usage["recorded"]["input_tokens"] + usage["recorded"]["output_tokens"]
    print(f"  tokens reported by metrics: {reported}, recorded as runs: {recorded}, coverage {usage['token_coverage_pct']}%")

    step("4. Models with no price yet")
    unpriced = expect(s.get("/providers/pricing/unpriced", params={"days": 30}))
    print(f"  {unpriced['unpriced_calls']} unpriced calls ({unpriced['unpriced_pct']}% of calls)")
    for model in unpriced["items"][:5]:
        print(f"    {model}")


if __name__ == "__main__":
    run(main)
