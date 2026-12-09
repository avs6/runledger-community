"""
66 · SCIM 2.0 provisioning: what an identity provider does to your org.

Okta, Entra ID, OneLogin and other identity providers create, update and remove members
over SCIM. This example plays the identity provider against /scim/v2:

  1. Create a SCIM token (org admin): members land in this workspace as viewers, and
     members of the SCIM group "Platform engineers" become editors.
  2. Discovery: ServiceProviderConfig, as the IdP's "test connection" calls it.
  3. Provision a user, find it by userName (how IdPs match existing accounts).
  4. Push a group with the user in it: it becomes an access group in the workspace and
     the user's role becomes workspace_editor.
  5. Deactivate the user (active=false) and deprovision them (DELETE).
  6. Revoke the token: the IdP is locked out.

Docs: docs/governance/scim.mdx
Dashboard: /settings (Organization › SCIM provisioning), /access-groups (SCIM badge)
"""

from __future__ import annotations

import httpx
from _common import BASE_URL, check, expect, management, on_exit, run, step, suffix

PATCH = "urn:ietf:params:scim:api:messages:2.0:PatchOp"


def main() -> None:
    s = management()
    tag = suffix()

    step("1. A SCIM token")
    made = expect(
        s.post(
            "/scim-tokens",
            json={
                "name": f"Example IdP {tag}",
                "default_role": "viewer",
                "group_roles": {f"Platform engineers {tag}": "workspace_editor"},
            },
        ),
        201,
    )
    on_exit("revoke the SCIM token", lambda: s.delete(f"/scim-tokens/{made['id']}"))
    print(f"  base URL: {made['scim_base_url']}  token: {made['token_prefix']}… (shown once)")
    idp = httpx.Client(
        base_url=f"{BASE_URL}/scim/v2",
        headers={"Authorization": f"Bearer {made['token']}"},
        timeout=30,
    )

    step("2. Discovery")
    spc = expect(idp.get("/ServiceProviderConfig"))
    print(f"  patch={spc['patch']['supported']} filter={spc['filter']['supported']}")

    step("3. Provision a user")
    email = f"grace-{tag}@example.com"
    user = expect(
        idp.post(
            "/Users",
            json={
                "schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"],
                "userName": email,
                "externalId": f"00u{tag}",
                "name": {"givenName": "Grace", "familyName": "Hopper"},
                "active": True,
            },
        ),
        201,
    )
    uid = user["id"]
    on_exit("deprovision the user", lambda: idp.delete(f"/Users/{uid}"))
    print(f"  {user['userName']} → role {user['roles'][0]['value']}")
    found = expect(idp.get("/Users", params={"filter": f'userName eq "{email}"'}))
    check(found["totalResults"] == 1, "found by userName")

    step("4. Push a group")
    group = expect(
        idp.post(
            "/Groups",
            json={
                "schemas": ["urn:ietf:params:scim:schemas:core:2.0:Group"],
                "displayName": f"Platform engineers {tag}",
                "members": [{"value": uid}],
            },
        ),
        201,
    )
    on_exit("delete the group", lambda: idp.delete(f"/Groups/{group['id']}"))
    role = expect(idp.get(f"/Users/{uid}"))["roles"][0]["value"]
    print(f"  access group {group['displayName']} ({len(group['members'])} member) → role {role}")
    check(role == "workspace_editor", "the mapped group raised the role")

    step("5. Deactivate, then deprovision")
    off = expect(
        idp.patch(
            f"/Users/{uid}",
            json={"schemas": [PATCH], "Operations": [{"op": "replace", "path": "active", "value": False}]},
        )
    )
    print(f"  active={off['active']} (signed out, membership suspended)")
    expect(idp.delete(f"/Groups/{group['id']}"), 204)
    expect(idp.delete(f"/Users/{uid}"), 204)
    check(idp.get(f"/Users/{uid}").status_code == 404, "user deprovisioned")

    step("6. Revoke the token")
    expect(s.delete(f"/scim-tokens/{made['id']}"), 204)
    check(idp.get("/Users").status_code == 401, "the IdP is locked out")
    print("  done")


if __name__ == "__main__":
    run(main)
