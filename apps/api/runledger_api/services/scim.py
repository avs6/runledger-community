"""SCIM 2.0 provisioning (Wave 5.5 #18): RFC 7643 resources and RFC 7644 operations
mapped onto RunLedger's own primitives.

- A SCIM **User** is an org member (``TenantUser``) with a membership in the token's
  workspace (``WorkspaceUser``). ``id`` is the RunLedger user id; ``userName`` is the
  email; ``externalId`` is kept on the org membership. ``active: false`` suspends the
  org and workspace memberships and signs the user out; DELETE removes them. The
  ``users`` row itself is kept (runs, audit and approvals point at it) and is
  deactivated only when this org alone owns the identity.
- A SCIM **Group** is an access group in the token's workspace (``scim_managed``), so
  group membership drives what access groups already drive: guardrail profiles, IP ACL
  scopes, spend budgets and observability filters.
- **Roles**: a member's workspace role is the highest role that the token's
  ``group_roles`` maps one of their SCIM groups to, else the token's ``default_role``.
  It is recomputed whenever their groups change.

The identity provider is the source of truth for what it provisions: manual edits to a
SCIM-managed access group are overwritten by its next sync.
"""

from __future__ import annotations

import hashlib
import re
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import structlog
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from runledger_api.models.access_groups import AccessGroup, AccessGroupMember
from runledger_api.models.scim import ScimToken
from runledger_api.models.tenant import (
    MemberStatusEnum,
    TenantRoleEnum,
    TenantUser,
    User,
    WorkspaceRoleEnum,
    WorkspaceUser,
)
from runledger_api.services.passwords import hash_password_async

log = structlog.get_logger()

SCHEMA_USER = "urn:ietf:params:scim:schemas:core:2.0:User"
SCHEMA_GROUP = "urn:ietf:params:scim:schemas:core:2.0:Group"
SCHEMA_LIST = "urn:ietf:params:scim:api:messages:2.0:ListResponse"
SCHEMA_PATCH = "urn:ietf:params:scim:api:messages:2.0:PatchOp"
SCHEMA_ERROR = "urn:ietf:params:scim:api:messages:2.0:Error"
SCHEMA_SPC = "urn:ietf:params:scim:schemas:core:2.0:ServiceProviderConfig"
SCHEMA_RESOURCE_TYPE = "urn:ietf:params:scim:schemas:core:2.0:ResourceType"
SCHEMA_SCHEMA = "urn:ietf:params:scim:schemas:core:2.0:Schema"

TOKEN_PREFIX = "rl_scim_"
# Roles a token may assign, lowest first.
ASSIGNABLE_ROLES = ("viewer", "workspace_contributor", "workspace_editor", "workspace_admin")
_RANK = {role: i for i, role in enumerate(ASSIGNABLE_ROLES)}
MAX_PAGE = 200


class ScimError(Exception):
    """An error answered in the SCIM error format (RFC 7644 §3.12)."""

    def __init__(self, status: int, detail: str, scim_type: str | None = None) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail
        self.scim_type = scim_type

    def body(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "schemas": [SCHEMA_ERROR],
            "status": str(self.status),
            "detail": self.detail,
        }
        if self.scim_type:
            out["scimType"] = self.scim_type
        return out


# ── Tokens ────────────────────────────────────────────────────────────────────


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def new_token() -> tuple[str, str]:
    """(raw token, display prefix)."""
    raw = TOKEN_PREFIX + secrets.token_urlsafe(32)
    return raw, raw[: len(TOKEN_PREFIX) + 4]


async def resolve_token(db: AsyncSession, raw: str) -> ScimToken | None:
    if not raw.startswith(TOKEN_PREFIX):
        return None
    token = (
        await db.execute(select(ScimToken).where(ScimToken.token_hash == hash_token(raw)))
    ).scalar_one_or_none()
    if token is None or token.revoked_at is not None:
        return None
    return token


def validate_role_config(default_role: str, group_roles: dict[str, Any]) -> None:
    """Raise ValueError unless every role is one a token may assign."""
    for role in (default_role, *group_roles.values()):
        if role not in _RANK:
            raise ValueError(
                f"'{role}' is not a workspace role a SCIM token can assign "
                f"({', '.join(ASSIGNABLE_ROLES)})"
            )


# ── Filters and paging ───────────────────────────────────────────────────────

