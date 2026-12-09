"""SCIM 2.0 provisioning (Wave 5.5 #18).

Two routers:

- ``/scim/v2`` — the SCIM service provider an identity provider (Okta, Entra ID,
  OneLogin, …) calls with a SCIM token: ServiceProviderConfig, ResourceTypes, Schemas,
  Users and Groups. See ``services/scim.py`` for how SCIM resources map onto org
  members, workspace memberships and access groups.
- ``/scim-tokens`` — org admins create, list, update and revoke those tokens. A token
  is shown once, when created; revoking it is the delete (the row stays for audit).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from runledger_api.core.config import settings
from runledger_api.core.db import get_db
from runledger_api.core.deps import require_org_admin
from runledger_api.core.ratelimit import management_rate_limit
from runledger_api.models.scim import ScimToken
from runledger_api.models.tenant import Workspace, WorkspaceStatusEnum
from runledger_api.services import scim

DbDep = Annotated[AsyncSession, Depends(get_db)]
SCIM_MEDIA = "application/scim+json"

router = APIRouter(prefix="/scim/v2", tags=["scim"])
tokens_router = APIRouter(prefix="/scim-tokens", tags=["scim"])


# ── SCIM service provider ─────────────────────────────────────────────────────


def _scim(body: Any, status_code: int = 200, headers: dict[str, str] | None = None) -> Response:
    return JSONResponse(body, status_code=status_code, media_type=SCIM_MEDIA, headers=headers)


def _error(exc: scim.ScimError) -> Response:
    return _scim(exc.body(), exc.status)


async def scim_token(db: DbDep, authorization: Annotated[str | None, Header()] = None) -> ScimToken:
    raw = (authorization or "").removeprefix("Bearer ").strip()
    token = await scim.resolve_token(db, raw) if raw else None
    if token is None:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "A valid SCIM token is required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    workspace = await db.get(Workspace, token.workspace_id)
    if workspace is None or workspace.status != WorkspaceStatusEnum.active:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "The token's workspace is not active")
    token.last_used_at = datetime.now(UTC)
    return token


TokenDep = Annotated[ScimToken, Depends(scim_token)]


def _base(request: Request) -> str:
    # PUBLIC_API_URL when set: the dashboard reaches the API through its own proxy, so the
    # request's address can be an internal host the identity provider can't reach.
    root = settings.public_api_url or str(request.base_url)
    return root.rstrip("/") + "/scim/v2"


async def _json(request: Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except ValueError as exc:
        raise scim.ScimError(400, "The body is not JSON", "invalidSyntax") from exc
    if not isinstance(body, dict):
        raise scim.ScimError(400, "The body must be a JSON object", "invalidSyntax")
    return body


def _operations(body: dict[str, Any]) -> list[dict[str, Any]]:
    ops = body.get("Operations") or body.get("operations")
    if not isinstance(ops, list) or not all(isinstance(o, dict) for o in ops):
        raise scim.ScimError(400, "A PatchOp needs an Operations list", "invalidSyntax")
    return ops


def _uuid(value: str, kind: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise scim.ScimError(404, f"{kind} {value} not found") from exc


@router.get("/ServiceProviderConfig")
async def service_provider_config(token: TokenDep, request: Request, db: DbDep) -> Response:
    await db.commit()
    return _scim(
        {
            "schemas": [scim.SCHEMA_SPC],
            "documentationUri": "https://docs.runledger.dev/governance/scim",
            "patch": {"supported": True},
            "bulk": {"supported": False, "maxOperations": 0, "maxPayloadSize": 0},
            "filter": {"supported": True, "maxResults": scim.MAX_PAGE},
            "changePassword": {"supported": False},
            "sort": {"supported": False},
            "etag": {"supported": False},
            "authenticationSchemes": [
                {
                    "type": "oauthbearertoken",
                    "name": "SCIM token",
                    "description": "A RunLedger SCIM token, sent as Authorization: Bearer",
                    "primary": True,
                }
            ],
            "meta": {"resourceType": "ServiceProviderConfig", "location": _base(request)},
        }
    )


_RESOURCE_TYPES = [
    {
        "schemas": [scim.SCHEMA_RESOURCE_TYPE],
        "id": "User",
        "name": "User",
        "endpoint": "/Users",
        "schema": scim.SCHEMA_USER,
        "meta": {"resourceType": "ResourceType"},
    },
    {
        "schemas": [scim.SCHEMA_RESOURCE_TYPE],
        "id": "Group",
        "name": "Group",
        "endpoint": "/Groups",
        "schema": scim.SCHEMA_GROUP,
        "meta": {"resourceType": "ResourceType"},
    },
]


def _attr(name: str, kind: str = "string", **extra: Any) -> dict[str, Any]:
    return {
        "name": name,
        "type": kind,
        "multiValued": False,
        "required": False,
        "mutability": "readWrite",
        "returned": "default",
        "uniqueness": "none",
        **extra,
    }


_SCHEMAS = [
    {
        "schemas": [scim.SCHEMA_SCHEMA],
        "id": scim.SCHEMA_USER,
        "name": "User",
        "attributes": [
            _attr("userName", required=True, uniqueness="server"),
            _attr("externalId"),
            _attr("displayName"),
            _attr(
                "name",
                "complex",
                subAttributes=[_attr("formatted"), _attr("givenName"), _attr("familyName")],
            ),
            _attr("emails", "complex", multiValued=True, subAttributes=[_attr("value")]),
            _attr("active", "boolean"),
            _attr("roles", "complex", multiValued=True, mutability="readOnly"),
        ],
        "meta": {"resourceType": "Schema"},
    },
    {
        "schemas": [scim.SCHEMA_SCHEMA],
        "id": scim.SCHEMA_GROUP,
        "name": "Group",
        "attributes": [
            _attr("displayName", required=True, uniqueness="server"),
            _attr("externalId"),
            _attr("members", "complex", multiValued=True, subAttributes=[_attr("value")]),
        ],
        "meta": {"resourceType": "Schema"},
    },
]


@router.get("/ResourceTypes")
async def resource_types(token: TokenDep, db: DbDep) -> Response:
    await db.commit()
    return _scim(scim.list_response(_RESOURCE_TYPES, len(_RESOURCE_TYPES), 0))


@router.get("/Schemas")
async def schemas(token: TokenDep, db: DbDep) -> Response:
    await db.commit()
    return _scim(scim.list_response(_SCHEMAS, len(_SCHEMAS), 0))


# Users

_USER_FILTERS = {"username": "userName", "externalid": "externalId", "id": "id"}


@router.get("/Users")
async def list_users(
    token: TokenDep,
    request: Request,
    db: DbDep,
    filter: str | None = None,  # noqa: A002 - the SCIM parameter name
    startIndex: int | None = Query(None),  # noqa: N803
    count: int | None = Query(None),
) -> Response:
    try:
        flt = scim.parse_filter(filter, _USER_FILTERS)
        offset, limit = scim.page(startIndex, count)
        members, total = await scim.list_members(db, token, flt, offset, limit)
    except scim.ScimError as exc:
        return _error(exc)
    await db.commit()
    base = _base(request)
    return _scim(scim.list_response([scim.user_resource(m, base) for m in members], total, offset))


@router.post("/Users")
async def create_user(token: TokenDep, request: Request, db: DbDep) -> Response:
    try:
        member = await scim.create_user(db, token, await _json(request))
    except scim.ScimError as exc:
        await db.rollback()
        return _error(exc)
    await db.commit()
    member = await scim.member(db, token, member.user.id)
    resource = scim.user_resource(member, _base(request))
    return _scim(resource, 201, {"Location": resource["meta"]["location"]})


@router.get("/Users/{user_id}")
async def get_user(user_id: str, token: TokenDep, request: Request, db: DbDep) -> Response:
    try:
        member = await scim.member(db, token, _uuid(user_id, "User"))
    except scim.ScimError as exc:
        return _error(exc)
    await db.commit()
    return _scim(scim.user_resource(member, _base(request)))


@router.put("/Users/{user_id}")
async def replace_user(user_id: str, token: TokenDep, request: Request, db: DbDep) -> Response:
    try:
        uid = _uuid(user_id, "User")
        member = await scim.member(db, token, uid)
        await scim.replace_user(db, token, member, await _json(request))
    except scim.ScimError as exc:
        await db.rollback()
        return _error(exc)
    await db.commit()
    return _scim(scim.user_resource(await scim.member(db, token, uid), _base(request)))


@router.patch("/Users/{user_id}")
async def patch_user(user_id: str, token: TokenDep, request: Request, db: DbDep) -> Response:
    try:
        uid = _uuid(user_id, "User")
        member = await scim.member(db, token, uid)
        await scim.patch_user(db, token, member, _operations(await _json(request)))
    except scim.ScimError as exc:
        await db.rollback()
        return _error(exc)
    await db.commit()
    return _scim(scim.user_resource(await scim.member(db, token, uid), _base(request)))


@router.delete("/Users/{user_id}", status_code=204)
async def delete_user(user_id: str, token: TokenDep, db: DbDep) -> Response:
    try:
        member = await scim.member(db, token, _uuid(user_id, "User"))
        await scim.delete_user(db, token, member)
    except scim.ScimError as exc:
        await db.rollback()
        return _error(exc)
    await db.commit()
    return Response(status_code=204)


# Groups

_GROUP_FILTERS = {"displayname": "displayName", "externalid": "externalId"}


async def _group_out(db: AsyncSession, group_id: uuid.UUID, token: ScimToken, base: str) -> dict:
    group = await scim.get_group(db, token, group_id)
    await db.refresh(group)
    return scim.group_resource(group, await scim.group_members(db, group.id), base)


@router.get("/Groups")
async def list_groups(
    token: TokenDep,
    request: Request,
    db: DbDep,
    filter: str | None = None,  # noqa: A002
    startIndex: int | None = Query(None),  # noqa: N803
    count: int | None = Query(None),
    excludedAttributes: str | None = Query(None),  # noqa: N803
) -> Response:
    try:
        flt = scim.parse_filter(filter, _GROUP_FILTERS)
        offset, limit = scim.page(startIndex, count)
        groups, total = await scim.list_groups(db, token, flt, offset, limit)
        skip_members = "members" in (excludedAttributes or "")
        base = _base(request)
        resources = [
            scim.group_resource(g, [] if skip_members else await scim.group_members(db, g.id), base)
            for g in groups
        ]
    except scim.ScimError as exc:
        return _error(exc)
    await db.commit()
    return _scim(scim.list_response(resources, total, offset))


@router.post("/Groups")
async def create_group(token: TokenDep, request: Request, db: DbDep) -> Response:
    try:
        group = await scim.create_group(db, token, await _json(request))
    except scim.ScimError as exc:
        await db.rollback()
        return _error(exc)
    await db.commit()
    resource = await _group_out(db, group.id, token, _base(request))
    return _scim(resource, 201, {"Location": resource["meta"]["location"]})


@router.get("/Groups/{group_id}")
async def get_group(group_id: str, token: TokenDep, request: Request, db: DbDep) -> Response:
    try:
        resource = await _group_out(db, _uuid(group_id, "Group"), token, _base(request))
    except scim.ScimError as exc:
        return _error(exc)
    await db.commit()
    return _scim(resource)


@router.put("/Groups/{group_id}")
async def replace_group(group_id: str, token: TokenDep, request: Request, db: DbDep) -> Response:
    try:
        gid = _uuid(group_id, "Group")
        group = await scim.get_group(db, token, gid)
        await scim.replace_group(db, token, group, await _json(request))
    except scim.ScimError as exc:
        await db.rollback()
        return _error(exc)
    await db.commit()
    return _scim(await _group_out(db, gid, token, _base(request)))


@router.patch("/Groups/{group_id}")
async def patch_group(group_id: str, token: TokenDep, request: Request, db: DbDep) -> Response:
    try:
        gid = _uuid(group_id, "Group")
        group = await scim.get_group(db, token, gid)
        await scim.patch_group(db, token, group, _operations(await _json(request)))
    except scim.ScimError as exc:
        await db.rollback()
        return _error(exc)
    await db.commit()
    return _scim(await _group_out(db, gid, token, _base(request)))


@router.delete("/Groups/{group_id}", status_code=204)
async def delete_group(group_id: str, token: TokenDep, db: DbDep) -> Response:
    try:
        group = await scim.get_group(db, token, _uuid(group_id, "Group"))
        await scim.delete_group(db, token, group)
    except scim.ScimError as exc:
        await db.rollback()
        return _error(exc)
    await db.commit()
    return Response(status_code=204)


# ── Token admin (org admins) ──────────────────────────────────────────────────

OrgAdmin = Annotated[tuple[Any, ...], Depends(require_org_admin)]


class ScimTokenCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    workspace_id: uuid.UUID | None = Field(
        None, description="Workspace users are provisioned into; defaults to the current one"
    )
    default_role: str = "viewer"
    group_roles: dict[str, str] = Field(
        default_factory=dict, description="SCIM group displayName → workspace role"
    )


class ScimTokenUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=200)
    default_role: str | None = None
    group_roles: dict[str, str] | None = None


class ScimTokenResponse(BaseModel):
    id: uuid.UUID
    name: str
    workspace_id: uuid.UUID
    workspace_name: str | None = None
    token_prefix: str
    default_role: str
    group_roles: dict[str, str]
    created_at: datetime | None
    last_used_at: datetime | None
    revoked_at: datetime | None
    scim_base_url: str


class ScimTokenCreated(ScimTokenResponse):
    token: str = Field(description="Shown once: store it in the identity provider now")


class ScimTokenList(BaseModel):
    items: list[ScimTokenResponse]
    roles: list[str]


def _token_out(t: ScimToken, request: Request, ws_name: str | None) -> dict[str, Any]:
    return {
        "id": t.id,
        "name": t.name,
        "workspace_id": t.workspace_id,
        "workspace_name": ws_name,
        "token_prefix": t.token_prefix,
        "default_role": t.default_role,
        "group_roles": dict(t.group_roles or {}),
        "created_at": t.created_at,
        "last_used_at": t.last_used_at,
        "revoked_at": t.revoked_at,
        "scim_base_url": _base(request),
    }


async def _own_token(db: AsyncSession, tenant_id: uuid.UUID, token_id: uuid.UUID) -> ScimToken:
    token = await db.get(ScimToken, token_id)
    if token is None or token.tenant_id != tenant_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "SCIM token not found")
    return token


def _audit(db: AsyncSession, actor: Any, token: ScimToken, action: str, value: str | None) -> None:
    from runledger_api.services.tenancy import log_audit  # noqa: PLC0415

    log_audit(
        db,
        actor_user_id=actor.id,
        scope_type="tenant",
        scope_id=token.tenant_id,
        tenant_id=token.tenant_id,
        action=action,
        target_type="scim_token",
        target_id=str(token.id),
        new_value=value,
    )


@tokens_router.get("", response_model=ScimTokenList)
async def list_tokens(auth: OrgAdmin, request: Request, db: DbDep) -> dict[str, Any]:
    ws, _user, _tu = auth
    rows = (
        await db.execute(
            select(ScimToken, Workspace.name)
            .join(Workspace, Workspace.id == ScimToken.workspace_id)
            .where(ScimToken.tenant_id == ws.tenant_id)
            .order_by(ScimToken.revoked_at.is_not(None), ScimToken.created_at.desc())
        )
    ).all()
    return {
        "items": [_token_out(t, request, name) for t, name in rows],
        "roles": list(scim.ASSIGNABLE_ROLES),
    }


@tokens_router.post(
    "",
    response_model=ScimTokenCreated,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(management_rate_limit)],
)
async def create_token(
    body: ScimTokenCreate, auth: OrgAdmin, request: Request, db: DbDep
) -> dict[str, Any]:
    ws, user, _tu = auth
    target = ws
    if body.workspace_id and body.workspace_id != ws.id:
        target = await db.get(Workspace, body.workspace_id)
        if target is None or target.tenant_id != ws.tenant_id:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Workspace is not in this org")
    try:
        scim.validate_role_config(body.default_role, body.group_roles)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    raw, prefix = scim.new_token()
    token = ScimToken(
        tenant_id=ws.tenant_id,
        workspace_id=target.id,
        name=body.name.strip(),
        token_hash=scim.hash_token(raw),
        token_prefix=prefix,
        default_role=body.default_role,
        group_roles=body.group_roles,
        created_by=user.id,
    )
    db.add(token)
    await db.flush()
    _audit(db, user, token, "scim_token.created", body.name)
    await db.commit()
    await db.refresh(token)
    return {**_token_out(token, request, target.name), "token": raw}


@tokens_router.put(
    "/{token_id}", response_model=ScimTokenResponse, dependencies=[Depends(management_rate_limit)]
)
async def update_token(
    token_id: uuid.UUID, body: ScimTokenUpdate, auth: OrgAdmin, request: Request, db: DbDep
) -> dict[str, Any]:
    ws, user, _tu = auth
    token = await _own_token(db, ws.tenant_id, token_id)
    if token.revoked_at is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "SCIM token is revoked")
    default_role = body.default_role or token.default_role
    group_roles = token.group_roles if body.group_roles is None else body.group_roles
    try:
        scim.validate_role_config(default_role, group_roles)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    if body.name:
        token.name = body.name.strip()
    token.default_role = default_role
    token.group_roles = dict(group_roles)
    _audit(db, user, token, "scim_token.updated", token.name)
    await db.commit()
    await db.refresh(token)
    target = await db.get(Workspace, token.workspace_id)
    return _token_out(token, request, target.name if target else None)


@tokens_router.delete("/{token_id}", status_code=204, dependencies=[Depends(management_rate_limit)])
async def revoke_token(token_id: uuid.UUID, auth: OrgAdmin, db: DbDep) -> Response:
    """Revoke: the identity provider's calls are refused from now on. Users it
    provisioned keep their access until they are deprovisioned another way."""
    ws, user, _tu = auth
    token = await _own_token(db, ws.tenant_id, token_id)
    if token.revoked_at is None:
        token.revoked_at = datetime.now(UTC)
        _audit(db, user, token, "scim_token.revoked", token.name)
        await db.commit()
    return Response(status_code=204)
