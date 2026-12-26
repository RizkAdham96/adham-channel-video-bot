import json

import pytest

from arm import telegram
from arm.review import dispatch_event


class FakeGH:
    repository = "RizkAdham96/repo"

    def __init__(self, pending=(35,)):
        self.calls = []
        self.pending_numbers = list(pending)

    def call(self, method, path, payload=None, **kw):
        self.calls.append((method, path, payload))
        if method == "GET" and path.startswith("/issues?"):
            return [{"number": n, "title": f"Ep {n}", "html_url": f"u/{n}"} for n in self.pending_numbers]
        if method == "GET" and path.startswith("/issues/"):
            return {"number": int(path.split("/")[2]), "labels": [], "state": "open", "body": ""}
        return {}


@pytest.fixture
def sent(monkeypatch, tmp_path):
    out = []
    monkeypatch.setattr(telegram, "STATE_PATH", tmp_path / "tg.json")
    monkeypatch.setattr(telegram, "api", lambda method, params=None, **kw: out.append((method, params)) or {})
    return out


def msg(text, chat=1, reply=None):
    m = {"chat": {"id": chat}, "text": text}
    if reply:
        m["reply_to_message"] = {"text": reply}
    return {"message": m}


def dispatched(gh):
    return [p["inputs"] for m, path, p in gh.calls if path.endswith("/dispatches")]


def test_first_start_claims_owner(sent):
    gh = FakeGH()
    r = telegram.Router(gh, "")
    r.handle(msg("/start", chat=7))
    assert r.owner == "7" and r.claimed
    assert json.loads(telegram.STATE_PATH.read_text())["chat_id"] == "7"
    r.handle(msg("/publier", chat=99))
    assert dispatched(gh) == []
    assert sent[-1][1]["text"] == "Ce bot est privé."


def test_publish_button(sent):
    gh = FakeGH()
    r = telegram.Router(gh, "1")
    r.handle({"callback_query": {"id": "q", "data": "pub:35", "message": {"chat": {"id": 1}}}})
    assert dispatched(gh) == [{"issue": "35", "command": "/publier"}]


def test_refuse_button_then_reply(sent):
    gh = FakeGH()
    r = telegram.Router(gh, "1")
    r.handle({"callback_query": {"id": "q", "data": "ref:35", "message": {"chat": {"id": 1}}}})
    prompt = sent[-1][1]["text"]
    assert dispatched(gh) == []
    r.handle(msg("plus d'exemples restaurant", reply=prompt))
    assert dispatched(gh) == [{"issue": "35", "command": "/refuser plus d'exemples restaurant"}]
    r.handle(msg("rien", reply=prompt))
    assert dispatched(gh)[-1] == {"issue": "35", "command": "/refuser"}


def test_typed_command_targets_pending(sent):
    gh = FakeGH(pending=(40,))
    r = telegram.Router(gh, "1")
    r.handle(msg("/publier\nMa légende"))
    assert dispatched(gh) == [{"issue": "40", "command": "/publier\nMa légende"}]


def test_already_handled_button(sent):
    gh = FakeGH(pending=())
    r = telegram.Router(gh, "1")
    r.handle({"callback_query": {"id": "q", "data": "pub:35", "message": {"chat": {"id": 1}}}})
    assert dispatched(gh) == []


def test_dispatch_event_is_owner_comment():
    event = dispatch_event(FakeGH(), 35, "/publier")
    assert event["comment"]["user"]["login"] == "RizkAdham96"
    assert event["issue"]["number"] == 35


def test_notify_silent_without_config(monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    telegram.notify("hi")  # no exception


def test_monitor_apply_writes_brain(sent, tmp_path, monkeypatch):
    monkeypatch.setattr(telegram, "BRAIN_PATH", tmp_path / "brain" / "applied.md")
    r = telegram.Router(FakeGH(), "1")
    text = "🎬 Pour le bot vidéo\n💡 Accroche avec un chiffre\n\n📊 Constat : 3 s de visionnage\n\n➡️ Action : Commencez par le chiffre."
    r.handle({"callback_query": {"id": "q", "data": "mon:a:2026-12-15:1",
                                 "message": {"chat": {"id": 1}, "message_id": 5, "text": text}}})
    body = telegram.BRAIN_PATH.read_text()
    assert "[bot vidéo] Accroche avec un chiffre : Commencez par le chiffre." in body
    assert r.changed
    r.handle({"callback_query": {"id": "q", "data": "mon:i:2026-12-15:2",
                                 "message": {"chat": {"id": 1}, "message_id": 6, "text": "👤 Profil\n💡 Bio"}}})
    assert "Bio" not in telegram.BRAIN_PATH.read_text()


def test_review_buttons_handle_one_improvement_each(sent, tmp_path, monkeypatch):
    monkeypatch.setattr(telegram, "BRAIN_PATH", tmp_path / "brain" / "applied.md")
    r = telegram.Router(FakeGH(), "1")
    text = ("📋 Revue\n\n1. 🌐 Corriger l'adresse\nConstat : 1 page\nAction : Changez l'URL.\n\n"
            "2. 🎬 Autre accroche\nConstat : 3 vues\nAction : Commencez par le prix.\n")
    rows = [[{"text": "✅", "callback_data": f"rev:a:2026-12-29:{n}"}, {"text": "❌", "callback_data": f"rev:i:2026-12-29:{n}"}]
            for n in (1, 2)]
    for data in ("rev:a:2026-12-29:2", "rev:i:2026-12-29:1"):
        r.handle({"callback_query": {"id": "q", "data": data, "message": {
            "chat": {"id": 1}, "message_id": 5, "text": text, "reply_markup": {"inline_keyboard": rows}}}})
    body = telegram.BRAIN_PATH.read_text()
    assert "- 2026-12-29 [bot vidéo] Autre accroche : Commencez par le prix." in body
    assert "- 2026-12-29 [ignoré] Corriger l'adresse" in body
    assert "Changez l'URL" not in body


def test_writer_reads_applied_rules(tmp_path):
    from arm.writer import applied_rules
    f = tmp_path / "a.md"
    f.write_text("# x\n- 2026-12-15 [bot vidéo] A : faire B\n- 2026-12-15 [profil] C : D\n")
    assert applied_rules(str(f)) == ["- 2026-12-15 [bot vidéo] A : faire B"]
