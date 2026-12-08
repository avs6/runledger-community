"""Workspace- and session-scoped, encrypted state for the Context Compiler (W4-A).

The Headroom stage's cache mode needs to remember, per conversation, what it
forwarded last turn so the next turn can resend those exact bytes (the provider's
prompt cache only hits on a byte-identical prefix). That memory holds prompt
content, so it is kept here under four rules:

* **Redis with a TTL.** Nothing is written to local disk; entries expire on their
  own (``HEADROOM_REPLAY_TTL_SECONDS``, default 3600).
* **Scoped keys.** A key is derived from the workspace id and the session id
  (SHA-256 over each, so no delimiter trick can make two scopes share a key, and
  no session id appears in key names).
* **Encrypted values.** Values use the ``core/secrets`` envelope
  (``rlsec:v1:local:<kid>:<fernet-token>``) with the keys in
  ``SECRETS_MASTER_KEY`` (comma-separated; the first encrypts, all decrypt), so
  the API and this service read the same format and rotate the same way. Without
  ``SECRETS_MASTER_KEY`` the store is disabled (no plaintext fallback), except in
  development (``ENVIRONMENT=development``), where, like the API, it uses the key
  derived from ``SECRET_KEY``.
* **Scope bound inside the ciphertext.** The workspace and session ids are sealed
  into the encrypted payload and checked on every read, so even if two scopes
  ever mapped to the same Redis key, one could never read the other's state.

The store is generic (``namespace`` + JSON-able value); the Headroom replay state
is its first user. A later CCR store can reuse it with its own namespace.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import logging
import os
from typing import Any

log = logging.getLogger("context_compiler.replay_store")

PREFIX = "rlsec:v1:"
_FORMAT_VERSION = 1


class StoreUnavailable(RuntimeError):
    """The store can't be used for this request (no key, no Redis, Redis error)."""


def _as_fernet_key(raw: str) -> bytes:
    """Same derivation as ``runledger_api.core.secrets``: a Fernet key or a passphrase."""
    raw = raw.strip()
    try:
        if len(base64.urlsafe_b64decode(raw.encode())) == 32:
            return raw.encode()
    except (binascii.Error, ValueError):
        pass
    return base64.urlsafe_b64encode(hashlib.sha256(raw.encode()).digest())


def _key_id(key: bytes) -> str:
    return hashlib.sha256(key).hexdigest()[:8]


def master_keys(configured: str | None = None) -> list[bytes]:
    raw = configured if configured is not None else os.getenv("SECRETS_MASTER_KEY", "")
    keys = [_as_fernet_key(k) for k in raw.split(",") if k.strip()]
    if not keys and configured is None:
        # Development only, as in the API's core/secrets: fall back to the key derived
        # from SECRET_KEY so cache mode works on a dev stack without extra setup.
        secret_key = os.getenv("SECRET_KEY", "")
        if secret_key and os.getenv("ENVIRONMENT", "").lower() == "development":
            keys = [_as_fernet_key(secret_key)]
    return keys


