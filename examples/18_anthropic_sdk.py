"""
18 · Anthropic SDK: record every messages.create() call.

  1. rl.instrument_anthropic() patches the Anthropic client; each messages.create() is
     recorded with its model, input/output tokens and latency.
  2. Calls inside rl.context() carry the end user and feature tag.
  3. Read the run back.

With ANTHROPIC_API_KEY set the calls go to Anthropic. Without it the client talks to a
local mock server that answers like the Messages API, so the example still
runs end to end (the instrumentation can't tell the difference).
The gateway is OpenAI-compatible; to put Anthropic models behind it, add an
`anthropic` route (23_providers_pricing) and call it as in 11_openai_sdk.

Docs: docs/instrumentation/python-sdk.mdx · Dashboard: /runs
"""

from __future__ import annotations

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import anthropic
from _common import BASE_URL, api_key, check, management, on_exit, run, step, suffix, wait_for
from runledger_sdk import RunLedger

MODEL = os.getenv("ANTHROPIC_MODEL", "claude-3-5-haiku-20241022")


class MockMessagesAPI(BaseHTTPRequestHandler):
    """Answers POST /v1/messages the way the Anthropic API does (no network, no key)."""

    def log_message(self, *_args: object) -> None:
        return

    def do_POST(self) -> None:  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)))
        data = json.dumps(
            {
                "id": "msg_example",
                "type": "message",
                "role": "assistant",
                "model": body["model"],
                "content": [{"type": "text", "text": "Paris is the capital of France."}],
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "usage": {"input_tokens": 18, "output_tokens": 9},
            }
        ).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def make_client() -> anthropic.Anthropic:
    if os.getenv("ANTHROPIC_API_KEY"):
        return anthropic.Anthropic()
    print("  (no ANTHROPIC_API_KEY: using a local mock of the Messages API)")
    server = ThreadingHTTPServer(("127.0.0.1", 0), MockMessagesAPI)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    on_exit("stop mock", server.shutdown)
    return anthropic.Anthropic(api_key="mock", base_url=f"http://127.0.0.1:{server.server_port}")


def main() -> None:
    s = management()
    tag = f"anthropic-example-{suffix()}"

    step("1. Instrument the Anthropic SDK")
    rl = RunLedger(api_key=api_key(), base_url=BASE_URL)
    rl.instrument_anthropic()
    client = make_client()

    step("2. A call inside a context")
    with rl.context(end_user_id="user-hana", feature_tag=tag):
        message = client.messages.create(
            model=MODEL,
            max_tokens=100,
            messages=[{"role": "user", "content": "What is the capital of France? One sentence."}],
        )
    print(f"  {message.content[0].text!r} ({message.usage.input_tokens} in / {message.usage.output_tokens} out)")
    rl.flush()

    step("3. Read the run")
    runs = wait_for(lambda: s.get("/runs", params={"feature_tag": tag}).json().get("items"), timeout=30)
    check(runs, f"no run recorded for {tag}")
    print(f"  run {runs[0]['id'][:8]} model={runs[0]['primary_model']} tokens={runs[0]['total_input_tokens']}/{runs[0]['total_output_tokens']}")


if __name__ == "__main__":
    run(main)
