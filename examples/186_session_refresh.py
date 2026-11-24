"""
examples/186_session_refresh.py

Dashboard sessions are short-lived keys plus a refresh token (review P-06):

  1. Sign in: the response carries a session key (15 minutes by default) and a refresh
     token valid for the whole session (7 days).
  2. The refresh token is not a bearer key: the API refuses it on normal routes.
  3. POST /auth/refresh trades it for a new session key (the dashboard's BFF does this
     before each key expires; scripts that run longer than a key's lifetime do the same).
  4. Sign-out revokes the session: every key it minted and the refresh token stop working.

Long-running automation should use a workload API key instead. This flow is for tools
that act as a signed-in user.

Required env vars:
  RUNLEDGER_BASE_URL   API, e.g. http://localhost:8201
  RUNLEDGER_EMAIL      a dashboard user's email
  RUNLEDGER_PASSWORD   their password
"""

from __future__ import annotations

import os
import sys
from datetime import UTC, datetime

import httpx

BASE_URL = os.getenv("RUNLEDGER_BASE_URL", "http://localhost:8201")
EMAIL = os.getenv("RUNLEDGER_EMAIL", "")
PASSWORD = os.getenv("RUNLEDGER_PASSWORD", "")

if not EMAIL or not PASSWORD:
    print("Error: RUNLEDGER_EMAIL and RUNLEDGER_PASSWORD are required", file=sys.stderr)
    raise SystemExit(1)

api = httpx.Client(base_url=BASE_URL, timeout=30)


def me(key: str) -> int:
    return api.get("/auth/me", headers={"Authorization": f"Bearer {key}"}).status_code


def main() -> None:
    # 1. Sign in.
    login = api.post("/auth/login", json={"email": EMAIL, "password": PASSWORD})
    login.raise_for_status()
    session = login.json()
    key, refresh = session["api_key"], session["refresh_token"]
    expires = datetime.fromisoformat(session["access_expires_at"])
    minutes = (expires - datetime.now(UTC)).total_seconds() / 60
    print(f"[login] session key valid for ~{minutes:.0f} min; session until {session['refresh_expires_at']}")

    # 2. The refresh token only works at /auth/refresh.
    print(f"[check] /auth/me with the refresh token -> {me(refresh)} (expected 401)")

    # 3. Refresh: a new short-lived key for the same session.
    renewed = api.post("/auth/refresh", json={"refresh_token": refresh})
    renewed.raise_for_status()
    new_key = renewed.json()["api_key"]
    print(f"[refresh] new key works -> {me(new_key)}; new expiry {renewed.json()['access_expires_at']}")

    # 4. Sign out: the whole session ends.
    api.post("/auth/logout", headers={"Authorization": f"Bearer {new_key}"})
    dead = api.post("/auth/refresh", json={"refresh_token": refresh}).status_code
    print(f"[logout] old key -> {me(key)}, refreshed key -> {me(new_key)}, refresh -> {dead} (all 401)")


if __name__ == "__main__":
    main()
