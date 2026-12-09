#!/usr/bin/env python3
"""A tiny OpenAI-compatible provider for gateway end-to-end checks (stdlib only).

Answers ``POST /v1/chat/completions`` (plain and ``"stream": true``) with a fixed reply
and fixed usage, so a local stack can exercise paths that need a successful provider
call (real-token TPM, cost caps, finalize) without a model or an API key. Point a local
provider at it, e.g. for ``ollama`` routes::

    python tests/e2e/helpers/mock_openai_provider.py --port 11990
    OLLAMA_BASE_URL=http://127.0.0.1:11990/v1 uvicorn runledger_api.main:app ...

Usage reported on every call: ``prompt_tokens`` = PROMPT_TOKENS, ``completion_tokens`` =
COMPLETION_TOKENS (see --help). Never use it outside local testing.

``GET /v1/_received?model=<model>`` returns the request bodies received for that model
(newest last, at most RECEIVED_MAX), so a check can assert exactly what the gateway
forwarded (for example that Headroom's cache mode resends a byte-stable prefix).
"""

from __future__ import annotations

import argparse
import functools
import json
import threading
import time
import uuid
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

PROMPT_TOKENS = 7
COMPLETION_TOKENS = 3
REPLY = "pong"
RECEIVED_MAX = 200
_received: deque[dict] = deque(maxlen=RECEIVED_MAX)
_received_lock = threading.Lock()


@functools.cache
def _tsa():  # noqa: ANN202
    try:  # imported by the e2e fixtures (tests/e2e on sys.path)
        from helpers.mock_tsa import MockTSA  # noqa: PLC0415
    except ImportError:  # run as a script (CI, examples): its own folder is on sys.path
        from mock_tsa import MockTSA  # noqa: PLC0415

    return MockTSA()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args: object) -> None:  # keep test output quiet
        return

    def _json(self, status: int, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802
        url = urlparse(self.path)
        if url.path.rstrip("/").endswith("/_received"):
            model = (parse_qs(url.query).get("model") or [None])[0]
            with _received_lock:
                items = [b for b in _received if model is None or b.get("model") == model]
            self._json(200, {"items": items})
            return
        if self.path.rstrip("/").endswith("/models"):
            self._json(200, {"object": "list", "data": [{"id": "llama3", "object": "model"}]})
        else:
            self._json(200, {"status": "ok"})

    def do_POST(self) -> None:  # noqa: N802
        if self.path.rstrip("/").endswith("/tsr"):
            # An RFC 3161 Time-Stamping Authority for the ledger's external anchor
            # (Wave 5.5 #17): point LEDGER_TSA_URL at http://<host>:<port>/tsr.
            length = int(self.headers.get("content-length") or 0)
            try:
                answer = _tsa().build_response(self.rfile.read(length))
            except Exception:  # noqa: BLE001
                self.send_response(400)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("content-type", "application/timestamp-reply")
            self.send_header("content-length", str(len(answer)))
            self.end_headers()
            self.wfile.write(answer)
            return
        if self.path.rstrip("/").endswith("/v1/moderations"):
            # An OpenAI-style moderation endpoint for partner guardrails: flags any input
            # that contains FLAG-ME. Recorded under model "__moderation__" with the auth.
            length = int(self.headers.get("content-length") or 0)
            req = json.loads(self.rfile.read(length) or b"{}")
            inputs = req.get("input") or []
            inputs = [inputs] if isinstance(inputs, str) else list(inputs)
            with _received_lock:
                _received.append(
                    {
                        "model": "__moderation__",
                        "input": inputs,
                        "authorization": self.headers.get("authorization"),
                    }
                )
            results = [
                {
                    "flagged": "FLAG-ME" in str(text),
                    "categories": {"harassment": "FLAG-ME" in str(text)},
                }
                for text in inputs
            ]
            self._json(200, {"id": f"modr-{uuid.uuid4().hex[:8]}", "results": results})
            return
        if not self.path.rstrip("/").endswith("/chat/completions"):
            self._json(404, {"error": {"message": "not found"}})
            return
        length = int(self.headers.get("content-length") or 0)
        req = json.loads(self.rfile.read(length) or b"{}")
        with _received_lock:
            _received.append(req)
        model = req.get("model") or "llama3"
        cid = f"chatcmpl-{uuid.uuid4().hex[:12]}"
        usage = {
            "prompt_tokens": PROMPT_TOKENS,
            "completion_tokens": COMPLETION_TOKENS,
            "total_tokens": PROMPT_TOKENS + COMPLETION_TOKENS,
        }
        if not req.get("stream"):
            self._json(
                200,
                {
                    "id": cid,
                    "object": "chat.completion",
                    "created": int(time.time()),
                    "model": model,
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": REPLY},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": usage,
                },
            )
            return
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.end_headers()
        chunks = [
            {"choices": [{"index": 0, "delta": {"role": "assistant", "content": REPLY}}]},
            {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
            {"choices": [], "usage": usage},
        ]
        for chunk in chunks:
            body = {"id": cid, "object": "chat.completion.chunk", "model": model, **chunk}
            self.wfile.write(f"data: {json.dumps(body)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=11990)
    args = parser.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"mock OpenAI provider on http://{args.host}:{args.port}/v1", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
