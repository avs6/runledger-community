#!/usr/bin/env python3
"""A fast OpenAI-compatible mock provider for gateway benchmarks (stdlib asyncio).

Used by the gateway-e2e-bench CI job (bench/ci/compose.yml) and the Wave 5 measurement
spike (docs/review/rust-hot-path-spike/, which keeps its own copy).

Same answers as tests/e2e/helpers/mock_openai_provider.py (reply "pong", usage 7 + 3,
plain JSON or SSE when "stream": true), but built so the provider's own time is as
small and steady as possible: HTTP/1.1 keep-alive, every response written in one send,
no threads. Measured from the bench container (N = 1,000): 0.67 / 1.21 ms p50 / p99,
against 1.55 / 2.73 ms for the e2e helper (HTTP/1.0, a new connection per call).

``--delay-ms`` adds a fixed provider time (to model a real model call) and
``--stream-chunks`` sets how many content chunks a streamed answer has.

    python fast_mock_provider.py --port 11991
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
import uuid

PROMPT_TOKENS = 7
COMPLETION_TOKENS = 3


def _json_response(status: int, body: dict) -> bytes:
    data = json.dumps(body).encode()
    reason = {200: "OK", 404: "Not Found"}.get(status, "OK")
    return (
        f"HTTP/1.1 {status} {reason}\r\ncontent-type: application/json\r\n"
        f"content-length: {len(data)}\r\n\r\n"
    ).encode() + data


def _completion(model: str) -> dict:
    return {
        "id": f"chatcmpl-{uuid.uuid4().hex[:12]}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": "pong"},
                "finish_reason": "stop",
            }
        ],
        "usage": {
            "prompt_tokens": PROMPT_TOKENS,
            "completion_tokens": COMPLETION_TOKENS,
            "total_tokens": PROMPT_TOKENS + COMPLETION_TOKENS,
        },
    }


def _sse_body(model: str, chunks: int) -> bytes:
    cid = f"chatcmpl-{uuid.uuid4().hex[:12]}"
    events = [{"choices": [{"index": 0, "delta": {"role": "assistant", "content": "po"}}]}]
    events += [
        {"choices": [{"index": 0, "delta": {"content": "n"}}]} for _ in range(max(0, chunks - 2))
    ]
    events += [{"choices": [{"index": 0, "delta": {"content": "g"}, "finish_reason": "stop"}]}]
    events += [
        {
            "choices": [],
            "usage": {
                "prompt_tokens": PROMPT_TOKENS,
                "completion_tokens": COMPLETION_TOKENS,
                "total_tokens": PROMPT_TOKENS + COMPLETION_TOKENS,
            },
        }
    ]
    out = b""
    for e in events:
        out += f"data: {json.dumps({'id': cid, 'object': 'chat.completion.chunk', 'model': model, **e})}\n\n".encode()
    return out + b"data: [DONE]\n\n"


def _chunked(payload: bytes) -> bytes:
    return f"{len(payload):x}\r\n".encode() + payload + b"\r\n0\r\n\r\n"


async def handle(
    reader: asyncio.StreamReader, writer: asyncio.StreamWriter, args: argparse.Namespace
) -> None:
    try:
        while True:
            head = await reader.readuntil(b"\r\n\r\n")
            lines = head.decode("latin-1").split("\r\n")
            method, path, _ = lines[0].split(" ", 2)
            length = 0
            for line in lines[1:]:
                if line.lower().startswith("content-length:"):
                    length = int(line.split(":", 1)[1])
            body = await reader.readexactly(length) if length else b""
            if method == "POST" and path.rstrip("/").endswith("/chat/completions"):
                req = json.loads(body or b"{}")
                if args.delay_ms:
                    await asyncio.sleep(args.delay_ms / 1000)
                model = req.get("model") or "mock"
                if req.get("stream"):
                    writer.write(
                        b"HTTP/1.1 200 OK\r\ncontent-type: text/event-stream\r\n"
                        b"transfer-encoding: chunked\r\n\r\n"
                        + _chunked(_sse_body(model, args.stream_chunks))
                    )
                else:
                    writer.write(_json_response(200, _completion(model)))
            elif method == "GET":
                writer.write(_json_response(200, {"status": "ok"}))
            else:
                writer.write(_json_response(404, {"error": {"message": "not found"}}))
            await writer.drain()
    except (asyncio.IncompleteReadError, ConnectionError, ValueError):
        pass
    finally:
        writer.close()


async def main_async(args: argparse.Namespace) -> None:
    server = await asyncio.start_server(lambda r, w: handle(r, w, args), args.host, args.port)
    for sock in server.sockets:
        sock.setsockopt(__import__("socket").IPPROTO_TCP, __import__("socket").TCP_NODELAY, 1)
    print(f"fast mock provider on http://{args.host}:{args.port}/v1", flush=True)
    async with server:
        await server.serve_forever()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=11991)
    ap.add_argument("--delay-ms", type=float, default=0.0)
    ap.add_argument("--stream-chunks", type=int, default=3)
    asyncio.run(main_async(ap.parse_args()))


if __name__ == "__main__":
    main()
