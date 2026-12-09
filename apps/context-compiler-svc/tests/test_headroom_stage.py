"""Headroom stage (W4-A): modes, fail-open paths, the stall gate, session replay,
encryption at rest and workspace isolation of the replay store."""

from __future__ import annotations

import asyncio
import json
import os
import time
from typing import Any

import fakeredis
import headroom_stage as hs
import pytest
import replay_store
from cryptography.fernet import Fernet
from headroom_stage import HeadroomConfig, run_headroom
from replay_store import ScopedEncryptedStore

pytestmark = pytest.mark.asyncio

MASTER_KEY = Fernet.generate_key().decode()


def _tool_json(n: int = 300, tag: str = "") -> str:
    return json.dumps(
        [
            {
                "id": i,
                "status": "error" if i % 9 == 0 else "ok",
                "msg": f"order {i}{tag} shipped",
                "region": "eu-west-1",
            }
            for i in range(n)
        ]
    )


def _agent_turn(messages: list[dict[str, Any]], call_id: str, payload: str) -> list[dict[str, Any]]:
    return [
        *messages,
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": call_id,
                    "type": "function",
                    "function": {"name": "orders", "arguments": "{}"},
                }
            ],
        },
        {"role": "tool", "tool_call_id": call_id, "content": payload},
    ]


BASE = [
    {"role": "system", "content": "You are an order-support agent."},
    {"role": "user", "content": "Which orders failed?"},
]


@pytest.fixture
def store() -> ScopedEncryptedStore:
    s = ScopedEncryptedStore(
        "headroom_replay", client=fakeredis.FakeAsyncRedis(), master_key=MASTER_KEY
    )
    hs.set_replay_store(s)
    yield s
    hs.set_replay_store(None)


def _cfg(**kw: Any) -> HeadroomConfig:
    base: dict[str, Any] = {"enabled": True, "kompress": False, "min_tokens": 0}
    base.update(kw)
    return HeadroomConfig(**base)


async def test_offline_env_is_set_before_headroom_loads() -> None:
    for key, value in hs.OFFLINE_ENV.items():
        assert os.environ.get(key) == value


async def test_token_mode_compresses_tool_json() -> None:
    msgs = _agent_turn(BASE, "c1", _tool_json())
    out, o = await run_headroom(
        msgs, _cfg(mode="token"), workspace="w", session_id=None, model="gpt-4o"
    )
    assert o["status"] == "applied" and o["mode"] == "token"
    assert o["tokens_saved"] > 0 and o["tokens_after"] < o["tokens_before"]
    assert len(out) == len(msgs)
    assert "<<ccr:" not in json.dumps(out)  # CCR is off: no retrieval markers


async def test_token_mode_is_byte_stable_across_calls() -> None:
    msgs = _agent_turn(BASE, "c1", _tool_json())
    a, _ = await run_headroom(
        msgs, _cfg(mode="token"), workspace="w", session_id=None, model="gpt-4o"
    )
    b, _ = await run_headroom(
        msgs, _cfg(mode="token"), workspace="w", session_id=None, model="gpt-4o"
    )
    assert json.dumps(a) == json.dumps(b)


async def test_agent_mode_is_lossless() -> None:
    msgs = _agent_turn(BASE, "c1", _tool_json())
    _, o = await run_headroom(
        msgs, _cfg(mode="agent"), workspace="w", session_id=None, model="gpt-4o"
    )
    assert o["mode"] == "agent" and o["lossless"] is True and o["kompress"] is False


async def test_disabled_and_override_off_skip() -> None:
    msgs = _agent_turn(BASE, "c1", _tool_json())
    out, o = await run_headroom(msgs, HeadroomConfig(), workspace="w", session_id=None, model=None)
    assert out is msgs and o["status"] == "skipped" and o["reason"] == "disabled"
    out, o = await run_headroom(
        msgs, _cfg(), workspace="w", session_id=None, model=None, override="off"
    )
    assert out is msgs and o["reason"] == "request_override:off"


async def test_override_turns_headroom_on_for_one_request() -> None:
    msgs = _agent_turn(BASE, "c1", _tool_json())
    _, o = await run_headroom(
        msgs,
        HeadroomConfig(min_tokens=0, kompress=False),
        workspace="w",
        session_id=None,
        model=None,
        override="token",
    )
    assert o["status"] == "applied" and o["mode"] == "token"
    assert "request_override:token" in (o["reason"] or "")


async def test_below_min_tokens_skips() -> None:
    _, o = await run_headroom(
        BASE, _cfg(mode="token", min_tokens=500), workspace="w", session_id=None, model=None
    )
    assert o["status"] == "skipped" and o["reason"].startswith("below_min_tokens")


