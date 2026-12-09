"""
41 · Billing close: a signed, verifiable statement for a period.

  1. Open a billing period (a past month that has no period yet).
  2. Add an adjustment (a credit), preview the breakdown and reconcile it: provider-call
     totals vs the daily usage roll-up, orphaned and duplicate calls.
  3. Close it: the snapshot is signed with the workspace signing key.
  4. Export it as signed JSON and verify the signature twice — online
     (POST /billing/verify) and offline with the signing key and HMAC-SHA256.
  5. The daily cost ledger: generate a hash-chained snapshot and verify it, then read it the
     way an org admin or auditor does (FinOps › Ledger): the tenant view across workspaces.
  6. An external anchor: an RFC 3161 trusted timestamp for the sealed day (LEDGER_TSA_URL).
  7. Reopen and delete the example period (a real close would stay closed).

Docs: docs/finops/billing.mdx, docs/finops/ledger.mdx · Dashboard: FinOps › Billing, FinOps › Ledger
"""

from __future__ import annotations

import calendar
import hashlib
import hmac
import json
import random
from datetime import UTC, date, datetime, timedelta

from _common import check, expect, management, on_exit, run, step


def open_period(s) -> dict:
    """A free past month: periods can't overlap, so try a few until one is free."""
    for _ in range(20):
        year, month = random.randint(2015, 2023), random.randint(1, 12)
        start, end = date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])
        resp = s.post("/billing/periods", json={"period_start": str(start), "period_end": str(end)})
        if resp.status_code != 409:
            return expect(resp)
    raise RuntimeError("no free month found for an example billing period")


def main() -> None:
    s = management()

    step("1. Open a billing period")
    period = open_period(s)
    pid = period["id"]
    on_exit("delete period", lambda: s.delete(f"/billing/periods/{pid}"))
    print(f"  period {period['period_start']} .. {period['period_end']}")

    step("2. Adjust, preview, reconcile")
    adj = expect(s.post(f"/billing/periods/{pid}/adjustments", json={"adjustment_type": "credit", "amount_usd": "1.00", "description": "example credit"}))
    on_exit("delete adjustment", lambda: s.delete(f"/billing/periods/{pid}/adjustments/{adj['id']}"))
    preview = expect(s.get(f"/billing/periods/{pid}/breakdown"))
    print(f"  gross ${preview['gross_cost_usd']}, net ${preview['net_cost_usd']}")
    rec = expect(s.get(f"/billing/periods/{pid}/reconciliation"))
    print(f"  reconciliation {rec['status']}: calls ${rec['provider_calls_sum']} vs roll-up ${rec['usage_daily_sum']} (Δ {rec['delta_pct']}%)")

    step("3. Close and sign")
    snapshot = expect(s.post(f"/billing/periods/{pid}/close"))
    print(f"  closed, signed with key {snapshot['signing_key_id']}")
    on_exit("reopen period", lambda: s.post(f"/billing/periods/{pid}/reopen", json={"reason": "example clean-up"}))

    step("4. Export and verify the signature")
    signed = expect(s.get(f"/billing/periods/{pid}/export", params={"format": "signed_json"}))
    payload = {k: v for k, v in signed.items() if k not in ("signature", "signing_key_id")}
    online = expect(
        s.post("/billing/verify", json={"payload": payload, "signature": signed["signature"], "signing_key_id": signed["signing_key_id"]})
    )
    key = expect(s.get("/billing/signing-key"))["key"]
    offline = hmac.new(key.encode(), json.dumps(payload, sort_keys=True, default=str).encode(), hashlib.sha256).hexdigest()
    print(f"  valid online: {online['valid']}, offline: {offline == signed['signature']}")
    check(online["valid"] and offline == signed["signature"], "the signed export should verify")

    step("5. The daily cost ledger")
    yesterday = (datetime.now(UTC) - timedelta(days=1)).date().isoformat()
    snap = expect(s.post("/ledger/snapshots/generate", params={"snapshot_date": yesterday}))
    print(f"  {snap['snapshot_date']}: ${float(snap['total_cost_usd']):.4f} over {snap['call_count']} calls, hash {snap['hash'][:16]}… (prev {str(snap['prev_hash'])[:16]})")
    verify = expect(s.get(f"/ledger/verify/{snap['snapshot_date']}"))
    print(f"  verify: status={verify['status']} hash match={verify['match']} chain ok={verify['chain_ok']}")
    check(verify["match"] and verify["chain_ok"], "the ledger snapshot should verify")
    latest = expect(s.get("/ledger/closure-summary")).get("latest_closed_period") or {}
    print(f"  latest closed period: {latest.get('period_start')} .. {latest.get('period_end')}")
    # The org's view (FinOps › Ledger): every workspace in scope, anchor coverage, verify any day.
    status = expect(s.get("/ledger/tenant/anchor-status"))
    tenant = expect(s.get("/ledger/tenant/snapshots", params={"workspace_id": snap["workspace_id"], "limit": 5}))
    again = expect(s.get(f"/ledger/tenant/verify/{snap['workspace_id']}/{snap['snapshot_date']}"))
    print(f"  tenant ledger: scope {status['scope']}, {len(status['workspaces'])} workspace(s), {tenant['total']} sealed day(s) here, verify {again['status']}")
    check(any(t["snapshot_date"] == snap["snapshot_date"] for t in tenant["items"]), "the sealed day should be in the tenant ledger")

    step("6. External anchor: a trusted timestamp (needs LEDGER_TSA_URL on the server)")
    stamped = s.post(f"/ledger/snapshots/{snap['snapshot_date']}/timestamp")
    if stamped.status_code == 409:
        print("  skipped: the server has no LEDGER_TSA_URL")
    else:
        stamped_snap = expect(stamped)
        print(f"  timestamped at {stamped_snap['tsa_time']} by {stamped_snap['tsa_signer']}")
        exported = expect(s.get(f"/ledger/snapshots/{snap['snapshot_date']}/timestamp"))
        print(f"  export: digest {exported['digest_sha256'][:16]}…, token {len(exported['token_b64'])} base64 chars")
        print("  offline: openssl ts -verify -data payload.json -in token.tsr -token_in -CAfile tsa-ca.pem")
        check(expect(s.get(f"/ledger/verify/{snap['snapshot_date']}")).get("timestamp_ok") is True, "the timestamp should verify")


if __name__ == "__main__":
    run(main)
