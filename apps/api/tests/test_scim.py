"""SCIM 2.0 helpers (Wave 5.5 #18): filters, paging, PATCH values, role config, tokens.
The Users / Groups flows run end to end in tests/e2e/test_scim.py."""

from __future__ import annotations

import pytest

from runledger_api.services import scim


def test_filter_eq() -> None:
    allowed = {"username": "userName", "externalid": "externalId"}
    assert scim.parse_filter('userName eq "a@b.co"', allowed) == ("userName", "a@b.co")
    assert scim.parse_filter('externalId eq "00u1\\"x"', allowed) == ("externalId", '00u1"x')
    assert scim.parse_filter(None, allowed) is None
    for bad in ('userName co "a"', 'title eq "x"', "userName eq a"):
        with pytest.raises(scim.ScimError) as exc:
            scim.parse_filter(bad, allowed)
        assert exc.value.status == 400 and exc.value.scim_type == "invalidFilter"


def test_page() -> None:
    assert scim.page(None, None) == (0, scim.MAX_PAGE)
    assert scim.page(11, 5) == (10, 5)
    assert scim.page(0, 10_000) == (0, scim.MAX_PAGE)
    assert scim.page(1, 0) == (0, 0)  # count=0: totalResults only


def test_patch_values() -> None:
    assert scim._patch_value("active", False) == {"active": False}
    assert scim._patch_value("active", "False") == {"active": False}
    assert scim._patch_value("name.givenName", "Ada") == {"name": {"givenName": "Ada"}}
    assert scim._patch_value('emails[type eq "work"].value', "a@b.co") == {
        "emails": [{"value": "a@b.co", "primary": True}]
    }
    assert scim._patch_value(None, {"active": True}) == {"active": True}
    assert scim._patch_value("phoneNumbers", "1") == {}


def test_email_from_payload() -> None:
    assert scim._email_from({"userName": "Ada@Example.COM"}) == "ada@example.com"
    assert (
        scim._email_from({"userName": "ada", "emails": [{"value": "x@y.z", "primary": True}]})
        == "x@y.z"
    )
    with pytest.raises(scim.ScimError):
        scim._email_from({"userName": "ada"})


def test_role_config_and_tokens() -> None:
    scim.validate_role_config("viewer", {"Admins": "workspace_admin"})
    with pytest.raises(ValueError):
        scim.validate_role_config("org_admin", {})
    with pytest.raises(ValueError):
        scim.validate_role_config("viewer", {"x": "member"})  # legacy alias is not assignable
    raw, prefix = scim.new_token()
    assert raw.startswith(scim.TOKEN_PREFIX) and raw.startswith(prefix)
    assert scim.hash_token(raw) != raw and len(scim.hash_token(raw)) == 64


def test_error_body() -> None:
    body = scim.ScimError(409, "taken", "uniqueness").body()
    assert body == {
        "schemas": [scim.SCHEMA_ERROR],
        "status": "409",
        "detail": "taken",
        "scimType": "uniqueness",
    }
