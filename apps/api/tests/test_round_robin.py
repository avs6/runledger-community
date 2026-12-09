"""Round-robin routing groups rotate through their routes (Wave 5.5 #14).

They used to pick at random (``random.choice``). A Redis counter per group now walks the
routes in a fixed order, shared by every API replica; without Redis the pick is random
and the decision says so."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from runledger_api.services import gateway


def _routes(n: int) -> list[SimpleNamespace]:
    # Deliberately out of order: rotation follows (priority, id).
    return [SimpleNamespace(id=uuid.UUID(int=i + 1), priority=10 - i) for i in range(n)]


@pytest.mark.asyncio
async def test_rotation_walks_every_route_in_order() -> None:
    routes = _routes(3)
    counter = iter(range(1, 8))
    redis = SimpleNamespace(
        incr=AsyncMock(side_effect=lambda _k: next(counter)), expire=AsyncMock()
    )
    with patch("runledger_api.core.redis.redis_client", redis):
        picks = [
            await gateway._round_robin_pick("ws", "grp", routes)  # type: ignore[arg-type]
            for _ in range(7)
        ]
    order = sorted(routes, key=lambda r: (r.priority, str(r.id)))
    assert [p[0] for p in picks] == [*order, *order, order[0]]
    assert [p[1] for p in picks[:3]] == ["1/3", "2/3", "3/3"]
    redis.expire.assert_awaited_once()  # the counter key expires (set on first use)
    assert redis.incr.await_args.args[0] == "rl:gateway:rr:ws:grp"


@pytest.mark.asyncio
async def test_without_redis_the_pick_is_random_and_labelled() -> None:
    redis = SimpleNamespace(incr=AsyncMock(side_effect=ConnectionError("down")), expire=AsyncMock())
    with patch("runledger_api.core.redis.redis_client", redis):
        route, turn = await gateway._round_robin_pick("ws", "grp", _routes(2))  # type: ignore[arg-type]
    assert route is not None and turn == "random(redis_unavailable)"


@pytest.mark.asyncio
async def test_one_turn_per_request_and_dry_run_peeks() -> None:
    routes = _routes(3)
    store = {"n": 0}

    async def incr(_k: str) -> int:
        store["n"] += 1
        return store["n"]

    async def get(_k: str) -> int:
        return store["n"]

    redis = SimpleNamespace(incr=incr, get=get, expire=AsyncMock())
    order = sorted(routes, key=lambda r: (r.priority, str(r.id)))
    with patch("runledger_api.core.redis.redis_client", redis):
        # The preflight picks the primary route, then again in its fallback-step loop.
        turns: dict[str, int] = {}
        first = await gateway._round_robin_pick("ws", "grp", routes, turns=turns)  # type: ignore[arg-type]
        again = await gateway._round_robin_pick("ws", "grp", routes, turns=turns)  # type: ignore[arg-type]
        assert first == again == (order[0], "1/3") and store["n"] == 1
        # The dry run shows the next turn and leaves the counter alone.
        peek = await gateway._round_robin_pick("ws", "grp", routes, advance=False)  # type: ignore[arg-type]
        assert peek == (order[1], "2/3") and store["n"] == 1
        nxt = await gateway._round_robin_pick("ws", "grp", routes, turns={})  # type: ignore[arg-type]
        assert nxt == peek
