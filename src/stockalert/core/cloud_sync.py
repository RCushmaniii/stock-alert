"""
Desktop -> cloud watchlist sync.

The desktop app is where a user sets thresholds. The cloud monitor
(Cloudflare Worker ``stockalert-monitor``) runs every 5 minutes whether or not
this PC is awake, and is the only WhatsApp sender. This module pushes the
watchlist to the Worker's ``POST /sync`` whenever the config changes.

While the last sync succeeded, the desktop app does not send WhatsApp price
alerts itself (Windows notifications continue). If the cloud cannot be
reached, the desktop app goes back to sending them, so a cloud outage
duplicates alerts at worst and never silences them.

Each install authenticates with its own random token, kept in Windows
Credential Manager with a fallback file next to config.json. The Worker
stores only its SHA-256. ``scripts/provision_cloud_sync.py`` creates one.
"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from pathlib import Path
from typing import TYPE_CHECKING, Any

from stockalert.core.paths import get_app_data_dir

if TYPE_CHECKING:
    from stockalert.core.config import ConfigManager

logger = logging.getLogger(__name__)

SYNC_URL = "https://stockalert-monitor.rcushmaniii.workers.dev/sync"
TIMEOUT_SECONDS = 15

_KEYRING_SERVICE = "StockAlert"
_KEYRING_NAME = "CloudSyncToken"
_FALLBACK_FILE = "cloud_sync.json"


def _fallback_path() -> Path:
    return get_app_data_dir() / _FALLBACK_FILE


def get_sync_token() -> str | None:
    """The stored sync token, or None if this install was never provisioned."""
    try:
        import keyring  # noqa: PLC0415 - deferred: can fail in frozen builds

        token = keyring.get_password(_KEYRING_SERVICE, _KEYRING_NAME)
        if token:
            return token
    except Exception as e:  # keyring can fail in frozen builds
        logger.debug(f"Keyring read failed for cloud sync token: {e}")
    try:
        path = _fallback_path()
        if path.exists():
            value = json.loads(path.read_text(encoding="utf-8")).get("token")
            return value if isinstance(value, str) and value else None
    except (OSError, ValueError) as e:
        logger.warning(f"Unreadable cloud sync file: {e}")
    return None


def set_sync_token(token: str) -> None:
    """Store the sync token in Credential Manager and the fallback file.

    Both, because keyring has failed in frozen builds before (see
    docs/LESSONS_LEARNED.md) and the background service must be able to read
    it. The fallback file is separate from config.json so ConfigManager saves
    never drop it.
    """
    try:
        import keyring  # noqa: PLC0415 - deferred: can fail in frozen builds

        keyring.set_password(_KEYRING_SERVICE, _KEYRING_NAME, token)
    except Exception as e:
        logger.warning(f"Keyring write failed for cloud sync token: {e}")
    path = _fallback_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"token": token}), encoding="utf-8")


def build_payload(config_manager: ConfigManager) -> dict[str, Any]:
    """The full watchlist plus the WhatsApp toggle, in the Worker's shape."""
    watches = []
    for ticker in config_manager.get_tickers():
        watches.append(
            {
                "symbol": str(ticker["symbol"]).upper(),
                "name": ticker.get("name") or None,
                "low_threshold": ticker.get("low_threshold"),
                "high_threshold": ticker.get("high_threshold"),
                "enabled": bool(ticker.get("enabled", True)),
            }
        )
    whatsapp = bool(config_manager.get("settings.alerts.whatsapp_enabled", False))
    return {"whatsapp_enabled": whatsapp, "watches": watches}


def push_watchlist(config_manager: ConfigManager, token: str) -> bool:
    """Send the watchlist to the cloud monitor.

    Returns:
        True if the Worker accepted it.
    """
    body = json.dumps(build_payload(config_manager)).encode("utf-8")
    request = urllib.request.Request(
        SYNC_URL,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
            "User-Agent": "StockAlert-Desktop",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            result = json.loads(response.read().decode("utf-8") or "{}")
        logger.info(
            f"Cloud sync OK: {result.get('enabled')} of {result.get('watches')} "
            f"watches enabled, WhatsApp {'on' if result.get('whatsapp_enabled') else 'off'}"
        )
        return bool(result.get("ok"))
    except urllib.error.HTTPError as e:
        # Never log the response body wholesale or the request headers.
        logger.error(f"Cloud sync rejected: HTTP {e.code}")
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
        logger.warning(f"Cloud sync failed (will retry): {e}")
    return False
