"""
33 · Access: organization, people, sessions, access groups and API keys.

  1. The organization at a glance: profile, workspaces, members.
  2. Invite a teammate and give them this workspace. First sign-in forces a password
     change (PUT /users/me), then they can list their own sessions.
  3. Dashboard sessions: a short-lived session key (15 minutes) plus a refresh token.
     The refresh token is not a bearer key; POST /auth/refresh trades it for a new key;
     sign-out revokes every key the session minted. (_common.Session does this for every
     example.) Long-running automation should use an API key instead.
  4. An access group with the teammate in it — the unit budgets and analytics can be
     scoped to (see 40_budgets).
  5. API keys: a key limited to the ingest scope can send telemetry but is refused by
     the gateway; edit it, then revoke it (401 from then on).
  6. Suspend the teammate (their session stops working on the next request),
     reactivate, remove, and read the org audit log.

Docs: docs/administration/organizations.mdx, docs/administration/users.mdx,
      docs/administration/authentication.mdx, docs/administration/access-groups.mdx,
      docs/administration/api-keys.mdx · Dashboard: Admin › Organization / Users / Access Groups, API Keys (/api-keys)
"""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
from _common import BASE_URL, GATEWAY_URL, Session, check, expect, management, on_exit, run, step, suffix


def bearer(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


def main() -> None:
    s = management()
    workspace_id = s.login["workspace_id"]

    step("1. The organization")
    profile = expect(s.get("/org/profile"))
    workspaces = expect(s.get("/org/workspaces"))
    members = expect(s.get("/org/members"))
    print(f"  {profile.get('name')}: {len(workspaces)} workspace(s), {len(members)} member(s)")

    step("2. Invite a teammate into this workspace")
    email = f"teammate-{suffix()}@example.com"
    member = expect(s.post("/org/members/invite", json={"email": email, "role": "org_member", "skip_verification": True}))
    user_id = member["user_id"]
    on_exit("remove teammate", lambda: s.delete(f"/org/members/{user_id}"))
    expect(s.post(f"/org/workspaces/{workspace_id}/members", json={"user_id": user_id, "role": "member"}))
    print(f"  invited {email} ({member['status']}); temporary password returned once")
    mate = Session(email, member["temporary_password"])
    print(f"  first sign-in: must_change_password={mate.login['must_change_password']}")
    new_password = f"Teammate-{suffix()}-pass1"
    expect(mate.put("/users/me", json={"current_password": member["temporary_password"], "password": new_password}))
    mate = Session(email, new_password)
    print(f"  password changed; {len(expect(mate.get('/auth/sessions')))} live session(s)")

    step("3. Session key + refresh token")
    expires = datetime.fromisoformat(mate.login["access_expires_at"])
    print(f"  key valid ~{(expires - datetime.now(UTC)).total_seconds() / 60:.0f} min; session until {mate.login['refresh_expires_at']}")
    as_bearer = httpx.get(f"{BASE_URL}/auth/me", headers=bearer(mate.refresh_token), timeout=30).status_code
    print(f"  refresh token used as a bearer key -> {as_bearer}")
    check(as_bearer == 401, "the refresh token must not work as a bearer key")
    old_key = mate.session_key
    mate.refresh()
    print(f"  refreshed: new key works -> {mate.get('/auth/me').status_code}")

    step("4. An access group")
    group = expect(s.post("/access-groups", json={"name": f"support-team-{suffix()}", "description": "Support agents"}))
    on_exit("delete access group", lambda: s.delete(f"/access-groups/{group['id']}"))
    expect(s.post(f"/access-groups/{group['id']}/members", json={"user_id": user_id}))
    print(f"  {group['name']}: {len(expect(s.get(f'/access-groups/{group['id']}/members')))} member(s)")

    step("5. A scoped API key: edit, use, revoke")
    key = expect(s.post("/settings/api-keys", json={"name": f"ingest-only-{suffix()}", "scopes": ["ingest"]}))
    on_exit("revoke key", lambda: s.delete(f"/settings/api-keys/{key['id']}"))
    expect(s.put(f"/settings/api-keys/{key['id']}", json={"name": "collector (ingest only)", "owner_reference": "otel-collector"}))
    ingest = httpx.post(f"{BASE_URL}/ingest/v1/batch", headers=bearer(key["key"]), json={"events": []}, timeout=30)
    gw = httpx.post(
        f"{GATEWAY_URL}/gateway/chat/completions",
        headers=bearer(key["key"]),
        json={"model": "any", "messages": [{"role": "user", "content": "hi"}]},
        timeout=30,
    )
    print(f"  ingest -> {ingest.status_code}; gateway -> {gw.status_code} (no gateway scope)")
    check(gw.status_code == 403, "a key without the gateway scope should be refused by the gateway")
    keys = expect(s.get("/settings/api-keys"))
    print(f"  {len(keys)} key(s) in the workspace; revoking {key['key_prefix']}…")
    expect(s.delete(f"/settings/api-keys/{key['id']}"), 200, 204)
    revoked = httpx.post(f"{BASE_URL}/ingest/v1/batch", headers=bearer(key["key"]), json={"events": []}, timeout=30)
    print(f"  revoked key -> {revoked.status_code}")
    check(revoked.status_code == 401, "a revoked key must stop working")
    # Several keys at once (the API Keys page's bulk Revoke): per-item results.
    spare = [expect(s.post("/settings/api-keys", json={"name": f"spare-{i}-{suffix()}", "scopes": ["ingest"]})) for i in (1, 2)]
    for k in spare:
        on_exit("revoke spare key", lambda kid=k["id"]: s.delete(f"/settings/api-keys/{kid}"))
    found = expect(s.get("/settings/api-keys", params={"q": "spare-", "sort": "name", "dir": "asc"}))
    bulk = expect(s.post("/settings/api-keys/bulk", json={"ids": [k["id"] for k in spare], "action": "revoke"}))
    print(f"  search 'spare-': {len(found)} key(s); bulk revoke -> {len(bulk['updated'])} revoked, {len(bulk['failed'])} failed")
    check(len(bulk["updated"]) == 2 and not bulk["failed"], "bulk revoke should revoke both spare keys")

    step("6. Suspend, reactivate, remove; the org audit log")
    expect(s.put(f"/org/members/{user_id}/status", json={"status": "suspended"}))
    print(f"  suspended: teammate's session -> {mate.get('/auth/me').status_code}")
    expect(s.put(f"/org/members/{user_id}/status", json={"status": "active"}))
    mate.close()
    expect(s.delete(f"/org/members/{user_id}"), 200, 204)
    print(f"  removed; their old key -> {httpx.get(f'{BASE_URL}/auth/me', headers=bearer(old_key), timeout=30).status_code}")
    for row in expect(s.get("/org/audit-log", params={"limit": 5})):
        print(f"  {row['created_at'][:19]} {row['action']}")


if __name__ == "__main__":
    run(main)