_FILTER = re.compile(r'^\s*([A-Za-z][\w.]*)\s+eq\s+"((?:[^"\\]|\\.)*)"\s*$')


def parse_filter(text: str | None, allowed: dict[str, str]) -> tuple[str, str] | None:
    """``attr eq "value"`` (what identity providers send to match accounts) →
    (canonical attribute, value). ``allowed`` maps lower-case SCIM attribute names to
    canonical keys. Anything else is ``invalidFilter`` (400)."""
    if not text:
        return None
    match = _FILTER.match(text)
    if not match or match.group(1).lower() not in allowed:
        raise ScimError(
            400,
            f'Unsupported filter; use one of: {", ".join(sorted(allowed))} eq "value"',
            "invalidFilter",
        )
    return allowed[match.group(1).lower()], match.group(2).replace('\\"', '"')


def page(start_index: int | None, count: int | None) -> tuple[int, int]:
    """(offset, limit) from SCIM's 1-based startIndex and count."""
    start = max(1, start_index or 1)
    limit = MAX_PAGE if count is None else max(0, min(count, MAX_PAGE))
    return start - 1, limit


def list_response(resources: list[dict[str, Any]], total: int, offset: int) -> dict[str, Any]:
    return {
        "schemas": [SCHEMA_LIST],
        "totalResults": total,
        "startIndex": offset + 1,
        "itemsPerPage": len(resources),
        "Resources": resources,
    }


# ── Resources ─────────────────────────────────────────────────────────────────


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


@dataclass
class Member:
    user: User
    org: TenantUser
    workspace: WorkspaceUser | None


def user_resource(m: Member, base_url: str) -> dict[str, Any]:
    name = m.user.full_name or ""
    given, _, family = name.partition(" ")
    active = m.org.status == MemberStatusEnum.active and (
        m.workspace is None or m.workspace.status == MemberStatusEnum.active
    )
    out: dict[str, Any] = {
        "schemas": [SCHEMA_USER],
        "id": str(m.user.id),
        "userName": m.user.email,
        "displayName": name or None,
        "name": {
            "formatted": name or None,
            "givenName": given or None,
            "familyName": family or None,
        },
        "emails": [{"value": m.user.email, "type": "work", "primary": True}],
        "active": active,
        "meta": {
            "resourceType": "User",
            "created": _iso(m.org.created_at),
            "location": f"{base_url}/Users/{m.user.id}",
        },
    }
    if m.org.scim_external_id:
        out["externalId"] = m.org.scim_external_id
    if m.workspace is not None:
        out["roles"] = [{"value": str(m.workspace.role), "primary": True}]
    return out


def group_resource(
    group: AccessGroup, members: list[tuple[uuid.UUID, str]], base_url: str
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "schemas": [SCHEMA_GROUP],
        "id": str(group.id),
        "displayName": group.name,
        "members": [
            {"value": str(uid), "display": email, "$ref": f"{base_url}/Users/{uid}"}
            for uid, email in members
        ],
        "meta": {
            "resourceType": "Group",
            "created": _iso(group.created_at),
            "lastModified": _iso(group.updated_at),
            "location": f"{base_url}/Groups/{group.id}",
        },
    }
    if group.scim_external_id:
        out["externalId"] = group.scim_external_id
    return out


# ── Users ─────────────────────────────────────────────────────────────────────


async def member(db: AsyncSession, token: ScimToken, user_id: uuid.UUID) -> Member:
    row = (
        await db.execute(
            select(User, TenantUser)
            .join(TenantUser, TenantUser.user_id == User.id)
            .where(User.id == user_id, TenantUser.tenant_id == token.tenant_id)
        )
    ).first()
    if row is None:
        raise ScimError(404, f"User {user_id} not found")
    wu = (
        await db.execute(
            select(WorkspaceUser).where(
                WorkspaceUser.user_id == user_id, WorkspaceUser.workspace_id == token.workspace_id
            )
        )
    ).scalar_one_or_none()
    return Member(user=row[0], org=row[1], workspace=wu)


