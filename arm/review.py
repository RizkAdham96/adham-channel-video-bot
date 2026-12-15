"""Approval by GitHub issue.

Each new video opens an issue labelled "arm-a-valider" with the video, the
caption and the source. Adham answers in a comment from the GitHub app:

  /publier            posts it to Instagram with the proposed caption
  /publier            followed by new lines: posts it with that caption instead
  /refuser            drops it

Only the repository owner's comments count.
"""

from __future__ import annotations

import base64
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from arm.state import ArmLog

LABEL_PENDING = "arm-a-valider"
LABEL_DONE = "arm-publiee"
LABEL_DROPPED = "arm-refusee"
RELEASE_TAG = "arm-review"
PAYLOAD_RE = re.compile(r"<!-- ARM_PAYLOAD ([A-Za-z0-9+/=]+) -->")
API = "https://api.github.com"


class GitHub:
    def __init__(self, repository: str, token: str):
        self.repository = repository
        self.token = token

    def call(self, method: str, path: str, payload: dict | None = None, *, data: bytes | None = None,
             content_type: str = "application/json", base: str = API) -> dict | list | None:
        url = path if path.startswith("http") else f"{base}/repos/{self.repository}{path}"
        body = data if data is not None else (json.dumps(payload).encode() if payload is not None else None)
        request = Request(url, data=body, method=method, headers={
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github+json",
            "Content-Type": content_type,
            "User-Agent": "arm-video-bot",
        })
        try:
            with urlopen(request, timeout=120) as response:
                raw = response.read()
        except HTTPError as exc:
            if exc.code == 404 and method == "GET":
                raise FileNotFoundError(url) from exc
            if exc.code == 422 and path == "/labels":
                return None  # label already exists
            raise RuntimeError(f"GitHub {method} {path} failed: {exc.code} {exc.read()[:300]!r}") from exc
        return json.loads(raw) if raw else None

    def release(self) -> dict:
        try:
            return self.call("GET", f"/releases/tags/{RELEASE_TAG}")  # type: ignore[return-value]
        except FileNotFoundError:
            return self.call("POST", "/releases", {  # type: ignore[return-value]
                "tag_name": RELEASE_TAG, "name": "Adham Rizk Marketing — vidéos à valider",
                "body": "Vidéos en attente de validation. Supprimées après publication ou refus.",
                "prerelease": True,
            })

    def upload(self, path: Path, content_type: str) -> dict:
        release = self.release()
        # A unique name per upload: a leftover asset with the same name would be refused.
        name = f"{path.stem}-{int(time.time())}{path.suffix}"
        upload_url = release["upload_url"].split("{", 1)[0]
        return self.call("POST", f"{upload_url}?name={name}", data=path.read_bytes(), content_type=content_type)  # type: ignore[return-value]

    def delete_asset(self, asset_id: int) -> None:
        try:
            self.call("DELETE", f"/releases/assets/{asset_id}")
        except RuntimeError:
            pass

    def cleanup_assets(self, keep_extra: set[int] | None = None) -> int:
        """Delete staged files that no open review issue or scheduled carousel still points to."""
        try:
            release = self.release()
            issues = self.call("GET", f"/issues?labels={LABEL_PENDING}&state=open&per_page=100") or []
        except Exception:
            return 0
        keep: set[int] = set(keep_extra or ())
        for issue in issues:  # type: ignore[union-attr]
            try:
                keep.update(int(a) for a in decode_payload(issue.get("body", "")).get("asset_ids", []))
            except ValueError:
                continue
        removed = 0
        for asset in release.get("assets", []):
            if int(asset["id"]) not in keep:
                self.delete_asset(int(asset["id"]))
                removed += 1
        return removed

    def ensure_labels(self) -> None:
        for name, color in ((LABEL_PENDING, "00A7C8"), (LABEL_DONE, "2DA44E"), (LABEL_DROPPED, "8C959F")):
            self.call("POST", "/labels", {"name": name, "color": color})

    def comment(self, number: int, text: str) -> None:
        if getattr(self, "notify", None):
            self.notify(text)
        self.call("POST", f"/issues/{number}/comments", {"body": text})

    def close(self, number: int, label: str) -> None:
        self.call("PATCH", f"/issues/{number}", {"state": "closed", "labels": [label]})


