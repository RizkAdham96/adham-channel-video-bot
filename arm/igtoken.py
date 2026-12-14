"""Keep the Instagram token alive without Adham re-generating it every 60 days.

An Instagram-Login token lasts 60 days and can be refreshed once it is at
least 24 hours old. GitHub Actions cannot update its own secrets, so the
newest token is stored in the repository as an AES-256 encrypted file
(state/arm_ig_token.enc). The key is derived from the ARM_INSTAGRAM_ACCESS_TOKEN
secret itself, which only exists in the repository's secrets: the file is
useless without it. If Adham ever pastes a new token into the secret, the old
file no longer decrypts and the new secret simply takes over.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import urlopen

TOKEN_FILE = Path("state/arm_ig_token.enc")
META_FILE = Path("state/arm_ig_token.json")
REFRESH_EVERY = timedelta(days=6)
REFRESH_URL = "https://graph.instagram.com/refresh_access_token"


def _key(secret: str) -> str:
    return hashlib.sha256(("arm-ig-token:" + secret.strip()).encode("utf-8")).hexdigest()


def _openssl(args: list[str], key: str, data: bytes) -> bytes:
    result = subprocess.run(
        [shutil.which("openssl") or "openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-iter", "200000",
         "-md", "sha256", "-pass", "env:ARM_IG_KEY", *args],
        input=data, capture_output=True, env={**os.environ, "ARM_IG_KEY": key},
    )
    if result.returncode != 0:
        raise RuntimeError("the stored Instagram token could not be processed")
    return result.stdout


def current_token(secret: str | None = None, path: Path = TOKEN_FILE) -> str:
    """The newest usable token: the stored refreshed one, else the secret."""
    secret = (secret if secret is not None else os.getenv("ARM_INSTAGRAM_ACCESS_TOKEN", "")).strip()
    if secret and path.exists():
        try:
            stored = _openssl(["-d", "-a"], _key(secret), path.read_bytes()).decode("utf-8").strip()
            if stored:
                return stored
        except RuntimeError:
            pass  # the secret was replaced: the new secret wins
    return secret


def _save(token: str, secret: str, path: Path = TOKEN_FILE) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_openssl(["-salt", "-a"], _key(secret), token.encode("utf-8")))


def _refresh_request(token: str) -> dict:
    url = f"{REFRESH_URL}?{urlencode({'grant_type': 'ig_refresh_token', 'access_token': token})}"
    with urlopen(url, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


def refresh_if_due(*, now: datetime | None = None, secret: str | None = None, request=_refresh_request,
                   token_path: Path = TOKEN_FILE, meta_path: Path = META_FILE) -> str:
    """Refresh the token when the last refresh is older than six days. Returns what happened."""
    now = now or datetime.now(timezone.utc)
    secret = (secret if secret is not None else os.getenv("ARM_INSTAGRAM_ACCESS_TOKEN", "")).strip()
    if not secret:
        return "no Instagram token configured"
    token = current_token(secret, token_path)
    if not token.upper().startswith("IG"):
        return "token is not an Instagram-Login token; not refreshed"
    meta = json.loads(meta_path.read_text()) if meta_path.exists() else {}
    last = meta.get("refreshed_at")
    if last and now - datetime.fromisoformat(last) < REFRESH_EVERY:
        return f"token fresh (last refresh {last[:10]})"
    try:
        data = request(token)
    except (HTTPError, URLError, TimeoutError, ValueError) as exc:
        return f"refresh failed ({exc.__class__.__name__}); will retry next run"
    new_token = str(data.get("access_token", "")).strip()
    if not new_token:
        return "refresh returned no token; will retry next run"
    _save(new_token, secret, token_path)
    expires = now + timedelta(seconds=int(data.get("expires_in", 0) or 0))
    meta_path.parent.mkdir(parents=True, exist_ok=True)
    meta_path.write_text(json.dumps({"refreshed_at": now.isoformat(timespec="seconds"),
                                     "expires_at": expires.isoformat(timespec="seconds")}, indent=2))
    return f"token refreshed, valid until {expires.date()}"


if __name__ == "__main__":
    print(refresh_if_due(), file=sys.stderr)
