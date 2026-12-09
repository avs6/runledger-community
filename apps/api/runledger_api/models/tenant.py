import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from runledger_api.core.db import Base


class PlanEnum(StrEnum):
    free = "free"
    starter = "starter"
    growth = "growth"
    enterprise = "enterprise"


class EnvironmentEnum(StrEnum):
    dev = "dev"
    staging = "staging"
    prod = "prod"


class TenantRoleEnum(StrEnum):
    org_admin = "org_admin"
    org_manager = "org_manager"
    org_member = "org_member"
    org_billing_admin = "org_billing_admin"
    org_auditor = "org_auditor"


class WorkspaceRoleEnum(StrEnum):
    workspace_admin = "workspace_admin"
    workspace_editor = "workspace_editor"
    workspace_contributor = "workspace_contributor"
    member = "member"  # legacy alias for workspace_editor
    viewer = "viewer"


class TenantStatusEnum(StrEnum):
    active = "active"
    suspended = "suspended"
    archived = "archived"


class WorkspaceStatusEnum(StrEnum):
    active = "active"
    suspended = "suspended"
    archived = "archived"


class MemberStatusEnum(StrEnum):
    active = "active"
    invited = "invited"
    suspended = "suspended"


class Tenant(Base):
    __tablename__ = "tenants"

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    slug: Mapped[str] = mapped_column(sa.String(64), unique=True)
    name: Mapped[str] = mapped_column(sa.String(255))
    plan: Mapped[PlanEnum] = mapped_column(
        sa.Enum(PlanEnum, name="plan_enum"), default=PlanEnum.free
    )
    status: Mapped[TenantStatusEnum] = mapped_column(
        sa.String(16), nullable=False, server_default="active"
    )
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        sa.ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    is_default: Mapped[bool] = mapped_column(
        sa.Boolean, server_default=sa.text("false"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True), server_default=sa.text("NOW()")
    )

    workspaces: Mapped[list["Workspace"]] = relationship(
        back_populates="tenant", passive_deletes=True
    )
    tenant_users: Mapped[list["TenantUser"]] = relationship(
        back_populates="tenant", passive_deletes=True
    )


class Workspace(Base):
    __tablename__ = "workspaces"

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("tenants.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(sa.String(255))
    status: Mapped[WorkspaceStatusEnum] = mapped_column(
        sa.String(16), nullable=False, server_default="active"
    )
    is_restricted: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, server_default=sa.text("false")
    )
    guardrail_bypass: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, server_default=sa.text("false")
    )
    # Which engine decides this workspace's gateway requests (W5-B): python (the
    # preflight), shadow (preflight decides, Rust is compared) or rust. In the snapshot.
    gateway_decision_engine: Mapped[str] = mapped_column(
        sa.String(16), nullable=False, server_default="python", default="python"
    )
    # Version of the per-workspace signed-ingest secret; bumping it rotates the secret.
    ingest_signing_version: Mapped[int] = mapped_column(
        sa.Integer, nullable=False, server_default="1", default=1
    )
    # Version of the per-workspace billing signing key (snapshots, signed exports);
    # bumping it rotates the key. Old versions still verify.
    billing_signing_version: Mapped[int] = mapped_column(
        sa.Integer, nullable=False, server_default="1", default=1
    )
    created_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True), server_default=sa.text("NOW()")
    )

    tenant: Mapped["Tenant"] = relationship(back_populates="workspaces")
    applications: Mapped[list["Application"]] = relationship(
        back_populates="workspace", passive_deletes=True
    )
    api_keys: Mapped[list["ApiKey"]] = relationship(
        back_populates="workspace", passive_deletes=True
    )


class Application(Base):
    __tablename__ = "applications"

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(sa.String(255))
    environment: Mapped[EnvironmentEnum] = mapped_column(
        sa.Enum(EnvironmentEnum, name="environment_enum"), default=EnvironmentEnum.dev
    )
    created_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True), server_default=sa.text("NOW()")
    )

    workspace: Mapped["Workspace"] = relationship(back_populates="applications")