def encode_payload(payload: dict) -> str:
    return base64.b64encode(json.dumps(payload, ensure_ascii=False).encode()).decode()


def decode_payload(body: str) -> dict:
    match = PAYLOAD_RE.search(body or "")
    if not match:
        raise ValueError("this issue carries no video payload")
    return json.loads(base64.b64decode(match.group(1)).decode())


def issue_body(*, video_url: str, thumb_url: str, caption: str, spoken: str, source_name: str,
               source_url: str, duration: float, payload: dict, extra: str = "", previews: str = "") -> str:
    quoted_caption = "\n".join(f"> {line}" if line else ">" for line in caption.splitlines())
    return f"""### 🎬 Nouvelle vidéo à valider ({duration:.0f} s)

**[▶️ Regarder la vidéo]({video_url})**

<a href="{video_url}"><img src="{thumb_url}" width="300" alt="Aperçu"></a>

**Série :** {source_name}

**Légende proposée :**
{quoted_caption}

{extra}

{previews}

<details><summary>Texte lu en voix off</summary>

{spoken}
</details>

---
**Répondez en commentaire :**
- `/publier` → publiée sur Instagram avec cette légende
- `/publier` puis, à la ligne, votre propre légende → publiée avec votre légende
- `/refuser` → supprimée et refaite au prochain passage
- `/refuser` puis, à la ligne, ce qu'il faut changer → refaite en tenant compte de votre commentaire

⚠️ Écoutez la voix avant de publier : le bot ne peut pas l'entendre.

<!-- ARM_PAYLOAD {encode_payload(payload)} -->
"""


def parse_command(comment: str) -> tuple[str, str]:
    """Return (command, custom caption). command is 'publish', 'refuse' or ''."""
    text = (comment or "").strip()
    first, _, rest = text.partition("\n")
    word = first.strip().lower()
    if word.startswith("/publier"):
        inline = first.strip()[len("/publier"):].strip()
        caption = "\n".join(x for x in (inline, rest.strip()) if x)
        return "publish", caption
    if word.startswith("/refuser"):
        inline = first.strip()[len("/refuser"):].strip()
        return "refuse", "\n".join(x for x in (inline, rest.strip()) if x)
    return "", ""


def create_labeled_reel(publisher, video_url: str, caption: str, cover_url: str = "") -> tuple[str, bool]:
    """Create the Reel container with Instagram's "AI info" disclosure.

    The voiceover is Adham's cloned voice: realistic AI audio, which Instagram
    asks creators to label (labeled posts keep their reach; unlabeled ones lose
    recommendations). If the API refuses the flag, the Reel is created without
    it and the caller tells Adham to add the label in the app.
    """
    params = {
        "media_type": "REELS",
        "video_url": video_url,
        "caption": caption,
        "share_to_feed": "true",
        "is_ai_generated": "true",
        "access_token": publisher.access_token,
    }
    if cover_url:
        params["cover_url"] = cover_url
    try:
        response = publisher.transport.post(publisher._url(f"{publisher.ig_user_id}/media"), params)
        if response.get("id"):
            return str(response["id"]), True
    except Exception as exc:
        if "is_ai_generated" not in str(exc) and "param" not in str(exc).lower():
            raise
    return publisher.create_reel_container(video_url, caption), False


def post_to_youtube(payload: dict, caption: str, uploader=None) -> str:
    """Upload the approved video as a Short. Returns a line for the issue comment."""
    from arm import youtube
    if uploader is None and not youtube.configured():
        return ""
    try:
        video = youtube.download(payload["video_url"])
        title = payload.get("yt_title") or caption.splitlines()[0]
        tags = re.findall(r"#(\w+)", caption)
        video_id = (uploader or youtube.upload_short)(video, title, caption, tags)
        privacy = os.getenv("YT_PRIVACY", "").strip() or "private"
        suffix = "" if privacy == "public" else " (privée en attendant l'audit Google : rendez-la publique dans YouTube Studio)"
        return f"\n\n▶️ YouTube Shorts : https://youtube.com/shorts/{video_id}{suffix}"
    except Exception as exc:  # YouTube must never block the Instagram post
        return f"\n\n⚠️ YouTube Shorts a échoué : `{str(exc)[:200]}`"


