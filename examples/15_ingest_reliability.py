"""
15 · Reliable ingest without the SDK: idempotent batches, dead letters, signed webhooks.

  1. Send a batch to /ingest/v1/batch with client ids (run_id, tool_call_id) so a client
     retry is applied once. The X-RunLedger-Workflow header attributes the run.
  2. Dead letters: events the pipeline could not apply, with the error. Replay them once
     the cause is fixed (POST /ingest/v1/dead-letters/replay) or discard them.
  3. The same events from a tool that can only fire webhooks: signed with the workspace's
     own secret and a single-use nonce; a replayed nonce is refused.

Docs: docs/ingest-api.mdx · Dashboard: /runs
"""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from datetime import UTC, datetime

import httpx
from _common import (
    BASE_URL,
    check,
    data_plane,
    expect,
    management,
    run,
    step,
    suffix,
    wait_for,
)


def now() -> str:
    return datetime.now(UTC).isoformat()


def main() -> None:
    s = management()
    ingest = data_plane()
    tag = f"ingest-example-{suffix()}"
    run_id = str(uuid.uuid4())
    events = [
        {"event_type": "run_start", "run_id": run_id, "started_at": now(), "feature_tag": tag},
        {
            "event_type": "tool_call",
            "run_id": run_id,
            "tool_call_id": str(uuid.uuid4()),
            "tool_name": "kb_search",
            "status": "success",
        },
        {"event_type": "run_end", "run_id": run_id, "status": "succeeded", "ended_at": now()},
    ]

    step("1. Idempotent batch, sent twice as a client retry would")
    for attempt in (1, 2):
        body = expect(
            ingest.post("/ingest/v1/batch", json={"events": events}, headers={"X-RunLedger-Workflow": tag}),
            200,
            202,
        )
        print(f"  attempt {attempt}: {body}")
    found = wait_for(lambda: (r := s.get(f"/runs/{run_id}")).status_code == 200 and r.json(), timeout=30)
    check(found, f"run {run_id} was not recorded")
    print(f"  one run {run_id[:8]} status={found['status']}")

    step("2. Dead letters")
    dead = expect(s.get("/ingest/v1/dead-letters"))
    print(f"  {dead['total']} pending dead letter(s)")
    for item in dead["items"][:3]:
        print(f"    {item['event_type']} run={item['run_id']} error={item['error'][:80]}")

    step("3. Signed webhook with a single-use nonce")
    secret = expect(s.get("/ingest/v1/signing-secret"))
    workspace_id = secret["workspace_id"]
    signed_run = str(uuid.uuid4())
    payload = json.dumps(
        {
            "workspace_id": workspace_id,
            "events": [{"event_type": "run_start", "run_id": signed_run, "started_at": now(), "feature_tag": tag}],
        }
    ).encode()
    timestamp, nonce = now(), uuid.uuid4().hex
    signature = hmac.new(
        secret["secret"].encode(),
        f"{workspace_id}.{timestamp}.{nonce}.".encode() + payload,
        hashlib.sha256,
    ).hexdigest()
    headers = {
        "Content-Type": "application/json",
        "X-RunLedger-Timestamp": timestamp,
        "X-RunLedger-Nonce": nonce,
        "X-RunLedger-Signature": signature,
    }
    # No bearer token: the signature is the credential.
    first = httpx.post(f"{BASE_URL}/ingest/v1/signed", headers=headers, content=payload, timeout=30)
    replay = httpx.post(f"{BASE_URL}/ingest/v1/signed", headers=headers, content=payload, timeout=30)
    print(f"  signed webhook: {first.status_code}; replayed nonce: {replay.status_code}")
    check(first.status_code in (200, 202), f"signed ingest refused: {first.text[:200]}")
    check(replay.status_code == 409, f"replayed nonce should be 409, got {replay.status_code}")


if __name__ == "__main__":
    run(main)