async def test_unknown_compressor_skips() -> None:
    msgs = _agent_turn(BASE, "c1", _tool_json())
    _, o = await run_headroom(
        msgs, _cfg(mode="token", compressors=["nope"]), workspace="w", session_id=None, model=None
    )
    assert o["status"] == "skipped" and "unknown_compressors:nope" in o["reason"]


async def test_long_char_run_is_gated_not_stalled() -> None:
    # The spike: 50 KB of one repeated character took 18 s in compress().
    msgs = [*BASE, {"role": "user", "content": "x" * 50_000}]
    t = time.perf_counter()
    out, o = await run_headroom(
        msgs, _cfg(mode="token"), workspace="w", session_id=None, model="gpt-4o", deadline_ms=10_000
    )
    assert time.perf_counter() - t < 5
    assert out[-1]["content"] == "x" * 50_000
    assert "input_gate:protected_1" in o["reason"]


async def test_oversized_request_is_skipped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hs, "MAX_INPUT_CHARS", 1000)
    msgs = _agent_turn(BASE, "c1", _tool_json())
    out, o = await run_headroom(
        msgs, _cfg(mode="token"), workspace="w", session_id=None, model=None
    )
    assert o["status"] == "skipped" and o["reason"].startswith("input_gate:too_large")
    assert json.dumps(out) == json.dumps(msgs)


async def test_deadline_fails_open(monkeypatch: pytest.MonkeyPatch) -> None:
    def slow(*a: Any, **k: Any) -> Any:
        time.sleep(0.5)
        raise AssertionError("should have timed out first")

    monkeypatch.setattr(hs, "_compress_sync", slow)
    msgs = _agent_turn(BASE, "c1", _tool_json())
    out, o = await run_headroom(
        msgs, _cfg(mode="token"), workspace="w", session_id=None, model=None, deadline_ms=50
    )
    assert o["status"] == "failed_open" and o["reason"].startswith("deadline_exceeded:50ms")
    assert json.dumps(out) == json.dumps(msgs)
    await asyncio.sleep(0.6)  # let the stalled worker finish and free its slot


async def test_exception_fails_open(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*a: Any, **k: Any) -> Any:
        raise ValueError("bad input")

    monkeypatch.setattr(hs, "_compress_sync", boom)
    msgs = _agent_turn(BASE, "c1", _tool_json())
    out, o = await run_headroom(
        msgs, _cfg(mode="token"), workspace="w", session_id=None, model=None
    )
    assert o["status"] == "failed_open" and o["reason"] == "error:ValueError"
    assert json.dumps(out) == json.dumps(msgs)


