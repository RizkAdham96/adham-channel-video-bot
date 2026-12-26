"""Telegram remote control for the video bot.

Adham chats with his own Telegram bot instead of commenting on GitHub:

  * each new episode arrives as a video with two buttons, Publier / Refuser;
  * "Refuser" asks why (optional) and the episode is remade with that feedback;
  * /publier, /refuser, /statut also work as typed commands;
  * results (published links, errors, weekly report) come back in the chat.

The listener runs inside a scheduled GitHub Actions job that long-polls
Telegram, so nothing has to be hosted. A command is forwarded to the existing
approval workflow (arm-review.yml) through workflow_dispatch, so GitHub issues
stay the record of every decision.

The first person to send /start becomes the owner; everyone else is ignored.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import uuid
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

STATE_PATH = Path(os.environ.get("ARM_TG_STATE", "state/arm_tg.json"))
BRAIN_PATH = Path(os.environ.get("ARM_BRAIN", "brain/applied.md"))
BRAIN_HEADER = ("# Améliorations appliquées\n\nÉcrites par le moniteur de page (ai-marketing-team) et validées par "
                "Adham sur Telegram. Le bot vidéo suit les lignes « [bot vidéo] » ; l'équipe les recopie dans "
                "growth-os/memory/rules.md.\n\n")
REFUSE_PROMPT = "Pourquoi refuser l'épisode"  # recognised when Adham replies to it
HELP = ("Commandes :\n"
        "• boutons ✅ Publier / ❌ Refuser sous chaque vidéo\n"
        "• /publier — publie l'épisode en attente (ajoutez une légende sur les lignes suivantes pour la remplacer)\n"
        "• /refuser raison — refait l'épisode en tenant compte de la raison\n"
        "• /statut — ce qui attend votre validation")


def token() -> str:
    return os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()


def owner_chat() -> str:
    env = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if env:
        return env
    try:
        return str(json.loads(STATE_PATH.read_text(encoding="utf-8")).get("chat_id") or "")
    except (OSError, ValueError):
        return ""


def save_owner(chat_id: str) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(json.dumps({"chat_id": chat_id}) + "\n", encoding="utf-8")


def api(method: str, params: dict | None = None, *, files: dict | None = None, timeout: int = 60) -> dict:
    url = f"https://api.telegram.org/bot{token()}/{method}"
    if files:
        boundary = uuid.uuid4().hex
        parts = []
        for key, value in (params or {}).items():
            value = json.dumps(value) if isinstance(value, (dict, list)) else str(value)
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode())
        for key, path in files.items():
            path = Path(path)
            parts.append((f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"; filename="{path.name}"\r\n'
                          f"Content-Type: application/octet-stream\r\n\r\n").encode() + path.read_bytes() + b"\r\n")
        body = b"".join(parts) + f"--{boundary}--\r\n".encode()
        headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
    else:
        body = json.dumps(params or {}).encode()
        headers = {"Content-Type": "application/json"}
    request = Request(url, data=body, method="POST", headers=headers)
    try:
        with urlopen(request, timeout=timeout) as response:
            data = json.loads(response.read())
    except HTTPError as exc:
        raise RuntimeError(f"Telegram {method} failed: {exc.code} {exc.read()[:200]!r}") from exc
    if not data.get("ok"):
        raise RuntimeError(f"Telegram {method} failed: {data}")
    return data.get("result") or {}


def configured() -> bool:
    return bool(token() and owner_chat())


def notify(text: str, *, buttons: list[list[dict]] | None = None) -> None:
    """Send a message to Adham. Never raises: Telegram must not break the bot."""
    if not configured():
        return
    params = {"chat_id": owner_chat(), "text": text[:4000], "disable_web_page_preview": True}
    if buttons:
        params["reply_markup"] = {"inline_keyboard": buttons}
    try:
        api("sendMessage", params)
    except Exception as exc:  # noqa: BLE001
        print(f"telegram notify failed: {exc}")


def review_buttons(issue: int) -> list[list[dict]]:
    return [[{"text": "✅ Publier", "callback_data": f"pub:{issue}"},
             {"text": "❌ Refuser", "callback_data": f"ref:{issue}"}]]


def send_episode(video: Path, *, issue: int, title: str, caption: str, issue_url: str) -> None:
    """Send the new episode as a playable video with Publier / Refuser buttons."""
    if not configured():
        return
    text = f"🎬 Nouvel épisode à valider\n\n{title}\n\n{caption}"
    markup = {"inline_keyboard": review_buttons(issue)}
    try:
        if video.exists() and video.stat().st_size < 48_000_000:
            api("sendVideo", {"chat_id": owner_chat(), "caption": text[:1000], "supports_streaming": "true",
                              "reply_markup": markup}, files={"video": video}, timeout=300)
            if len(text) > 1000:
                notify(caption)
        else:
            notify(f"{text}\n\n{issue_url}", buttons=review_buttons(issue))
    except Exception as exc:  # noqa: BLE001
        print(f"telegram send_episode failed: {exc}")
        notify(f"{text}\n\n{issue_url}", buttons=review_buttons(issue))


# ---------------------------------------------------------------- listener

class Router:
    """Turns Telegram updates into approval commands. `gh` is arm.review.GitHub."""

    def __init__(self, gh, owner: str = ""):
        self.gh = gh
        self.owner = owner
        self.claimed = False
        self.changed = False

    def send(self, chat_id, text: str, **extra) -> None:
        try:
            api("sendMessage", {"chat_id": chat_id, "text": text[:4000], "disable_web_page_preview": True, **extra})
        except Exception as exc:  # noqa: BLE001
            print(f"telegram send failed: {exc}")

    def pending(self) -> list[dict]:
        from arm.review import LABEL_PENDING
        issues = self.gh.call("GET", f"/issues?state=open&labels={LABEL_PENDING}&per_page=10") or []
        return [i for i in issues if "pull_request" not in i]

    def forward(self, chat_id, issue: int, command: str) -> None:
        """Hand the command to the approval workflow (GitHub keeps the record)."""
        word = command.split()[0]
        self.gh.call("POST", f"/issues/{issue}/comments", {"body": f"📱 Depuis Telegram : `{command[:900]}`"})
        self.gh.call("POST", "/actions/workflows/arm-review.yml/dispatches",
                     {"ref": "main", "inputs": {"issue": str(issue), "command": command}})
        self.send(chat_id, "⏳ Publication en cours… je vous renvoie le lien dans 1 à 3 minutes."
                  if word == "/publier" else "🗑️ C'est noté : l'épisode sera refait demain matin.")

    def show(self, chat_id, item: dict) -> None:
        """Send a pending episode as a playable video with its buttons."""
        from arm.review import decode_payload
        markup = {"inline_keyboard": review_buttons(item["number"])}
        title = item["title"].replace("🎬 À valider : ", "")
        try:
            video_url = decode_payload(item.get("body") or "")["video_url"]
            api("sendVideo", {"chat_id": chat_id, "video": video_url, "caption": f"⏳ En attente : {title}",
                              "supports_streaming": True, "reply_markup": markup}, timeout=120)
        except Exception as exc:  # noqa: BLE001
            print(f"sendVideo by URL failed: {exc}")
            self.send(chat_id, f"⏳ En attente : {title}\n{item['html_url']}", reply_markup=markup)

    def monitor_choice(self, chat_id, query: dict) -> None:
        """Appliquer / Ignorer under a page-monitor improvement."""
        _, choice, day, _n = (query["data"].split(":") + ["", "", ""])[:4]
        message = query.get("message") or {}
        text = message.get("text") or ""
        action = text.split("Action :", 1)[-1].strip() if "Action :" in text else text.strip()
        title = next((line[2:].strip() for line in text.splitlines() if line.startswith("💡")), "")
        target = "bot vidéo" if text.startswith("🎬") else "profil" if text.startswith("👤") else "manuel"
        try:
            api("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message.get("message_id"),
                                            "reply_markup": {"inline_keyboard": []}})
        except Exception:  # noqa: BLE001
            pass
        if choice != "a":
            self.send(chat_id, f"❌ Ignoré : {title}")
            return
        BRAIN_PATH.parent.mkdir(parents=True, exist_ok=True)
        current = BRAIN_PATH.read_text(encoding="utf-8") if BRAIN_PATH.exists() else BRAIN_HEADER
        line = f"- {day} [{target}] {title} : {' '.join(action.split())}"
        if line not in current:
            BRAIN_PATH.write_text(current.rstrip("\n") + "\n" + line + "\n", encoding="utf-8")
            self.changed = True
        follow = ("Le bot vidéo l'applique dès le prochain épisode." if target == "bot vidéo"
                  else "C'est noté dans la mémoire de l'équipe. À vous de faire ce changement sur Instagram.")
        self.send(chat_id, f"✅ Appliqué : {title}\n{follow}")

    def review_choice(self, chat_id, query: dict) -> None:
        """✅ n / ❌ n under the twice-weekly review: one message, several numbered improvements."""
        _, choice, day, number = (query["data"].split(":") + ["", "", ""])[:4]
        message = query.get("message") or {}
        block = re.search(rf"(?ms)^{re.escape(number)}\. (.+?)(?=^\d\. |\Z)", message.get("text") or "")
        if not number.isdigit() or not block:
            self.send(chat_id, "Je ne retrouve pas cette amélioration dans le message.")
            return
        head, *rest = block.group(1).strip().splitlines()
        icon, _, title = head.partition(" ")
        action = next((line.split(":", 1)[1].strip() for line in rest if line.startswith("Action :")), "")
        target = {"🎬": "bot vidéo", "👤": "profil", "🌐": "site", "🤖": "avec Claude"}.get(icon, "manuel")
        rows = (message.get("reply_markup") or {}).get("inline_keyboard") or []
        left = [r for r in rows if not any(b.get("callback_data", "").endswith(f":{day}:{number}") for b in r)]
        try:
            api("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message.get("message_id"),
                                            "reply_markup": {"inline_keyboard": left}})
        except Exception:  # noqa: BLE001
            pass
        BRAIN_PATH.parent.mkdir(parents=True, exist_ok=True)
        current = BRAIN_PATH.read_text(encoding="utf-8") if BRAIN_PATH.exists() else BRAIN_HEADER
        line = f"- {day} [{target}] {title} : {action}" if choice == "a" else f"- {day} [ignoré] {title}"
        if line not in current:
            BRAIN_PATH.write_text(current.rstrip("\n") + "\n" + line + "\n", encoding="utf-8")
            self.changed = True
        if choice != "a":
            self.send(chat_id, f"❌ Ignoré : {title}")
            return
        follow = {"bot vidéo": "Le bot vidéo en tient compte dès le prochain épisode.",
                  "avec Claude": "C'est noté. Demandez à Claude de faire ce changement."}.get(
                      target, "C'est noté. À vous de faire ce changement ; la prochaine revue vérifiera le résultat.")
        self.send(chat_id, f"✅ Accepté : {title}\n{follow}")

    def handle(self, update: dict) -> None:
        if "callback_query" in update:
            query = update["callback_query"]
            chat_id = str(query["message"]["chat"]["id"])
            try:
                api("answerCallbackQuery", {"callback_query_id": query["id"]})
            except Exception:  # noqa: BLE001
                pass
            if chat_id != self.owner:
                return
            if (query.get("data") or "").startswith("rev:"):
                self.review_choice(chat_id, query)
                return
            if (query.get("data") or "").startswith("mon:"):
                self.monitor_choice(chat_id, query)
                return
            action, _, number = (query.get("data") or "").partition(":")
            if not number.isdigit():
                return
            open_numbers = {i["number"] for i in self.pending()}
            if int(number) not in open_numbers:
                self.send(chat_id, "Cet épisode a déjà été traité.")
                return
            if action == "pub":
                self.forward(chat_id, int(number), "/publier")
            elif action == "ref":
                self.send(chat_id, f"{REFUSE_PROMPT} #{number} ? Répondez à ce message avec ce qu'il faut "
                                   "changer (ou « rien »).", reply_markup={"force_reply": True})
            return

        message = update.get("message") or {}
        chat_id = str((message.get("chat") or {}).get("id") or "")
        text = (message.get("text") or "").strip()
        if not chat_id:
            return
        if not self.owner:
            if text.startswith("/start"):
                self.owner = chat_id
                self.claimed = True
                save_owner(chat_id)
                self.send(chat_id, "👋 C'est votre bot Adham Rizk Marketing. Chaque matin je vous envoie "
                                   "l'épisode du jour ici.\n\n" + HELP)
            return
        if chat_id != self.owner:
            self.send(chat_id, "Ce bot est privé.")
            return

        replied = (message.get("reply_to_message") or {}).get("text") or ""
        if replied.startswith(REFUSE_PROMPT):
            number = replied[len(REFUSE_PROMPT):].split("#", 1)[-1].split()[0].strip(" ?")
            reason = "" if text.lower() in {"rien", "non", "-"} else text
            if number.isdigit():
                self.forward(chat_id, int(number), f"/refuser {reason}".strip())
            return

        word = text.split()[0].lower() if text else ""
        if word in {"/publier", "/refuser"}:
            items = self.pending()
            if not items:
                self.send(chat_id, "Rien n'attend votre validation pour l'instant.")
                return
            self.forward(chat_id, items[0]["number"], text)
        elif word == "/statut":
            items = self.pending()
            if not items:
                self.send(chat_id, "✅ Rien en attente. Le prochain épisode arrive demain matin.")
            for item in items:
                self.show(chat_id, item)
        else:
            self.send(chat_id, HELP)


def listen(seconds: int) -> bool:
    """Long-poll Telegram for `seconds`. Returns True if the owner was just claimed."""
    from arm.review import GitHub
    gh = GitHub(os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_TOKEN"])
    router = Router(gh, owner_chat())
    api("deleteWebhook", {})
    api("setMyCommands", {"commands": [
        {"command": "statut", "description": "Ce qui attend votre validation"},
        {"command": "publier", "description": "Publier l'épisode en attente"},
        {"command": "refuser", "description": "Refaire l'épisode (ajoutez la raison)"},
    ]})
    deadline = time.time() + seconds
    offset = 0
    while time.time() < deadline:
        wait = int(max(1, min(50, deadline - time.time())))
        try:
            updates = api("getUpdates", {"offset": offset, "timeout": wait,
                                         "allowed_updates": ["message", "callback_query"]}, timeout=wait + 15)
        except (RuntimeError, URLError, TimeoutError, OSError) as exc:
            print(f"getUpdates: {exc}")
            time.sleep(5)
            continue
        for update in updates or []:
            offset = update["update_id"] + 1
            try:
                router.handle(update)
            except Exception as exc:  # noqa: BLE001
                print(f"update failed: {exc}")
                router.send(router.owner or update.get("message", {}).get("chat", {}).get("id"),
                            f"❌ Erreur : {str(exc)[:300]}")
    if offset:  # confirm the last batch so it is not handled twice
        try:
            api("getUpdates", {"offset": offset, "timeout": 0})
        except Exception:  # noqa: BLE001
            pass
    return router.claimed or router.changed


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--listen", type=int, default=0, help="seconds to long-poll")
    args = parser.parse_args()
    if not token():
        print("TELEGRAM_BOT_TOKEN missing: nothing to do")
        return 0
    claimed = listen(args.listen)
    print("owner claimed" if claimed else "done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