async def list_members(
    db: AsyncSession, token: ScimToken, flt: tuple[str, str] | None, offset: int, limit: int
) -> tuple[list[Member], int]:
    stmt = (
        select(User, TenantUser)
        .join(TenantUser, TenantUser.user_id == User.id)
        .where(TenantUser.tenant_id == token.tenant_id, User.is_platform_admin.is_(False))
    )
    if flt is not None:
        attr, value = flt
        if attr == "userName":
            stmt = stmt.where(func.lower(User.email) == value.lower())
        elif attr == "externalId":
            stmt = stmt.where(TenantUser.scim_external_id == value)
        elif attr == "id":
            try:
                stmt = stmt.where(User.id == uuid.UUID(value))
            except ValueError:
                return [], 0
    total = int(
        (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one() or 0
    )
    rows = (await db.execute(stmt.order_by(User.email).offset(offset).limit(limit))).all()
    ids = [r[0].id for r in rows]
    wus = {
        wu.user_id: wu
        for wu in (
            await db.execute(
                select(WorkspaceUser).where(
                    WorkspaceUser.workspace_id == token.workspace_id,
                    WorkspaceUser.user_id.in_(ids),
                )
            )
        ).scalars()
    }
    return [Member(user=u, org=tu, workspace=wus.get(u.id)) for u, tu in rows], total


def _email_from(payload: dict[str, Any]) -> str:
    """The account email: ``userName`` when it is one, else the primary email."""
    user_name = str(payload.get("userName") or "").strip()
    if "@" in user_name:
        return user_name.lower()
    emails = payload.get("emails") or []
    primary = next((e for e in emails if isinstance(e, dict) and e.get("primary")), None)
    chosen = primary or next((e for e in emails if isinstance(e, dict)), None)
    value = str((chosen or {}).get("value") or "").strip()
    if "@" not in value:
        raise ScimError(
            400, "userName (or a primary email) must be an email address", "invalidValue"
        )
    return value.lower()


def _full_name(payload: dict[str, Any]) -> str | None:
    name = payload.get("name") if isinstance(payload.get("name"), dict) else {}
    formatted = (name or {}).get("formatted")
    if formatted:
        return str(formatted)
    parts = [(name or {}).get("givenName"), (name or {}).get("familyName")]
    joined = " ".join(str(p) for p in parts if p)
    return joined or (str(payload["displayName"]) if payload.get("displayName") else None)


async def effective_role(db: AsyncSession, token: ScimToken, user_id: uuid.UUID) -> str:
    """The highest role a mapped SCIM group gives the user, else the default."""
    mapped = token.group_roles or {}
    best = token.default_role
    if mapped:
        names = (
            await db.execute(
                select(AccessGroup.name)
                .join(AccessGroupMember, AccessGroupMember.group_id == AccessGroup.id)
                .where(
                    AccessGroup.workspace_id == token.workspace_id,
                    AccessGroup.scim_managed.is_(True),
                    AccessGroupMember.user_id == user_id,
                )
            )
        ).scalars()
        for name in names:
            role = mapped.get(name)
            if role in _RANK and _RANK[role] > _RANK.get(best, 0):
                best = role
    return best


async def sync_role(db: AsyncSession, token: ScimToken, user_id: uuid.UUID) -> None:
    wu = (
        await db.execute(
            select(WorkspaceUser).where(
                WorkspaceUser.user_id == user_id, WorkspaceUser.workspace_id == token.workspace_id
            )
        )
    ).scalar_one_or_none()
    if wu is None:
        return
    role = WorkspaceRoleEnum(await effective_role(db, token, user_id))
    if wu.role != role:
        from runledger_api.services.tenancy import log_audit  # noqa: PLC0415

        log_audit(
            db,
            actor_user_id=None,
            scope_type="workspace",
            scope_id=token.workspace_id,
            tenant_id=token.tenant_id,
            action="scim.user.role_changed",
            target_user_id=user_id,
            old_value=str(wu.role),
            new_value=str(role),
        )
        wu.role = role


async def create_user(db: AsyncSession, token: ScimToken, payload: dict[str, Any]) -> Member:
    """Provision a user (or adopt an existing account with that email)."""
    from runledger_api.services.tenancy import log_audit  # noqa: PLC0415

    email = _email_from(payload)
    active = payload.get("active", True) is not False
    user = (
        await db.execute(select(User).where(func.lower(User.email) == email))
    ).scalar_one_or_none()
    if user is not None and user.is_platform_admin:
        raise ScimError(409, "A platform admin can't be provisioned over SCIM", "uniqueness")
    if user is None:
        user = User(
            email=email,
            full_name=_full_name(payload) or email.split("@")[0],
            # Signs in through the identity provider (OIDC); the password is a random
            # one nobody is told, until the member sets their own through a reset.
            password_hash=await hash_password_async(secrets.token_urlsafe(32)),
            is_active=True,
            email_verified=True,  # the identity provider vouches for the address
        )
        db.add(user)
        await db.flush()
    tu = (
        await db.execute(
            select(TenantUser).where(
                TenantUser.user_id == user.id, TenantUser.tenant_id == token.tenant_id
            )
        )
    ).scalar_one_or_none()
    if tu is not None and tu.scim_managed:
        raise ScimError(409, f"User {email} is already provisioned", "uniqueness")
    if tu is None:
        tu = TenantUser(
            tenant_id=token.tenant_id,
            user_id=user.id,
            role=TenantRoleEnum.org_member,
            created_at=datetime.now(UTC),
        )
        db.add(tu)
    tu.scim_managed = True
    tu.scim_external_id = payload.get("externalId") or tu.scim_external_id
    tu.status = MemberStatusEnum.active if active else MemberStatusEnum.suspended
    wu = (
        await db.execute(
            select(WorkspaceUser).where(
                WorkspaceUser.user_id == user.id, WorkspaceUser.workspace_id == token.workspace_id
            )
        )
    ).scalar_one_or_none()
    if wu is None:
        wu = WorkspaceUser(
            workspace_id=token.workspace_id,
            user_id=user.id,
            role=WorkspaceRoleEnum(token.default_role),
        )
        db.add(wu)
    wu.status = MemberStatusEnum.active if active else MemberStatusEnum.suspended
    await db.flush()
    await sync_role(db, token, user.id)
    log_audit(
        db,
        actor_user_id=None,
        scope_type="tenant",
        scope_id=token.tenant_id,
        action="scim.user.provisioned",
        target_user_id=user.id,
        new_value=f"token:{token.name}",
    )
    return Member(user=user, org=tu, workspace=wu)


async def set_active(db: AsyncSession, token: ScimToken, m: Member, active: bool) -> None:
    """Suspend or restore a member: the org membership and every workspace membership
    in this org; suspending also signs them out of the org's workspaces."""
    from runledger_api.services.sessions import (  # noqa: PLC0415
        is_tenant_managed_user,
        revoke_user_sessions,
        tenant_workspace_ids,
    )
    from runledger_api.services.tenancy import log_audit  # noqa: PLC0415

    target = MemberStatusEnum.active if active else MemberStatusEnum.suspended
    if m.org.status == target:
        return
    owned = await is_tenant_managed_user(db, m.user, token.tenant_id) if active is False else False
    m.org.status = target
    ws_ids = await tenant_workspace_ids(db, token.tenant_id)
    for wu in (
        await db.execute(
            select(WorkspaceUser).where(
                WorkspaceUser.user_id == m.user.id, WorkspaceUser.workspace_id.in_(ws_ids)
            )
        )
    ).scalars():
        wu.status = target
    if not active:
        await revoke_user_sessions(db, m.user.id, workspace_ids=ws_ids)
        if owned:
            m.user.is_active = False
    elif not m.user.is_active and await is_tenant_managed_user(db, m.user, token.tenant_id):
        m.user.is_active = True
    log_audit(
        db,
        actor_user_id=None,
        scope_type="tenant",
        scope_id=token.tenant_id,
        action="scim.user.activated" if active else "scim.user.deactivated",
        target_user_id=m.user.id,
    )


async def replace_user(
    db: AsyncSession, token: ScimToken, m: Member, payload: dict[str, Any]
) -> None:
    """PUT: the attributes RunLedger keeps (name, email, externalId, active)."""
    from runledger_api.services.sessions import is_tenant_managed_user  # noqa: PLC0415

    email = _email_from(payload)
    if email != m.user.email.lower():
        if not await is_tenant_managed_user(db, m.user, token.tenant_id):
            raise ScimError(
                400,
                "This account is shared with another organization; its email is read-only",
                "mutability",
            )
        clash = (
            await db.execute(select(User.id).where(func.lower(User.email) == email))
        ).scalar_one_or_none()
        if clash is not None and clash != m.user.id:
            raise ScimError(409, f"Email {email} belongs to another account", "uniqueness")
        m.user.email = email
    full_name = _full_name(payload)
    if full_name:
        m.user.full_name = full_name
    if "externalId" in payload:
        m.org.scim_external_id = payload.get("externalId")
    m.org.scim_managed = True
    if "active" in payload:
        await set_active(db, token, m, payload.get("active") is not False)


def _patch_value(path: str | None, value: Any) -> dict[str, Any]:
    """A PATCH operation as a partial user payload."""
    if not path:
        return dict(value) if isinstance(value, dict) else {}
    key = path.strip()
    lowered = key.lower()
    if lowered == "active":
        return {"active": value if isinstance(value, bool) else str(value).lower() != "false"}
    if lowered in ("username", "externalid", "displayname"):
        canonical = {
            "username": "userName",
            "externalid": "externalId",
            "displayname": "displayName",
        }
        return {canonical[lowered]: value}
    if lowered.startswith("name."):
        return {"name": {key.split(".", 1)[1]: value}}
    if lowered == "name" and isinstance(value, dict):
        return {"name": value}
    if lowered.startswith("emails"):
        email = value if isinstance(value, str) else (value or [{}])[0].get("value")
        return {"emails": [{"value": email, "primary": True}]} if email else {}
    return {}  # attributes RunLedger doesn't keep (phone numbers, titles, …)


async def patch_user(
    db: AsyncSession, token: ScimToken, m: Member, operations: list[dict[str, Any]]
) -> None:
    for op in operations:
        kind = str(op.get("op", "")).lower()
        if kind not in ("add", "replace", "remove"):
            raise ScimError(400, f"Unsupported PATCH op '{op.get('op')}'", "invalidSyntax")
        if kind == "remove":
            if str(op.get("path", "")).lower() == "externalid":
                m.org.scim_external_id = None
            continue
        change = _patch_value(op.get("path"), op.get("value"))
        if "active" in change:
            await set_active(db, token, m, change["active"] is not False)
        if "externalId" in change:
            m.org.scim_external_id = change["externalId"]
        if "userName" in change or "emails" in change:
            await replace_user(
                db,
                token,
                m,
                {"userName": change.get("userName"), "emails": change.get("emails") or []},
            )
        name = change.get("name") or {}
        if change.get("displayName") or name.get("formatted"):
            m.user.full_name = str(change.get("displayName") or name.get("formatted"))
        elif name.get("givenName") or name.get("familyName"):
            given, _, family = (m.user.full_name or "").partition(" ")
            m.user.full_name = " ".join(
                p for p in (name.get("givenName") or given, name.get("familyName") or family) if p
            )


async def delete_user(db: AsyncSession, token: ScimToken, m: Member) -> None:
    """Deprovision: remove the org and workspace memberships and the user's access-group
    memberships in this org; sign them out. The account row is kept (history points at
    it) and deactivated when this org alone owned it."""
    from runledger_api.services.sessions import (  # noqa: PLC0415
        is_tenant_managed_user,
        revoke_user_sessions,
        tenant_workspace_ids,
    )
    from runledger_api.services.tenancy import log_audit  # noqa: PLC0415

    owned = await is_tenant_managed_user(db, m.user, token.tenant_id)
    ws_ids = await tenant_workspace_ids(db, token.tenant_id)
    groups = list(
        (
            await db.execute(
                select(AccessGroup)
                .join(AccessGroupMember, AccessGroupMember.group_id == AccessGroup.id)
                .where(AccessGroup.workspace_id.in_(ws_ids), AccessGroupMember.user_id == m.user.id)
            )
        ).scalars()
    )
    for group in groups:
        await remove_members(db, group, [m.user.id], workspace_id=group.workspace_id)
    await revoke_user_sessions(db, m.user.id, workspace_ids=ws_ids)
    await db.execute(
        delete(WorkspaceUser).where(
            WorkspaceUser.user_id == m.user.id, WorkspaceUser.workspace_id.in_(ws_ids)
        )
    )
    await db.delete(m.org)
    if owned:
        m.user.is_active = False
    log_audit(
        db,
        actor_user_id=None,
        scope_type="tenant",
        scope_id=token.tenant_id,
        action="scim.user.deprovisioned",
        target_user_id=m.user.id,
    )


# ── Groups ────────────────────────────────────────────────────────────────────


async def get_group(db: AsyncSession, token: ScimToken, group_id: uuid.UUID) -> AccessGroup:
    group = (
        await db.execute(
            select(AccessGroup).where(
                AccessGroup.id == group_id, AccessGroup.workspace_id == token.workspace_id
            )
        )
    ).scalar_one_or_none()
    if group is None:
        raise ScimError(404, f"Group {group_id} not found")
    return group


async def group_members(db: AsyncSession, group_id: uuid.UUID) -> list[tuple[uuid.UUID, str]]:
    return [
        (uid, email)
        for uid, email in (
            await db.execute(
                select(User.id, User.email)
                .join(AccessGroupMember, AccessGroupMember.user_id == User.id)
                .where(AccessGroupMember.group_id == group_id)
                .order_by(User.email)
            )
        ).all()
    ]


async def list_groups(
    db: AsyncSession, token: ScimToken, flt: tuple[str, str] | None, offset: int, limit: int
) -> tuple[list[AccessGroup], int]:
    stmt = select(AccessGroup).where(AccessGroup.workspace_id == token.workspace_id)
    if flt is not None:
        attr, value = flt
        if attr == "displayName":
            stmt = stmt.where(AccessGroup.name == value)
        elif attr == "externalId":
            stmt = stmt.where(AccessGroup.scim_external_id == value)
    total = int(
        (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one() or 0
    )
    groups = list(
        (await db.execute(stmt.order_by(AccessGroup.name).offset(offset).limit(limit))).scalars()
    )
    return groups, total


def _require_managed(group: AccessGroup) -> None:
    if not group.scim_managed:
        raise ScimError(
            400,
            "This access group is managed in RunLedger, not by SCIM; rename it or create the "
            "group under another name",
            "mutability",
        )


def _member_ids(values: Any) -> list[uuid.UUID]:
    out: list[uuid.UUID] = []
    for item in values or []:
        raw = item.get("value") if isinstance(item, dict) else item
        try:
            out.append(uuid.UUID(str(raw)))
        except ValueError as exc:
            raise ScimError(400, f"Member '{raw}' is not a user id", "invalidValue") from exc
    return out


async def _audit_group(
    db: AsyncSession, group: AccessGroup, action: str, after: dict[str, Any] | None = None
) -> None:
    # access_group.* actions: the gateway rule snapshot follows access-group changes
    # (services/gateway_snapshot.SNAPSHOT_SOURCES).
    from runledger_api.services.audit import emit_audit_event  # noqa: PLC0415

    await emit_audit_event(
        db,
        group.workspace_id,
        action,
        actor_api_key="scim",
        target_type="access_group",
        target_id=str(group.id),
        after=after,
    )


async def add_members(
    db: AsyncSession, token: ScimToken, group: AccessGroup, user_ids: list[uuid.UUID]
) -> None:
    present = set(
        (
            await db.execute(
                select(AccessGroupMember.user_id).where(AccessGroupMember.group_id == group.id)
            )
        ).scalars()
    )
    for uid in user_ids:
        if uid in present:
            continue
        m = await member(db, token, uid)  # 404 unless an org member
        if m.workspace is None:
            m.workspace = WorkspaceUser(
                workspace_id=token.workspace_id,
                user_id=uid,
                role=WorkspaceRoleEnum(token.default_role),
                status=m.org.status,
            )
            db.add(m.workspace)
        db.add(AccessGroupMember(id=uuid.uuid4(), group_id=group.id, user_id=uid))
        present.add(uid)
        await _audit_group(db, group, "access_group.member_added", {"user_id": str(uid)})
    await db.flush()
    for uid in user_ids:
        await sync_role(db, token, uid)
    await _refresh_count(db, group)


async def remove_members(
    db: AsyncSession,
    group: AccessGroup,
    user_ids: list[uuid.UUID],
    *,
    workspace_id: uuid.UUID,
    token: ScimToken | None = None,
) -> None:
    if not user_ids:
        return
    await db.execute(
        delete(AccessGroupMember).where(
            AccessGroupMember.group_id == group.id, AccessGroupMember.user_id.in_(user_ids)
        )
    )
    for uid in user_ids:
        await _audit_group(db, group, "access_group.member_removed", {"user_id": str(uid)})
    await db.flush()
    if token is not None:
        for uid in user_ids:
            await sync_role(db, token, uid)
    await _refresh_count(db, group)


async def _refresh_count(db: AsyncSession, group: AccessGroup) -> None:
    group.member_count = int(
        (
            await db.execute(
                select(func.count(AccessGroupMember.id)).where(
                    AccessGroupMember.group_id == group.id
                )
            )
        ).scalar_one()
        or 0
    )
    group.updated_at = datetime.now(UTC)


async def create_group(db: AsyncSession, token: ScimToken, payload: dict[str, Any]) -> AccessGroup:
    name = str(payload.get("displayName") or "").strip()
    if not name:
        raise ScimError(400, "displayName is required", "invalidValue")
    existing = (
        await db.execute(
            select(AccessGroup).where(
                AccessGroup.workspace_id == token.workspace_id, AccessGroup.name == name
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise ScimError(409, f"An access group named '{name}' already exists", "uniqueness")
    group = AccessGroup(
        id=uuid.uuid4(),
        workspace_id=token.workspace_id,
        name=name[:200],
        description="Provisioned over SCIM",
        scim_managed=True,
        scim_external_id=payload.get("externalId"),
        is_active=True,
    )
    db.add(group)
    await db.flush()
    await _audit_group(db, group, "access_group.created", {"name": name, "source": "scim"})
    await add_members(db, token, group, _member_ids(payload.get("members")))
    return group


async def rename_group(db: AsyncSession, token: ScimToken, group: AccessGroup, name: str) -> None:
    name = name.strip()
    if not name or name == group.name:
        return
    clash = (
        await db.execute(
            select(AccessGroup.id).where(
                AccessGroup.workspace_id == token.workspace_id,
                AccessGroup.name == name,
                AccessGroup.id != group.id,
            )
        )
    ).scalar_one_or_none()
    if clash is not None:
        raise ScimError(409, f"An access group named '{name}' already exists", "uniqueness")
    group.name = name[:200]
    await _audit_group(db, group, "access_group.updated", {"name": name})
    # Role mappings are by group name: re-derive the members' roles.
    for uid, _ in await group_members(db, group.id):
        await sync_role(db, token, uid)


async def replace_group(
    db: AsyncSession, token: ScimToken, group: AccessGroup, payload: dict[str, Any]
) -> None:
    _require_managed(group)
    if payload.get("displayName"):
        await rename_group(db, token, group, str(payload["displayName"]))
    if "externalId" in payload:
        group.scim_external_id = payload.get("externalId")
    wanted = set(_member_ids(payload.get("members")))
    current = {uid for uid, _ in await group_members(db, group.id)}
    await remove_members(
        db, group, sorted(current - wanted), workspace_id=group.workspace_id, token=token
    )
    await add_members(db, token, group, sorted(wanted - current))


_MEMBER_PATH = re.compile(r'^members\[value eq "([^"]+)"\]$', re.IGNORECASE)


async def patch_group(
    db: AsyncSession, token: ScimToken, group: AccessGroup, operations: list[dict[str, Any]]
) -> None:
    _require_managed(group)
    for op in operations:
        kind = str(op.get("op", "")).lower()
        path = str(op.get("path") or "")
        value = op.get("value")
        if kind not in ("add", "replace", "remove"):
            raise ScimError(400, f"Unsupported PATCH op '{op.get('op')}'", "invalidSyntax")
        selected = _MEMBER_PATH.match(path)
        if kind == "remove":
            if selected:
                ids = _member_ids([selected.group(1)])
            elif path.lower() == "members":
                ids = (
                    _member_ids(value)
                    if value
                    else [uid for uid, _ in await group_members(db, group.id)]
                )
            else:
                continue
            await remove_members(db, group, ids, workspace_id=group.workspace_id, token=token)
            continue
        if path.lower() == "members":
            ids = _member_ids(value)
            if kind == "replace":
                current = {uid for uid, _ in await group_members(db, group.id)}
                await remove_members(
                    db,
                    group,
                    sorted(current - set(ids)),
                    workspace_id=group.workspace_id,
                    token=token,
                )
            await add_members(db, token, group, ids)
        elif path.lower() == "displayname":
            await rename_group(db, token, group, str(value or ""))
        elif path.lower() == "externalid":
            group.scim_external_id = value
        elif not path and isinstance(value, dict):
            if value.get("displayName"):
                await rename_group(db, token, group, str(value["displayName"]))
            if "externalId" in value:
                group.scim_external_id = value.get("externalId")
            if "members" in value:
                await add_members(db, token, group, _member_ids(value["members"]))


async def delete_group(db: AsyncSession, token: ScimToken, group: AccessGroup) -> None:
    _require_managed(group)
    ids = [uid for uid, _ in await group_members(db, group.id)]
    await db.execute(delete(AccessGroupMember).where(AccessGroupMember.group_id == group.id))
    await _audit_group(db, group, "access_group.deleted", {"name": group.name, "source": "scim"})
    await db.delete(group)
    await db.flush()
    for uid in ids:
        await sync_role(db, token, uid)
