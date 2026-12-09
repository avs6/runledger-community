"""RFC 3161 trusted timestamps on sealed ledger snapshots (Wave 5.5 #17).

Tokens come from the test TSA in tests/e2e/helpers/mock_tsa.py (real CMS signatures).
A token verifies for its own snapshot only; a changed snapshot, a token for other data,
a forged signature or an unpinned certificate fail; a TSA outage leaves the snapshot
untimestamped for the daily retry."""

from __future__ import annotations

import importlib.util
import uuid
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from runledger_api.services import ledger_anchor
from runledger_api.services import ledger_timestamp as tsa

_HELPER = Path(__file__).resolve().parents[3] / "tests" / "e2e" / "helpers" / "mock_tsa.py"
_spec = importlib.util.spec_from_file_location("mock_tsa", _HELPER)
assert _spec and _spec.loader
mock_tsa = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mock_tsa)


def _snapshot(**kw: Any) -> SimpleNamespace:
    base = {
        "workspace_id": uuid.uuid4(),
        "snapshot_date": date(2026, 12, 8),
        "hash": "a" * 64,
        "prev_hash": "b" * 64,
        "entries_root": "c" * 64,
        "entry_count": 12,
        "key_id": uuid.uuid4(),
        "sealed_at": datetime(2026, 12, 9, 1, 0, tzinfo=UTC),
        "tsa_token": None,
        "tsa_url": None,
        "tsa_time": None,
        "tsa_signer": None,
    }
    return SimpleNamespace(**{**base, **kw})


def _token(authority: Any, digest: bytes, nonce: int = 7, **kw: Any) -> bytes:
    response = authority.build_response(tsa.build_request(digest, nonce), **kw)
    return tsa._token_from_response(response)


def test_token_verifies_for_its_digest_only() -> None:
    authority = mock_tsa.MockTSA()
    digest = tsa.snapshot_digest({"hash": "x"})
    info = tsa.verify_token(_token(authority, digest), digest, nonce=7)
    assert info.signer_subject == "CN=RunLedger test TSA"
    assert info.signer_sha256 == authority.cert_sha256
    assert abs((datetime.now(UTC) - info.gen_time).total_seconds()) < 5
    with pytest.raises(tsa.TimestampError, match="different digest"):
        tsa.verify_token(_token(authority, digest), tsa.snapshot_digest({"hash": "y"}))
    with pytest.raises(tsa.TimestampError, match="nonce"):
        tsa.verify_token(_token(authority, digest, nonce=8), digest, nonce=7)


def test_pinning_and_forged_signatures() -> None:
    authority, other = mock_tsa.MockTSA(), mock_tsa.MockTSA()
    digest = tsa.snapshot_digest({"hash": "x"})
    token = _token(authority, digest)
    tsa.verify_token(token, digest, pin_sha256=authority.cert_sha256)
    with pytest.raises(tsa.TimestampError, match="pinned"):
        tsa.verify_token(token, digest, pin_sha256=other.cert_sha256)
    # Swap in another TSA's certificate: the signature no longer verifies.
    forged = token.replace(_der(authority), _der(other))
    with pytest.raises(tsa.TimestampError, match="signature"):
        tsa.verify_token(forged, digest)


def _der(authority: Any) -> bytes:
    from cryptography.hazmat.primitives.serialization import Encoding

    return bytes(authority.cert.public_bytes(Encoding.DER))


@pytest.mark.asyncio
async def test_timestamp_then_check_and_tamper() -> None:
    authority = mock_tsa.MockTSA()

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["content-type"] == "application/timestamp-query"
        return httpx.Response(200, content=authority.build_response(request.content))

    real_client = httpx.AsyncClient
    snap = _snapshot()
    settings = SimpleNamespace(ledger_tsa_url="https://tsa.example/tsr", ledger_tsa_cert_sha256="")
    with (
        patch("runledger_api.core.config.settings", settings),
        patch.object(
            tsa.httpx,
            "AsyncClient",
            lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw),
        ),
    ):
        db = SimpleNamespace(flush=AsyncMock())
        assert await ledger_anchor.timestamp_snapshot(db, snap) == "timestamped"  # type: ignore[arg-type]
        assert await ledger_anchor.timestamp_snapshot(db, snap) == "already_timestamped"  # type: ignore[arg-type]
        assert (
            snap.tsa_url == "https://tsa.example/tsr" and snap.tsa_signer == "CN=RunLedger test TSA"
        )
        assert ledger_anchor.check_timestamp(snap) == (True, None)  # type: ignore[arg-type]

        snap.hash = "d" * 64  # someone re-signed the day
        ok, detail = ledger_anchor.check_timestamp(snap)  # type: ignore[arg-type]
        assert ok is False and "different digest" in (detail or "")


@pytest.mark.asyncio
async def test_disabled_unsealed_and_outage() -> None:
    db = SimpleNamespace(flush=AsyncMock())
    off = SimpleNamespace(ledger_tsa_url="", ledger_tsa_cert_sha256="")
    with patch("runledger_api.core.config.settings", off):
        assert await ledger_anchor.timestamp_snapshot(db, _snapshot()) == "disabled"  # type: ignore[arg-type]
        assert (
            await ledger_anchor.timestamp_snapshot(db, _snapshot(entries_root=None)) == "unsealed"
        )  # type: ignore[arg-type]
    on = SimpleNamespace(ledger_tsa_url="https://tsa.example/tsr", ledger_tsa_cert_sha256="")
    real_client = httpx.AsyncClient
    with (
        patch("runledger_api.core.config.settings", on),
        patch.object(
            tsa.httpx,
            "AsyncClient",
            lambda **kw: real_client(
                transport=httpx.MockTransport(lambda r: httpx.Response(503)), **kw
            ),
        ),
    ):
        snap = _snapshot()
        outcome = await ledger_anchor.timestamp_snapshot(db, snap)  # type: ignore[arg-type]
    assert outcome == "failed: TSA answered HTTP 503" and snap.tsa_token is None
    assert ledger_anchor.check_timestamp(snap) == (None, "not timestamped")  # type: ignore[arg-type]