def post_to_linkedin(payload: dict, caption: str, poster=None) -> str:
    """Post the approved video on Adham's LinkedIn profile. Returns a line for the comment."""
    from arm import linkedin
    if poster is None and not linkedin.configured():
        return ""
    try:
        from arm import youtube
        video = youtube.download(payload["video_url"])
        title = payload.get("yt_title") or caption.splitlines()[0]
        links = (poster or linkedin.publish)(video, caption, title)
        return "".join(f"\n\n💼 LinkedIn : {link or 'publié'}" for link in links)
    except linkedin.ExpiredToken:
        return "\n\n⚠️ " + linkedin.expired_message()
    except Exception as exc:  # LinkedIn must never block the Instagram post
        return f"\n\n⚠️ LinkedIn a échoué : `{str(exc)[:200]}`"


def handle_event(event: dict, gh: GitHub, log: ArmLog, publisher_factory, uploader=None) -> str:
    issue = event.get("issue") or {}
    comment = event.get("comment") or {}
    labels = {label.get("name") for label in issue.get("labels", [])}
    if LABEL_PENDING not in labels or issue.get("state") != "open":
        return "ignored: not a pending video"
    owner = gh.repository.split("/")[0].lower()
    if (comment.get("user") or {}).get("login", "").lower() != owner:
        return "ignored: only the owner can approve"
    command, text = parse_command(comment.get("body", ""))
    if not command:
        return "ignored: no command"

    number = int(issue["number"])
    payload = decode_payload(issue.get("body", ""))
    if command == "refuse":
        for asset_id in payload.get("asset_ids", []):
            gh.delete_asset(int(asset_id))
        log.add(payload["topic_id"], "refused", issue=number, feedback=text)
        try:
            from arm.learning import record_refusal
            record_refusal(payload["topic_id"], text)
        except Exception:  # noqa: BLE001
            pass
        gh.comment(number, "🗑️ Vidéo refusée et supprimée. Cet épisode sera refait au prochain passage"
                   + (" en tenant compte de votre commentaire." if text else "."))
        gh.close(number, LABEL_DROPPED)
        return "refused"

    caption = text or payload["caption"]
    publisher = publisher_factory()
    container, labeled = create_labeled_reel(publisher, payload["video_url"], caption, payload.get("cover_url", ""))
    publisher.wait_until_ready(container)
    media_id = publisher.publish_container(container)
    permalink = ""
    try:
        permalink = publisher.transport.get(publisher._url(media_id), {
            "fields": "permalink", "access_token": publisher.access_token}).get("permalink", "")
    except Exception:
        pass
    youtube_note = post_to_youtube(payload, caption, uploader)
    youtube_note += post_to_linkedin(payload, caption)
    for asset_id in payload.get("asset_ids", []):
        gh.delete_asset(int(asset_id))
    log.add(payload["topic_id"], "published", issue=number, media_id=media_id, permalink=permalink)
    carousel = payload.get("carousel") or {}
    carousel_note = ""
    if carousel.get("urls"):
        due = datetime.now(timezone.utc) + CAROUSEL_DELAY
        log.add(payload["topic_id"] + CAROUSEL_SUFFIX, "carousel_scheduled", issue=number,
                due_at=due.isoformat(timespec="seconds"), urls=carousel["urls"],
                asset_ids=carousel.get("asset_ids", []), caption=carousel.get("caption", ""))
        carousel_note = f"\n\n🗂️ La version carrousel sera publiée automatiquement le {due:%d/%m} au matin."
    note = ("\n\nℹ️ Étiquette « Infos IA » ajoutée (voix clonée)." if labeled else
            "\n\n⚠️ Instagram n'a pas accepté l'étiquette IA automatique : dans l'app, ouvrez le Reel → ⋯ → "
            "Modifier → Paramètres avancés → activez « Étiquette IA ».")
    gh.comment(number, f"✅ Publiée sur Instagram{f' : {permalink}' if permalink else ''}{note}{carousel_note}{youtube_note}")
    gh.close(number, LABEL_DONE)
    return "published"