def _h(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def scoped_key(namespace: str, workspace: str, session: str) -> str:
    """Redis key for one (workspace, session) in ``namespace``.

    Each id is hashed on its own, then the pair is hashed together, so
    ``("a:b", "c")`` and ``("a", "b:c")`` can never collide."""
    ws = _h(workspace)
    return f"rl:cc:{namespace}:v{_FORMAT_VERSION}:{ws[:32]}:{_h(ws + _h(session))[:40]}"


class ScopedEncryptedStore:
    """Encrypted JSON values in Redis, keyed and bound by (workspace, session)."""

    def __init__(
        self,
        namespace: str,
        *,
        redis_url: str | None = None,
        ttl_seconds: int | None = None,
        max_bytes: int | None = None,
        master_key: str | None = None,
        client: Any = None,
    ) -> None:
        self.namespace = namespace
        self.redis_url = (
            redis_url
            if redis_url is not None
            else os.getenv("HEADROOM_REDIS_URL") or os.getenv("REDIS_URL", "")
        )
        self.ttl_seconds = int(
            ttl_seconds
            if ttl_seconds is not None
            else os.getenv("HEADROOM_REPLAY_TTL_SECONDS", "3600")
        )
        self.max_bytes = int(
            max_bytes
            if max_bytes is not None
            else os.getenv("HEADROOM_REPLAY_MAX_BYTES", str(8 * 1024 * 1024))
        )
        self._keys = master_keys(master_key)
        self._client = client

    # ── availability ───────────────────────────────────────────────────────
    def unavailable_reason(self) -> str | None:
        if not self._keys:
            return "no_secrets_master_key"
        if self._client is None and not self.redis_url:
            return "no_redis_url"
        return None

    def _redis(self) -> Any:
        if self._client is None:
            import redis.asyncio as aioredis  # noqa: PLC0415

            # Short timeouts: the store sits on the request path and fails open.
            self._client = aioredis.from_url(
                self.redis_url,
                socket_timeout=0.25,
                socket_connect_timeout=0.25,
                decode_responses=False,
            )
        return self._client

    # ── crypto ─────────────────────────────────────────────────────────────
    def _encrypt(self, plain: bytes) -> bytes:
        from cryptography.fernet import Fernet  # noqa: PLC0415

        key = self._keys[0]
        token = Fernet(key).encrypt(plain).decode()
        return f"{PREFIX}local:{_key_id(key)}:{token}".encode()

    def _decrypt(self, stored: bytes) -> bytes | None:
        from cryptography.fernet import Fernet, InvalidToken  # noqa: PLC0415

        text = stored.decode("utf-8", errors="replace")
        if not text.startswith(f"{PREFIX}local:"):
            return None
        _, _, rest = text.partition(f"{PREFIX}local:")
        kid, _, token = rest.partition(":")
        ordered = sorted(self._keys, key=lambda k: _key_id(k) != kid)
        for key in ordered:
            try:
                return Fernet(key).decrypt(token.encode())
            except InvalidToken:
                continue
        return None

    # ── API ────────────────────────────────────────────────────────────────
    def key_for(self, workspace: str, session: str) -> str:
        return scoped_key(self.namespace, workspace, session)

    async def get(self, workspace: str, session: str) -> Any | None:
        """The value stored for this scope, or None. Raises StoreUnavailable."""
        reason = self.unavailable_reason()
        if reason:
            raise StoreUnavailable(reason)
        try:
            raw = await self._redis().get(self.key_for(workspace, session))
        except Exception as exc:  # noqa: BLE001
            raise StoreUnavailable(f"redis_error:{type(exc).__name__}") from exc
        if raw is None:
            return None
        plain = self._decrypt(raw if isinstance(raw, bytes) else str(raw).encode())
        if plain is None:
            log.warning("replay_store_undecryptable namespace=%s", self.namespace)
            return None
        try:
            envelope = json.loads(plain)
        except ValueError:
            return None
        # The scope is sealed inside the ciphertext: a value written for another
        # workspace or session is never returned, even under a key collision.
        if (
            not isinstance(envelope, dict)
            or envelope.get("ns") != self.namespace
            or envelope.get("ws") != workspace
            or envelope.get("sid") != session
        ):
            log.warning("replay_store_scope_mismatch namespace=%s", self.namespace)
            return None
        return envelope.get("value")

    async def put(self, workspace: str, session: str, value: Any) -> bool:
        """Store ``value`` for this scope. False if it is over ``max_bytes``.

        Raises StoreUnavailable."""
        reason = self.unavailable_reason()
        if reason:
            raise StoreUnavailable(reason)
        plain = json.dumps(
            {
                "v": _FORMAT_VERSION,
                "ns": self.namespace,
                "ws": workspace,
                "sid": session,
                "value": value,
            },
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8")
        if len(plain) > self.max_bytes:
            return False
        sealed = self._encrypt(plain)
        try:
            await self._redis().set(self.key_for(workspace, session), sealed, ex=self.ttl_seconds)
        except Exception as exc:  # noqa: BLE001
            raise StoreUnavailable(f"redis_error:{type(exc).__name__}") from exc
        return True

    async def delete(self, workspace: str, session: str) -> None:
        if self.unavailable_reason():
            return
        try:
            await self._redis().delete(self.key_for(workspace, session))
        except Exception:  # noqa: BLE001
            return
