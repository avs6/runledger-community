"""Pydantic schemas for webhook plugins.

A plugin is a webhook that RunLedger POSTs to when a governance hook fires. Only the
``webhook`` type exists, and only the hooks the runtime actually fires are accepted
(Wave 3.5 item 11: no plugin type or hook that claims to run but doesn't).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

PluginType = Literal["webhook"]
# Fired by services.plugin_runner.govern_tool_call (gateway, MCP and /tools/call).
PluginHook = Literal["on_approval_required", "on_guardrail_violation"]
PLUGIN_HOOKS: tuple[str, ...] = ("on_approval_required", "on_guardrail_violation")


def _check_config(config: dict[str, Any]) -> dict[str, Any]:
    url = config.get("url")
    if not isinstance(url, str) or not url.startswith(("https://", "http://")):
        raise ValueError("config.url must be an http(s) URL: the webhook RunLedger POSTs to")
    return config


class PluginCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    description: str | None = None
    plugin_type: PluginType = "webhook"
    hooks: list[PluginHook] = Field(..., min_length=1)
    config: dict[str, Any]
    priority: int = Field(100, ge=0, le=10000)
    version: str | None = Field(None, max_length=32)
    author: str | None = Field(None, max_length=128)

    @field_validator("config")
    @classmethod
    def _config_has_url(cls, v: dict[str, Any]) -> dict[str, Any]:
        return _check_config(v)


class PluginUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=128)
    description: str | None = None
    hooks: list[PluginHook] | None = Field(None, min_length=1)
    config: dict[str, Any] | None = None
    priority: int | None = Field(None, ge=0, le=10000)
    is_active: bool | None = None

    @field_validator("config")
    @classmethod
    def _config_has_url(cls, v: dict[str, Any] | None) -> dict[str, Any] | None:
        return None if v is None else _check_config(v)


class PluginResponse(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    name: str
    description: str | None
    plugin_type: str
    hooks: list[str]
    config: dict[str, Any]
    priority: int
    is_active: bool
    version: str | None
    author: str | None
    install_count: int
    created_at: datetime
    updated_at: datetime


class PluginList(BaseModel):
    items: list[PluginResponse]


class PluginExecutionResponse(BaseModel):
    id: uuid.UUID
    plugin_id: uuid.UUID
    hook: str
    latency_ms: int | None
    status: str
    error: str | None
    created_at: datetime


class PluginExecutionList(BaseModel):
    items: list[PluginExecutionResponse]