CAROUSEL_SUFFIX = "#carousel"
CAROUSEL_DELAY = timedelta(days=2)


def publish_carousel(publisher, image_urls: list[str], caption: str) -> str:
    """Post up to 10 images as one carousel; returns the media id."""
    children = []
    for url in image_urls[:10]:
        response = publisher.transport.post(publisher._url(f"{publisher.ig_user_id}/media"), {
            "image_url": url, "is_carousel_item": "true", "access_token": publisher.access_token})
        if not response.get("id"):
            raise RuntimeError("carousel item creation returned no id")
        children.append(str(response["id"]))
    response = publisher.transport.post(publisher._url(f"{publisher.ig_user_id}/media"), {
        "media_type": "CAROUSEL", "children": ",".join(children), "caption": caption,
        "access_token": publisher.access_token})
    container = str(response.get("id") or "")
    if not container:
        raise RuntimeError("carousel container creation returned no id")
    publisher.wait_until_ready(container)
    return publisher.publish_container(container)


def publish_due_carousels(log: ArmLog, gh, publisher_factory, now: datetime | None = None) -> list[str]:
    now = now or datetime.now(timezone.utc)
    done = []
    for topic_id, record in log.latest().items():
        if not topic_id.endswith(CAROUSEL_SUFFIX) or record.get("status") != "carousel_scheduled":
            continue
        if datetime.fromisoformat(record["due_at"]) > now:
            continue
        media_id = publish_carousel(publisher_factory(), record.get("urls", []), record.get("caption", ""))
        for asset_id in record.get("asset_ids", []):
            gh.delete_asset(int(asset_id))
        log.add(topic_id, "carousel_published", media_id=media_id)
        if record.get("issue"):
            gh.comment(int(record["issue"]), "🗂️ Version carrousel publiée sur Instagram.")
        done.append(topic_id)
    return done


def scheduled_asset_ids(log: ArmLog) -> set[int]:
    return {int(a) for tid, r in log.latest().items()
            if tid.endswith(CAROUSEL_SUFFIX) and r.get("status") == "carousel_scheduled" for a in r.get("asset_ids", [])}


def make_publisher(user_id: str, token: str, api_version: str):
    """Instagram-Login tokens (they start with "IG") live on graph.instagram.com;
    Facebook-Login tokens on graph.facebook.com. With an Instagram token the
    account ID is optional: "me" is the account that owns the token."""
    from social.instagram_publish import InstagramPublisher

    token = token.strip()
    if token.upper().startswith("IG"):
        class InstagramLoginPublisher(InstagramPublisher):
            GRAPH_BASE = "https://graph.instagram.com"
        return InstagramLoginPublisher(ig_user_id=user_id.strip() or "me", access_token=token, api_version=api_version)
    return InstagramPublisher(ig_user_id=user_id, access_token=token, api_version=api_version)


def publisher_from_env():
    from arm.igtoken import current_token
    return make_publisher(
        os.environ.get("ARM_INSTAGRAM_USER_ID", ""),
        current_token(),
        os.environ.get("ARM_META_API_VERSION", "v26.0"),
    )


def dispatch_event(gh: GitHub, issue_number: int, command: str) -> dict:
    """Build an issue_comment-like event for a command sent from Telegram."""
    issue = gh.call("GET", f"/issues/{issue_number}")
    owner = gh.repository.split("/")[0]
    return {"issue": issue, "comment": {"user": {"login": owner}, "body": command}}


def main() -> int:
    from arm import telegram
    gh = GitHub(os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_TOKEN"])
    gh.notify = telegram.notify
    if os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch":
        event = dispatch_event(gh, int(os.environ["ARM_ISSUE"]), os.environ.get("ARM_COMMAND", ""))
    else:
        event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))

    def factory():
        return publisher_from_env()

    try:
        result = handle_event(event, gh, ArmLog(os.environ.get("ARM_STATE", "state/arm_log.json")), factory)
    except Exception as exc:
        number = (event.get("issue") or {}).get("number")
        if number:
            gh.comment(int(number), f"❌ La publication a échoué : `{exc}`\n\nRépondez `/publier` pour réessayer.")
        raise
    print(result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
