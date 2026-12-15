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
