"""Provision cloud watchlist sync for this PC's StockAlert install.

Generates a random sync credential, stores it where the desktop app reads it
(Windows Credential Manager plus %APPDATA%/StockAlert/cloud_sync.json), and
writes only its SHA-256 to the cloud monitor's D1 ``users`` row. The
credential itself is never printed.

Run from the repo root (needs an authenticated wrangler in worker/):

    python scripts/provision_cloud_sync.py --user REPLACE_WITH_CLOUD_USER_ID

``--rotate`` replaces an existing credential. Restart StockAlert afterwards so
the background service picks it up.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import secrets
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from stockalert.core.cloud_sync import get_sync_token, set_sync_token  # noqa: E402


def d1(sql: str) -> list[dict]:
    """Run one SQL statement against production D1 and return result rows."""
    npx = shutil.which("npx") or shutil.which("npx.cmd")
    if npx is None:
        raise SystemExit("npx not found on PATH")
    out = subprocess.run(
        [npx, "wrangler", "d1", "execute", "stockalert", "--remote", "--json", "--command", sql],
        cwd=ROOT / "worker",
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    data = json.loads(out[out.index("[") :])
    return data[0]["results"]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--user", required=True, help="Cloud users.id to link this PC to")
    parser.add_argument("--rotate", action="store_true", help="Replace an existing credential")
    args = parser.parse_args()

    if not re.fullmatch(r"[A-Za-z0-9_.\-]{1,64}", args.user):
        raise SystemExit("invalid --user")
    if get_sync_token() and not args.rotate:
        raise SystemExit("This PC already has a sync credential. Use --rotate to replace it.")
    if not d1(f"SELECT id FROM users WHERE id = '{args.user}'"):
        raise SystemExit(f"No cloud user with id {args.user!r}")

    credential = secrets.token_urlsafe(32)
    digest = hashlib.sha256(credential.encode("utf-8")).hexdigest()

    # Cloud first: if this fails, the PC keeps its old credential (or none).
    d1(f"UPDATE users SET sync_token_hash = '{digest}' WHERE id = '{args.user}'")
    if not d1(f"SELECT id FROM users WHERE id = '{args.user}' AND sync_token_hash = '{digest}'"):
        raise SystemExit("Cloud update did not apply")

    set_sync_token(credential)
    if get_sync_token() != credential:
        raise SystemExit("Stored credential did not read back")

    print(f"Cloud sync provisioned for user {args.user}. Restart StockAlert to start syncing.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
