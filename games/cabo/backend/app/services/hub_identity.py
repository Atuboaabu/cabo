"""Hub identity verification client.

CABO no longer owns accounts or sessions. Every request that needs a player
identity forwards the browser's `hub_session_token` to the Hub internal
verification endpoint and uses the returned `user_id` as the stable key.
"""
import hashlib
import threading
import time
from dataclasses import dataclass
from uuid import UUID

import httpx

from app.config import settings


@dataclass(frozen=True)
class HubIdentity:
    user_id: UUID
    display_name: str


class HubUnavailableError(Exception):
    pass


# Verification results may be cached for at most 60 seconds (hub contract).
# Only token digests are kept in memory; the session token itself never is.
_MAX_CACHE_ENTRIES = 10000
_cache: dict[str, tuple[HubIdentity, float]] = {}
_cache_lock = threading.Lock()


def _cache_key(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _read_cache(key: str) -> HubIdentity | None:
    now = time.monotonic()
    with _cache_lock:
        entry = _cache.get(key)
        if entry is None:
            return None
        identity, expires_at = entry
        if expires_at <= now:
            _cache.pop(key, None)
            return None
        return identity


def _write_cache(key: str, identity: HubIdentity) -> None:
    ttl = min(settings.hub_identity_cache_seconds, 60)
    with _cache_lock:
        if len(_cache) >= _MAX_CACHE_ENTRIES:
            _cache.clear()
        _cache[key] = (identity, time.monotonic() + ttl)


def _drop_cache(key: str) -> None:
    with _cache_lock:
        _cache.pop(key, None)


def verify_session(token: str) -> HubIdentity | None:
    if not settings.hub_service_key:
        raise HubUnavailableError("hub service key is not configured")

    key = _cache_key(token)
    cached = _read_cache(key)
    if cached is not None:
        return cached

    try:
        response = httpx.post(
            settings.hub_verify_url,
            headers={
                "Authorization": f"Bearer {settings.hub_service_key}",
                "X-Hub-Session-Token": token,
            },
            timeout=httpx.Timeout(3.0),
        )
    except httpx.HTTPError as exc:
        raise HubUnavailableError("hub verification request failed") from exc

    if response.status_code == 401:
        _drop_cache(key)
        return None
    if response.status_code != 200:
        raise HubUnavailableError(
            f"hub verification returned status {response.status_code}"
        )

    try:
        payload = response.json()
        identity = HubIdentity(
            user_id=UUID(payload["user"]["id"]),
            display_name=str(payload["user"]["display_name"]),
        )
    except (ValueError, KeyError, TypeError) as exc:
        raise HubUnavailableError("hub verification response is invalid") from exc

    _write_cache(key, identity)
    return identity
