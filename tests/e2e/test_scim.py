"""End-to-end verification of SCIM 2.0 provisioning (Wave 5.5 #18).

Replays what an identity provider (Okta, Entra ID, …) does against a running API, in a
throwaway org:

  1. The org admin creates a SCIM token (viewer by default, "Engineers" → editor); the
     raw token is shown once and only its prefix is listed afterwards.
  2. /scim/v2 refuses calls without a valid token; discovery endpoints answer.
  3. Users: create (201, Location), duplicate (409), filter by userName, get, PUT and
     PATCH name changes; the member appears in the org marked SCIM-managed.
  4. Groups: create "Engineers" with the user → an access group in the workspace and
     the user's workspace role becomes workspace_editor; removing them drops it back to
     viewer; a RunLedger-managed access group refuses SCIM changes (400 mutability).
  5. Deactivation: PATCH active=false suspends the org membership; true restores it.
  6. Deprovisioning: DELETE group and user → 404 afterwards, membership gone.
  7. Token admin: invalid role mappings are 422; revoking the token locks the IdP out.

The org is deleted at the end (set RUNLEDGER_E2E_KEEP=1 to keep it).

Usage:
    pytest tests/e2e/test_scim.py -m live   (needs a running stack; see conftest.py)
"""

from __future__ import annotations

import argparse
import os
import sys
import uuid
from typing import Any

import httpx
import pytest
from conftest import E2EConfig

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

PASSWORD = "verify-scim-pass-1"
SCIM_USER = "urn:ietf:params:scim:schemas:core:2.0:User"
SCIM_GROUP = "urn:ietf:params:scim:schemas:core:2.0:Group"
PATCH_OP = "urn:ietf:params:scim:api:messages:2.0:PatchOp"


class Check:
    def __init__(self) -> None:
        self.failures: list[str] = []
        self.passed = 0

    def __call__(self, ok: bool, label: str, detail: Any = "") -> bool:
        if ok:
            self.passed += 1
            print(f"  ✓ {label}")
        else:
            self.failures.append(label)
            print(f"  ✗ {label} {detail}")
        return ok


class _Abort(Exception):
    """A step failed in a way later steps depend on; skip to cleanup."""


class Api:
    def __init__(self, base_url: str) -> None:
        self.http = httpx.Client(base_url=base_url.rstrip("/"), timeout=30)

    def call(
        self, method: str, path: str, key: str | None = None, body: Any = None
    ) -> httpx.Response:
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        if path.startswith("/scim/v2") and body is not None:
            headers["Content-Type"] = "application/scim+json"
            return self.http.request(method, path, headers=headers, json=body)
        return self.http.request(method, path, headers=headers, json=body)


def _patch(*ops: dict[str, Any]) -> dict[str, Any]:
    return {"schemas": [PATCH_OP], "Operations": list(ops)}


def _role(resource: dict[str, Any]) -> str | None:
    roles = resource.get("roles") or []
    return roles[0]["value"] if roles else None


