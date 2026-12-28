"""Post the approved episode on Adham's personal LinkedIn profile.

Uses LinkedIn's self-serve "Share on LinkedIn" access (scope w_member_social)
with the REST Videos and Posts APIs. The token comes from LinkedIn's token
generator and lasts 60 days; there is no refresh for self-serve apps, so the bot
reminds Adham on Telegram before it runs out and when LinkedIn refuses it.

Company page posting needs the Community Management API (LinkedIn review); when
LINKEDIN_ORG_ID is set later, the same video is also posted as the page.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

API = "https://api.linkedin.com"
TOKEN_TOOL = "https://www.linkedin.com/developers/tools/oauth/token-generator?clientId=78z4sx4qvdubch"
STATE = Path("state/arm_linkedin.json")
RESERVED = "\\|{}@[]()<>#*_~"


def token() -> str:
    return os.getenv("LINKEDIN_ACCESS_TOKEN", "").strip()


def configured() -> bool:
    return bool(token())


def _version() -> str:
    return os.getenv("LINKEDIN_VERSION", "202611")


def _call(method: str, url: str, body=None, *, raw: bytes | None = None, headers: dict | None = None):
    hdrs = {"Authorization": f"Bearer {token()}", "LinkedIn-Version": _version(),
            "X-Restli-Protocol-Version": "2.0.0", **(headers or {})}
    data = raw
    if body is not None:
        data = json.dumps(body).encode()
        hdrs["Content-Type"] = "application/json"
    req = Request(url, data=data, method=method, headers=hdrs)
    try:
        with urlopen(req, timeout=300) as r:
            text = r.read()
            return (json.loads(text) if text.strip() else {}), dict(r.headers)
    except HTTPError as exc:
        detail = exc.read()[:300].decode(errors="replace")
        if exc.code == 401:
            raise ExpiredToken(detail) from exc
        raise RuntimeError(f"LinkedIn {exc.code}: {detail}") from exc


class ExpiredToken(RuntimeError):
    pass


def person_urn() -> str:
    data, _ = _call("GET", f"{API}/v2/userinfo")
    return f"urn:li:person:{data['sub']}"


def escape(text: str) -> str:
    """LinkedIn's post text treats these characters as markup; hashtags get their own syntax."""
    out = []
    for word in re.split(r"(\s+)", text):
        tag = re.fullmatch(r"#(\w+)", word)
        if tag:
            out.append("{hashtag|\\#|" + tag.group(1) + "}")
        else:
            out.append("".join("\\" + c if c in RESERVED else c for c in word))
    return "".join(out)


def caption_for_linkedin(caption: str, limit_tags: int = 3) -> str:
    """Instagram caption -> LinkedIn: same text, no hashtag wall, 3 tags at the end."""
    lines = caption.strip().splitlines()
    tags = re.findall(r"#\w+", caption)
    body = [line for line in lines if not re.fullmatch(r"(\s*#\w+\s*)+", line)]
    text = "\n".join(body).strip()
    text = re.sub(r"\n{3,}", "\n\n", text)
    keep = []
    for t in ["#PME", "#MarketingDigital", *tags]:
        if t.lower() not in {k.lower() for k in keep}:
            keep.append(t)
    return f"{text}\n\n{' '.join(keep[:limit_tags])}"


def upload_video(owner: str, video: Path) -> str:
    size = video.stat().st_size
    init, _ = _call("POST", f"{API}/rest/videos?action=initializeUpload", {"initializeUploadRequest": {
        "owner": owner, "fileSizeBytes": size, "uploadCaptions": False, "uploadThumbnail": False}})
    value = init["value"]
    etags = []
    with video.open("rb") as f:
        for part in value["uploadInstructions"]:
            f.seek(part["firstByte"])
            chunk = f.read(part["lastByte"] - part["firstByte"] + 1)
            req = Request(part["uploadUrl"], data=chunk, method="PUT",
                          headers={"Content-Type": "application/octet-stream"})
            with urlopen(req, timeout=300) as r:
                etags.append(r.headers.get("ETag", "").strip('"'))
    _call("POST", f"{API}/rest/videos?action=finalizeUpload", {"finalizeUploadRequest": {
        "video": value["video"], "uploadToken": value.get("uploadToken", ""), "uploadedPartIds": etags}})
    return value["video"]


def post_video(author: str, video_urn: str, text: str, title: str) -> str:
    _, headers = _call("POST", f"{API}/rest/posts", {
        "author": author, "commentary": escape(text), "visibility": "PUBLIC",
        "distribution": {"feedDistribution": "MAIN_FEED", "targetEntities": [], "thirdPartyDistributionChannels": []},
        "content": {"media": {"title": title[:200], "id": video_urn}},
        "lifecycleState": "PUBLISHED", "isReshareDisabledByAuthor": False})
    urn = headers.get("x-restli-id") or headers.get("X-RestLi-Id") or ""
    return f"https://www.linkedin.com/feed/update/{urn}" if urn else ""


def publish(video: Path, caption: str, title: str) -> list[str]:
    """Post on the profile, and on the company page when LINKEDIN_ORG_ID is set. Returns links."""
    text = caption_for_linkedin(caption)
    me = person_urn()
    links = [post_video(me, upload_video(me, video), text, title)]
    org = os.getenv("LINKEDIN_ORG_ID", "").strip()
    if org:
        org_urn = f"urn:li:organization:{org}"
        links.append(post_video(org_urn, upload_video(org_urn, video), text, title))
    return links


def expired_message() -> str:
    return ("🔑 LinkedIn : la connexion a expiré (elle dure 60 jours). Pour la renouveler : ouvrez "
            f"{TOKEN_TOOL} → cochez openid, profile, w_member_social → Request access token → copiez le jeton, "
            "puis remplacez le secret LINKEDIN_ACCESS_TOKEN sur GitHub (dépôt adham-rizk-marketing-videos).")


def check_expiry(now=None, path: Path = STATE, warn_after_days: int = 53) -> str:
    """Remember when the current token was first seen; return a reminder 7 days before it expires."""
    import hashlib
    from datetime import date
    if not configured():
        return ""
    today = now or date.today()
    fingerprint = hashlib.sha256(token().encode()).hexdigest()[:16]
    data = json.loads(path.read_text()) if path.exists() else {}
    if data.get("fingerprint") != fingerprint:
        data = {"fingerprint": fingerprint, "since": today.isoformat()}
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data) + "\n")
    age = (today - date.fromisoformat(data["since"])).days
    if warn_after_days <= age < 60 and data.get("warned") != today.isoformat():
        data["warned"] = today.isoformat()
        path.write_text(json.dumps(data) + "\n")
        return f"⏳ LinkedIn : la connexion expire dans {60 - age} jours. " + expired_message().split(" : ", 1)[1]
    return ""