async def test_unexpected_error_never_escapes(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken_gate(*a: Any, **k: Any) -> Any:
        raise RuntimeError("bug")

    monkeypatch.setattr(hs, "gate", broken_gate)
    msgs = _agent_turn(BASE, "c1", _tool_json())
    out, o = await run_headroom(
        msgs, _cfg(mode="token"), workspace="w", session_id=None, model=None
    )
    assert out is msgs and o["status"] == "failed_open" and o["reason"] == "error:RuntimeError"


async def test_full_pool_skips(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hs, "_inflight", hs.MAX_INFLIGHT)
    msgs = _agent_turn(BASE, "c1", _tool_json())
    _, o = await run_headroom(msgs, _cfg(mode="token"), workspace="w", session_id=None, model=None)
    assert o["status"] == "skipped" and o["reason"].startswith("busy")


async def test_verbosity_steering_is_opt_in_and_labelled() -> None:
    msgs = _agent_turn(BASE, "c1", _tool_json())
    out, o = await run_headroom(
        msgs, _cfg(mode="token"), workspace="w", session_id=None, model=None
    )
    assert o["verbosity_steering"] is False
    out, o = await run_headroom(
        msgs,
        _cfg(mode="token", verbosity_steering=True),
        workspace="w",
        session_id=None,
        model=None,
    )
    assert o["verbosity_steering"] is True
    assert "changes model behaviour" in o["reason"]
    assert out[0]["content"] != msgs[0]["content"]


# ── cache mode ────────────────────────────────────────────────────────────────
async def test_cache_mode_without_session_falls_back_to_token(store: ScopedEncryptedStore) -> None:
    msgs = _agent_turn(BASE, "c1", _tool_json())
    _, o = await run_headroom(msgs, _cfg(mode="cache"), workspace="w", session_id=None, model=None)
    assert o["mode"] == "token" and o["requested_mode"] == "cache"
    assert "cache_fallback:no_session_id" in o["reason"]


async def test_cache_mode_without_key_falls_back_to_token() -> None:
    hs.set_replay_store(
        ScopedEncryptedStore("headroom_replay", client=fakeredis.FakeAsyncRedis(), master_key="")
    )
    try:
        msgs = _agent_turn(BASE, "c1", _tool_json())
        _, o = await run_headroom(
            msgs, _cfg(mode="cache"), workspace="w", session_id="s1", model=None
        )
        assert o["mode"] == "token"
        assert "cache_fallback:store_unavailable:no_secrets_master_key" in o["reason"]
    finally:
        hs.set_replay_store(None)


async def test_cache_mode_redis_down_falls_back_to_token() -> None:
    class Down:
        async def get(self, *a: Any) -> Any:
            raise ConnectionError("down")

        async def set(self, *a: Any, **k: Any) -> Any:
            raise ConnectionError("down")

    hs.set_replay_store(
        ScopedEncryptedStore("headroom_replay", client=Down(), master_key=MASTER_KEY)
    )
    try:
        msgs = _agent_turn(BASE, "c1", _tool_json())
        out, o = await run_headroom(
            msgs, _cfg(mode="cache"), workspace="w", session_id="s1", model=None
        )
        assert o["mode"] == "token" and o["status"] == "applied"
        assert "store_unavailable:redis_error:ConnectionError" in o["reason"]
    finally:
        hs.set_replay_store(None)


async def test_cache_mode_keeps_a_byte_stable_prefix(store: ScopedEncryptedStore) -> None:
    turn1 = _agent_turn(BASE, "c1", _tool_json(tag="a"))
    out1, o1 = await run_headroom(
        turn1, _cfg(mode="cache"), workspace="w", session_id="s1", model="gpt-4o"
    )
    assert o1["mode"] == "cache" and o1["status"] == "applied" and o1["replayed_messages"] == 0

    # The client resends its own (uncompressed) history plus a new tool round.
    turn2 = _agent_turn(turn1, "c2", _tool_json(tag="b"))
    out2, o2 = await run_headroom(
        turn2, _cfg(mode="cache"), workspace="w", session_id="s1", model="gpt-4o"
    )
    assert o2["mode"] == "cache" and o2["replayed_messages"] == len(turn1)
    # What was forwarded last turn is forwarded again, byte for byte.
    assert json.dumps(out2[: len(out1)]) == json.dumps(out1)
    # ...and the new tool output was compressed too.
    assert o2["tokens_saved"] > o1["tokens_saved"]

    turn3 = _agent_turn(turn2, "c3", _tool_json(tag="c"))
    out3, o3 = await run_headroom(
        turn3, _cfg(mode="cache"), workspace="w", session_id="s1", model="gpt-4o"
    )
    assert json.dumps(out3[: len(out2)]) == json.dumps(out2)


async def test_cache_mode_edited_history_replays_only_the_unchanged_prefix(
    store: ScopedEncryptedStore,
) -> None:
    turn1 = _agent_turn(BASE, "c1", _tool_json(tag="a"))
    out1, _ = await run_headroom(
        turn1, _cfg(mode="cache"), workspace="w", session_id="s1", model=None
    )
    edited = [BASE[0], {"role": "user", "content": "Which orders shipped?"}, *turn1[2:]]
    _, o = await run_headroom(
        edited, _cfg(mode="cache"), workspace="w", session_id="s1", model=None
    )
    assert o["replayed_messages"] == 1  # only the system message is unchanged


async def test_cache_mode_failure_still_replays_the_prefix(
    store: ScopedEncryptedStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    turn1 = _agent_turn(BASE, "c1", _tool_json(tag="a"))
    out1, _ = await run_headroom(
        turn1, _cfg(mode="cache"), workspace="w", session_id="s1", model=None
    )

    def boom(*a: Any, **k: Any) -> Any:
        raise ValueError("x")

    monkeypatch.setattr(hs, "_compress_sync", boom)
    turn2 = _agent_turn(turn1, "c2", _tool_json(tag="b"))
    out2, o2 = await run_headroom(
        turn2, _cfg(mode="cache"), workspace="w", session_id="s1", model=None
    )
    assert o2["status"] == "failed_open"
    assert json.dumps(out2[: len(out1)]) == json.dumps(out1)
    assert json.dumps(out2[len(out1) :]) == json.dumps(turn2[len(turn1) :])


# ── the store: encryption and isolation ───────────────────────────────────────
async def test_replay_state_is_encrypted_at_rest(store: ScopedEncryptedStore) -> None:
    turn1 = _agent_turn(BASE, "c1", _tool_json(tag="secretmarker"))
    await run_headroom(turn1, _cfg(mode="cache"), workspace="w", session_id="s1", model=None)
    raw = await store._redis().get(store.key_for("w", "s1"))
    assert raw is not None and raw.startswith(b"rlsec:v1:local:")
    assert b"secretmarker" not in raw and b"order-support" not in raw
    ttl = await store._redis().ttl(store.key_for("w", "s1"))
    assert 0 < ttl <= store.ttl_seconds


async def test_core_secrets_envelope_and_key_rotation() -> None:
    client = fakeredis.FakeAsyncRedis()
    old = Fernet.generate_key().decode()
    new = Fernet.generate_key().decode()
    a = ScopedEncryptedStore("ns", client=client, master_key=old)
    await a.put("w", "s", {"x": 1})
    # A new key prepended: old values still decrypt.
    b = ScopedEncryptedStore("ns", client=client, master_key=f"{new},{old}")
    assert await b.get("w", "s") == {"x": 1}
    # Without the old key they don't (and nothing falls back to returning ciphertext).
    c = ScopedEncryptedStore("ns", client=client, master_key=new)
    assert await c.get("w", "s") is None


async def test_keys_are_scoped_by_workspace_and_session() -> None:
    k = replay_store.scoped_key
    assert k("ns", "wsA", "s1") != k("ns", "wsB", "s1")
    assert k("ns", "wsA", "s1") != k("ns", "wsA", "s2")
    assert k("ns", "a:b", "c") != k("ns", "a", "b:c")
    assert "s1" not in k("ns", "wsA", "s1")


async def test_workspace_b_never_reads_workspace_a_state(store: ScopedEncryptedStore) -> None:
    await store.put("wsA", "shared-session", {"secret": "A"})
    assert await store.get("wsB", "shared-session") is None
    assert await store.get("wsA", "other") is None
    assert await store.get("wsA", "shared-session") == {"secret": "A"}


async def test_isolation_holds_on_key_collision(
    store: ScopedEncryptedStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Force every scope onto one Redis key: the sealed scope still keeps A's state from B.
    monkeypatch.setattr(store, "key_for", lambda workspace, session: "rl:cc:collide")
    await store.put("wsA", "s1", {"secret": "A"})
    assert await store.get("wsB", "s1") is None
    assert await store.get("wsA", "s2") is None
    assert await store.get("wsA", "s1") == {"secret": "A"}

    # Through the stage: B's turn replays nothing of A's.
    turn = _agent_turn(BASE, "c1", _tool_json(tag="a"))
    await run_headroom(turn, _cfg(mode="cache"), workspace="wsA", session_id="s1", model=None)
    _, o = await run_headroom(
        turn, _cfg(mode="cache"), workspace="wsB", session_id="s1", model=None
    )
    assert o["replayed_messages"] == 0


async def test_oversized_state_is_not_stored(monkeypatch: pytest.MonkeyPatch) -> None:
    s = ScopedEncryptedStore(
        "headroom_replay", client=fakeredis.FakeAsyncRedis(), master_key=MASTER_KEY, max_bytes=100
    )
    hs.set_replay_store(s)
    try:
        turn = _agent_turn(BASE, "c1", _tool_json())
        _, o = await run_headroom(
            turn, _cfg(mode="cache"), workspace="w", session_id="s1", model=None
        )
        assert "replay_state_too_large" in o["reason"]
        assert await s.get("w", "s1") is None
    finally:
        hs.set_replay_store(None)


async def test_estimated_token_counts_are_labelled() -> None:
    """Llama's tokenizer is gated on Hugging Face and not baked, so its counts are a
    ~4 chars/token estimate and the outcome says so; gpt-4o uses tiktoken (no label)."""
    msgs = _agent_turn(BASE, "c1", _tool_json())
    _, llama = await run_headroom(
        msgs, _cfg(mode="token"), workspace="w", session_id=None, model="llama3.1:8b"
    )
    _, gpt = await run_headroom(
        msgs, _cfg(mode="token"), workspace="w", session_id=None, model="gpt-4o"
    )
    assert llama["status"] == "applied" and llama["tokens_saved"] > 0
    assert "tokens_estimated" in (llama["reason"] or ""), llama
    assert "tokens_estimated" not in (gpt["reason"] or ""), gpt


async def test_kompress_requested_without_the_model_is_labelled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """On the lite image (no Kompress model) Headroom runs without Kompress; the outcome
    says kompress_unavailable instead of reporting kompress=True."""
    monkeypatch.setattr(hs, "_kompress_ready", False)
    msgs = _agent_turn(BASE, "c1", _tool_json())
    _, o = await run_headroom(
        msgs, _cfg(mode="token", kompress=True), workspace="w", session_id=None, model="gpt-4o"
    )
    assert o["status"] == "applied" and o["tokens_saved"] > 0
    assert o["kompress"] is False
    assert "kompress_unavailable" in (o["reason"] or ""), o
    monkeypatch.setattr(hs, "_kompress_ready", True)
    _, o2 = await run_headroom(
        msgs, _cfg(mode="token", kompress=True), workspace="w", session_id=None, model="gpt-4o"
    )
    assert o2["kompress"] is True and "kompress_unavailable" not in (o2["reason"] or "")
