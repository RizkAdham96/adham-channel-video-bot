"""Post each approved episode to YouTube Shorts as well.

Uses the official YouTube Data API v3 with Adham's own OAuth client
(secrets YT_CLIENT_ID, YT_CLIENT_SECRET, YT_REFRESH_TOKEN). A vertical video
under 3 minutes is published as a Short automatically. The cloned voice is
declared as synthetic media (status.containsSyntheticMedia), YouTube's own
disclosure, like the AI label on Instagram.

Until Google audits the API project, YouTube keeps API uploads private; set
uploads are public (Google confirmed on 2026-12-21 that no audit is needed); set the repository variable YT_PRIVACY to "private" to change that.
"""

from __future__ import annotations

import json
import os
from urllib.parse import urlencode
from urllib.request import Request, urlopen

TOKEN_URL = "https://oauth2.googleapis.com/token"
UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status"


def configured() -> bool:
    return all(os.getenv(k, "").strip() for k in ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN"))


def access_token(opener=urlopen) -> str:
    body = urlencode({
        "client_id": os.environ["YT_CLIENT_ID"].strip(),
        "client_secret": os.environ["YT_CLIENT_SECRET"].strip(),
        "refresh_token": os.environ["YT_REFRESH_TOKEN"].strip(),
        "grant_type": "refresh_token",
    }).encode()
    with opener(Request(TOKEN_URL, data=body, method="POST"), timeout=30) as response:
        return json.loads(response.read().decode())["access_token"]


def metadata(title: str, description: str, tags: list[str]) -> dict:
    title = title.strip()
    if "#shorts" not in title.lower():
        title = f"{title[:90].rstrip()} #Shorts"
    return {
        "snippet": {
            "title": title[:100],
            "description": description[:4900],
            "tags": [t.lstrip("#") for t in tags][:15],
            "categoryId": "27",  # Education
            "defaultLanguage": "fr",
            "defaultAudioLanguage": "fr",
        },
        "status": {
            "privacyStatus": os.getenv("YT_PRIVACY", "").strip() or "public",
            "selfDeclaredMadeForKids": False,
            "containsSyntheticMedia": True,
        },
    }


def upload_short(video_bytes: bytes, title: str, description: str, tags: list[str], opener=urlopen) -> str:
    """Upload and return the video id."""
    token = access_token(opener)
    meta = json.dumps(metadata(title, description, tags)).encode()
    start = Request(UPLOAD_URL, data=meta, method="POST", headers={
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json; charset=UTF-8",
        "X-Upload-Content-Type": "video/mp4",
        "X-Upload-Content-Length": str(len(video_bytes)),
    })
    with opener(start, timeout=60) as response:
        location = response.headers.get("Location")
    if not location:
        raise RuntimeError("YouTube did not return an upload address")
    put = Request(location, data=video_bytes, method="PUT", headers={
        "Authorization": f"Bearer {token}", "Content-Type": "video/mp4"})
    with opener(put, timeout=600) as response:
        return json.loads(response.read().decode())["id"]


def download(url: str, opener=urlopen) -> bytes:
    with opener(Request(url, headers={"User-Agent": "arm-video-bot"}), timeout=300) as response:
        return response.read()


def set_public(video_ids: list[str], opener=urlopen) -> None:
    """Switch already uploaded videos to public (videos.update, status part)."""
    token = access_token(opener)
    for vid in video_ids:
        body = json.dumps({"id": vid, "status": {"privacyStatus": "public", "selfDeclaredMadeForKids": False,
                                                  "containsSyntheticMedia": True}}).encode()
        req = Request("https://www.googleapis.com/youtube/v3/videos?part=status", data=body, method="PUT",
                      headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
        try:
            with opener(req, timeout=60) as response:
                print(vid, json.loads(response.read().decode())["status"]["privacyStatus"])
        except Exception as exc:  # noqa: BLE001
            detail = getattr(exc, "read", lambda: b"")().decode()[:300]
            print(vid, "FAILED", exc, detail)


if __name__ == "__main__":
    import sys
    set_public(sys.argv[1:])
