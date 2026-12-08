"""/compile with the Headroom stage: the token_report carries the outcome, retired
stage keys are accepted and reported, and the old stages are gone."""

from __future__ import annotations

import json
import os

import app as compiler
import pytest
from fastapi.testclient import TestClient

HEADERS = {"x-internal-token": os.environ["INTERNAL_SERVICE_TOKEN"]}


def _messages() -> list[dict]:
    tool = json.dumps([{"id": i, "status": "ok", "msg": f"row {i}"} for i in range(300)])
    return [
        {"role": "user", "content": "Summarise the rows."},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "rows", "arguments": "{}"}}
            ],
        },
        {"role": "tool", "tool_call_id": "c1", "content": tool},
    ]


@pytest.fixture
def client() -> TestClient:
    return TestClient(compiler.app)


def test_headroom_outcome_in_token_report(client: TestClient) -> None:
    r = client.post(
        "/compile",
        headers=HEADERS,
        json={
            "messages": _messages(),
            "workspace": "w1",
            "model": "gpt-4o",
            "config": {
                "token_threshold": 0,
                "headroom": {"enabled": True, "mode": "token", "kompress": False, "min_tokens": 0},
            },
        },
    )
    assert r.status_code == 200, r.text
    data = r.json()
    hr = data["token_report"]["headroom"]
    assert hr["status"] == "applied" and hr["mode"] == "token" and hr["tokens_saved"] > 0
    assert data["token_report"]["per_stage"]["headroom"] > 0
    assert data["token_report"]["saved"] > 0


def test_headroom_runs_below_the_engage_threshold(client: TestClient) -> None:
    r = client.post(
        "/compile",
        headers=HEADERS,
        json={
            "messages": _messages(),
            "headroom_override": "token",
            "config": {"token_threshold": 10**9, "headroom": {"min_tokens": 0}},
        },
    )
    hr = r.json()["token_report"]["headroom"]
    assert hr["status"] == "applied" and "request_override:token" in hr["reason"]


def test_retired_keys_are_accepted_and_reported(client: TestClient) -> None:
    r = client.post(
        "/compile",
        headers=HEADERS,
        json={
            "messages": _messages(),
            "config": {
                "token_threshold": 0,
                "compression_rate": 0.4,
                "compress_when": "always",
                "stages": {
                    "tool_output": True,
                    "compress": True,
                    "rerank": False,
                    "compaction": False,
                },
            },
        },
    )
    assert r.status_code == 200, r.text
    data = r.json()
    notes = " ".join(data["deprecations"])
    for key in ("compression_rate", "compress_when", "stages.tool_output", "stages.compress"):
        assert key in notes
    # Headroom off by default and the retired stages don't run: nothing changes.
    assert data["messages"] == _messages()
    assert data["token_report"]["headroom"]["status"] == "skipped"
    assert "tool_output" not in data["token_report"]["per_stage"]
    assert "compress" not in data["token_report"]["per_stage"]


def test_old_stage_functions_are_gone() -> None:
    for name in ("stage_tool_output", "stage_compress", "_compress", "COMPRESSION_SVC_URL"):
        assert not hasattr(compiler, name)


def test_health_reports_headroom(client: TestClient) -> None:
    data = client.get("/health").json()
    assert data["headroom"]["version"] == "0.45.0"


def test_bad_override_is_rejected(client: TestClient) -> None:
    r = client.post(
        "/compile", headers=HEADERS, json={"messages": _messages(), "headroom_override": "turbo"}
    )
    assert r.status_code == 422