class ApiKey(Base):
    __tablename__ = "api_keys"

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    key_hash: Mapped[str] = mapped_column(sa.String(64), unique=True)
    key_prefix: Mapped[str] = mapped_column(sa.String(24))
    name: Mapped[str | None] = mapped_column(sa.String(255), nullable=True)
    scopes: Mapped[list[str]] = mapped_column(
        ARRAY(sa.String), server_default=sa.text("'{}'::varchar[]")
    )
    last_used_at: Mapped[datetime | None] = mapped_column(
        sa.TIMESTAMP(timezone=True), nullable=True
    )
    expires_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True), server_default=sa.text("NOW()")
    )
    is_session: Mapped[bool] = mapped_column(
        sa.Boolean, server_default=sa.text("false"), nullable=False
    )
    created_by: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    ownership_type: Mapped[str] = mapped_column(
        sa.String(32), nullable=False, server_default=sa.text("'user'")
    )
    owner_reference: Mapped[str | None] = mapped_column(sa.String(255), nullable=True)
    guardrail_config: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=sa.text("'{}'")
    )
    budget_tier_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    # Owner of a dashboard session key. Session keys are re-validated against this
    # user's active status and memberships on every request, and revoked when the
    # user signs out, is deactivated, or loses access.
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=True
    )
    # Refreshable dashboard sessions (review P-06): the session's first key carries the
    # refresh token's HMAC and lifetime; each refresh mints a short-lived child key
    # (``session_parent_id`` = that first key). See services.sessions.
    refresh_hash: Mapped[str | None] = mapped_column(sa.String(64), nullable=True)
    refresh_expires_at: Mapped[datetime | None] = mapped_column(
        sa.TIMESTAMP(timezone=True), nullable=True
    )
    session_parent_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        sa.ForeignKey("api_keys.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )

    workspace: Mapped["Workspace"] = relationship(back_populates="api_keys")


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    email: Mapped[str] = mapped_column(sa.String(255), unique=True, nullable=False)
    username: Mapped[str | None] = mapped_column(sa.String(64), unique=True, nullable=True)
    password_hash: Mapped[str | None] = mapped_column(sa.String(255), nullable=True)
    full_name: Mapped[str | None] = mapped_column(sa.String(255), nullable=True)
    is_active: Mapped[bool] = mapped_column(
        sa.Boolean, server_default=sa.text("true"), nullable=False
    )
    last_login_at: Mapped[datetime | None] = mapped_column(
        sa.TIMESTAMP(timezone=True), nullable=True
    )
    is_platform_admin: Mapped[bool] = mapped_column(
        sa.Boolean, server_default=sa.text("false"), nullable=False
    )
    email_verified: Mapped[bool] = mapped_column(
        sa.Boolean, server_default=sa.text("false"), nullable=False
    )
    # SHA-256 of the emailed verification token (raw token is never stored).
    email_verify_token: Mapped[str | None] = mapped_column(sa.String(64), nullable=True, index=True)
    email_verify_expires_at: Mapped[datetime | None] = mapped_column(
        sa.TIMESTAMP(timezone=True), nullable=True
    )
    password_reset_token_hash: Mapped[str | None] = mapped_column(
        sa.String(64), nullable=True, index=True
    )
    password_reset_expires_at: Mapped[datetime | None] = mapped_column(
        sa.TIMESTAMP(timezone=True), nullable=True
    )
    # Set for admin-issued temporary passwords; cleared when the user sets their own.
    must_change_password: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, server_default=sa.text("false")
    )
    firebase_uid: Mapped[str | None] = mapped_column(
        sa.String(128), unique=True, nullable=True, index=True
    )
    email_notifications_enabled: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, server_default=sa.text("true")
    )
    email_unsubscribe_token: Mapped[str | None] = mapped_column(
        sa.String(64), nullable=True, unique=True
    )
    created_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True), server_default=sa.text("NOW()")
    )

    workspace_users: Mapped[list["WorkspaceUser"]] = relationship(
        back_populates="user", passive_deletes=True
    )
    tenant_users: Mapped[list["TenantUser"]] = relationship(
        back_populates="user", passive_deletes=True
    )


class WorkspaceUser(Base):
    __tablename__ = "workspace_users"

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
        index=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        sa.ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
    )
    role: Mapped[WorkspaceRoleEnum] = mapped_column(
        sa.Enum(WorkspaceRoleEnum, name="workspace_role_enum"),
        server_default="workspace_admin",
        nullable=False,
    )
    status: Mapped[MemberStatusEnum] = mapped_column(
        sa.String(16), nullable=False, server_default="active"
    )
    invited_by: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True), server_default=sa.text("NOW()")
    )

    user: Mapped["User"] = relationship(back_populates="workspace_users")
    workspace: Mapped["Workspace"] = relationship()


class TenantUser(Base):
    __tablename__ = "tenant_users"

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        sa.ForeignKey("tenants.id", ondelete="CASCADE"),
        index=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        sa.ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
    )
    role: Mapped[TenantRoleEnum] = mapped_column(
        sa.Enum(TenantRoleEnum, name="tenant_role_enum"),
        server_default="org_member",
        nullable=False,
    )
    status: Mapped[MemberStatusEnum] = mapped_column(
        sa.String(16), nullable=False, server_default="active"
    )
    invited_by: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    # Provisioned over SCIM (Wave 5.5 #18): the IdP's id for this member of the org.
    scim_external_id: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    scim_managed: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, server_default=sa.text("false")
    )
    created_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True), server_default=sa.text("NOW()")
    )

    user: Mapped["User"] = relationship(back_populates="tenant_users")
    tenant: Mapped["Tenant"] = relationship(back_populates="tenant_users")