def run(args: argparse.Namespace) -> int:
    api = Api(args.base_url)
    check = Check()
    suffix = uuid.uuid4().hex[:8]
    org_name = f"Verify SCIM {suffix}"
    admin_email = f"scim-admin-{suffix}@verify.test"
    user_email = f"ada-{suffix}@verify.test"

    login = api.call(
        "POST", "/auth/login", body={"email": args.admin_email, "password": args.admin_password}
    )
    if login.status_code != 200:
        print(f"Platform admin sign-in failed ({login.status_code}): {login.text}")
        return 2
    platform_key = login.json()["api_key"]
    org: dict[str, Any] | None = None

    try:
        print("\n→ a throwaway org and its admin")
        created = api.call(
            "POST",
            "/org/tenants",
            platform_key,
            {"name": org_name, "admin_email": admin_email, "skip_verification": True},
        )
        if not check(created.status_code in (200, 201), "org created", created.text):
            raise _Abort
        org = created.json()
        first = api.call(
            "POST",
            "/auth/login",
            body={"email": admin_email, "password": org["temporary_password"]},
        ).json()
        admin = first["api_key"]
        changed = api.call(
            "PUT",
            "/users/me",
            admin,
            {"current_password": org["temporary_password"], "password": PASSWORD},
        )
        check(changed.status_code == 200, "org admin signed in", changed.text)

        print("\n→ SCIM token")
        bad = api.call(
            "POST",
            "/scim-tokens",
            admin,
            {"name": "Okta", "default_role": "org_admin"},
        )
        check(bad.status_code == 422, "a role a token can't assign is refused", bad.status_code)
        made = api.call(
            "POST",
            "/scim-tokens",
            admin,
            {
                "name": "Okta",
                "default_role": "viewer",
                "group_roles": {"Engineers": "workspace_editor"},
            },
        )
        if not check(made.status_code == 201, "token created", made.text):
            raise _Abort
        token_row = made.json()
        token = token_row["token"]
        check(token.startswith("rl_scim_"), "raw token returned once")
        check(token_row["scim_base_url"].endswith("/scim/v2"), "SCIM base URL returned")
        listed = api.call("GET", "/scim-tokens", admin).json()
        row = next((t for t in listed["items"] if t["id"] == token_row["id"]), {})
        check("token" not in row and row.get("token_prefix"), "list shows the prefix only")
        check("workspace_editor" in listed.get("roles", []), "assignable roles listed")

        print("\n→ authentication and discovery")
        check(api.call("GET", "/scim/v2/Users").status_code == 401, "no token → 401")
        check(
            api.call("GET", "/scim/v2/Users", "rl_scim_wrong").status_code == 401,
            "unknown token → 401",
        )
        check(
            api.call("GET", "/scim/v2/Users", admin).status_code == 401,
            "a session key is not a SCIM token",
        )
        spc = api.call("GET", "/scim/v2/ServiceProviderConfig", token)
        check(
            spc.status_code == 200 and spc.json()["patch"]["supported"] is True,
            "ServiceProviderConfig",
            spc.text,
        )
        check(
            spc.headers.get("content-type", "").startswith("application/scim+json"),
            "answers in application/scim+json",
        )
        types = api.call("GET", "/scim/v2/ResourceTypes", token).json()
        check({r["id"] for r in types["Resources"]} == {"User", "Group"}, "ResourceTypes")
        check(api.call("GET", "/scim/v2/Schemas", token).json()["totalResults"] == 2, "Schemas")

        print("\n→ users")
        new_user = {
            "schemas": [SCIM_USER],
            "userName": user_email,
            "externalId": f"00u{suffix}",
            "name": {"givenName": "Ada", "familyName": "Lovelace"},
            "emails": [{"value": user_email, "primary": True}],
            "active": True,
        }
        made_user = api.call("POST", "/scim/v2/Users", token, new_user)
        if not check(made_user.status_code == 201, "user provisioned (201)", made_user.text):
            raise _Abort
        user = made_user.json()
        uid = user["id"]
        check(made_user.headers.get("location", "").endswith(f"/Users/{uid}"), "Location header")
        check(user["externalId"] == f"00u{suffix}" and user["active"] is True, "attributes kept")
        check(_role(user) == "viewer", "default role: viewer", user.get("roles"))
        dup = api.call("POST", "/scim/v2/Users", token, new_user)
        check(
            dup.status_code == 409 and dup.json().get("scimType") == "uniqueness",
            "duplicate → 409 uniqueness",
            dup.text,
        )
        found = api.call("GET", f'/scim/v2/Users?filter=userName eq "{user_email}"', token).json()
        check(
            found["totalResults"] == 1 and found["Resources"][0]["id"] == uid, "filter userName"
        )
        none = api.call("GET", '/scim/v2/Users?filter=userName eq "nobody@x.test"', token).json()
        check(none["totalResults"] == 0, "filter with no match → empty list")
        badf = api.call("GET", '/scim/v2/Users?filter=title co "x"', token)
        check(badf.status_code == 400, "unsupported filter → 400 invalidFilter", badf.text)
        check(api.call("GET", f"/scim/v2/Users/{uid}", token).status_code == 200, "get user")
        put = api.call(
            "PUT",
            f"/scim/v2/Users/{uid}",
            token,
            {**new_user, "name": {"givenName": "Augusta", "familyName": "King"}},
        )
        check(
            put.status_code == 200 and put.json()["displayName"] == "Augusta King",
            "PUT replaces the name",
            put.text,
        )
        renamed = api.call(
            "PATCH",
            f"/scim/v2/Users/{uid}",
            token,
            _patch({"op": "replace", "path": "name.givenName", "value": "Ada"}),
        )
        check(renamed.json().get("displayName") == "Ada King", "PATCH name.givenName", renamed.text)
        members = api.call("GET", "/org/members", admin).json()
        mine = next((m for m in members if m["user_id"] == uid), {})
        check(mine.get("scim_managed") is True, "org member marked SCIM-managed", mine)

        print("\n→ groups drive the workspace role")
        made_group = api.call(
            "POST",
            "/scim/v2/Groups",
            token,
            {"schemas": [SCIM_GROUP], "displayName": "Engineers", "members": [{"value": uid}]},
        )
        if not check(made_group.status_code == 201, "group provisioned", made_group.text):
            raise _Abort
        gid = made_group.json()["id"]
        check([m["value"] for m in made_group.json()["members"]] == [uid], "member listed")
        groups = api.call("GET", "/access-groups", admin).json()["items"]
        ag = next((g for g in groups if g["id"] == gid), {})
        check(
            ag.get("scim_managed") is True and ag.get("member_count") == 1,
            "it is a SCIM-managed access group in the workspace",
            ag,
        )
        check(
            _role(api.call("GET", f"/scim/v2/Users/{uid}", token).json()) == "workspace_editor",
            "Engineers → workspace_editor",
        )
        removed = api.call(
            "PATCH",
            f"/scim/v2/Groups/{gid}",
            token,
            _patch({"op": "remove", "path": f'members[value eq "{uid}"]'}),
        )
        check(removed.status_code == 200 and removed.json()["members"] == [], "member removed")
        check(
            _role(api.call("GET", f"/scim/v2/Users/{uid}", token).json()) == "viewer",
            "role back to viewer",
        )
        added = api.call(
            "PATCH",
            f"/scim/v2/Groups/{gid}",
            token,
            _patch({"op": "add", "path": "members", "value": [{"value": uid}]}),
        )
        check(len(added.json().get("members", [])) == 1, "member added back with PATCH add")
        local = api.call("POST", "/access-groups", admin, {"name": f"Local {suffix}"})
        check(local.status_code == 201, "a RunLedger-managed access group", local.text)
        refused = api.call(
            "PATCH",
            f"/scim/v2/Groups/{local.json()['id']}",
            token,
            _patch({"op": "add", "path": "members", "value": [{"value": uid}]}),
        )
        check(
            refused.status_code == 400 and refused.json().get("scimType") == "mutability",
            "SCIM can't change a RunLedger-managed group",
            refused.text,
        )
        by_name = api.call("GET", '/scim/v2/Groups?filter=displayName eq "Engineers"', token)
        check(by_name.json()["totalResults"] == 1, "filter displayName")

        print("\n→ deactivation")
        off = api.call(
            "PATCH",
            f"/scim/v2/Users/{uid}",
            token,
            _patch({"op": "replace", "path": "active", "value": False}),
        )
        check(off.status_code == 200 and off.json()["active"] is False, "active=false", off.text)
        members = api.call("GET", "/org/members", admin).json()
        mine = next((m for m in members if m["user_id"] == uid), {})
        check(mine.get("status") == "suspended", "org membership suspended", mine)
        on = api.call(
            "PATCH",
            f"/scim/v2/Users/{uid}",
            token,
            _patch({"op": "replace", "value": {"active": True}}),
        )
        check(on.json().get("active") is True, "active=true restores it", on.text)

        print("\n→ deprovisioning")
        check(
            api.call("DELETE", f"/scim/v2/Groups/{gid}", token).status_code == 204, "group deleted"
        )
        check(
            api.call("GET", f"/scim/v2/Groups/{gid}", token).status_code == 404, "group gone (404)"
        )
        check(
            _role(api.call("GET", f"/scim/v2/Users/{uid}", token).json()) == "viewer",
            "deleting the group re-derives the role",
        )
        check(api.call("DELETE", f"/scim/v2/Users/{uid}", token).status_code == 204, "user deleted")
        gone = api.call("GET", f"/scim/v2/Users/{uid}", token)
        check(
            gone.status_code == 404 and gone.json().get("schemas") == [
                "urn:ietf:params:scim:api:messages:2.0:Error"
            ],
            "user gone (404, SCIM error)",
            gone.text,
        )
        members = api.call("GET", "/org/members", admin).json()
        check(all(m["user_id"] != uid for m in members), "org membership removed")

        print("\n→ token admin")
        upd = api.call(
            "PUT",
            f"/scim-tokens/{token_row['id']}",
            admin,
            {"group_roles": {"Admins": "workspace_admin"}},
        )
        check(
            upd.status_code == 200 and upd.json()["group_roles"] == {"Admins": "workspace_admin"},
            "role mapping updated",
            upd.text,
        )
        check(
            upd.json().get("last_used_at") is not None, "last use recorded", upd.json()
        )
        bad_upd = api.call(
            "PUT", f"/scim-tokens/{token_row['id']}", admin, {"default_role": "owner"}
        )
        check(bad_upd.status_code == 422, "invalid default role → 422", bad_upd.status_code)
        check(
            api.call("DELETE", f"/scim-tokens/{token_row['id']}", admin).status_code == 204,
            "token revoked",
        )
        check(
            api.call("GET", "/scim/v2/Users", token).status_code == 401,
            "a revoked token is refused",
        )
    except _Abort:
        print("  ! aborted after a failed prerequisite step")
    finally:
        if org is not None and not args.keep:
            api.call(
                "DELETE", f"/org/tenants/{org['id']}", platform_key, {"confirmation": org_name}
            )

    print(f"\n{check.passed} passed, {len(check.failures)} failed")
    for label in check.failures:
        print(f"  FAILED: {label}")
    return 1 if check.failures else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base-url", default="http://127.0.0.1:8201")
    parser.add_argument("--admin-email", default="admin@runledger.local")
    parser.add_argument("--admin-password", default="runledger")
    parser.add_argument(
        "--keep",
        action="store_true",
        default=os.getenv("RUNLEDGER_E2E_KEEP") == "1",
        help="Keep the test org afterwards.",
    )
    return parser


@pytest.mark.live
def test_scim(e2e: E2EConfig) -> None:
    assert run(e2e.args(build_parser())) == 0, "a check failed: see the captured output"
