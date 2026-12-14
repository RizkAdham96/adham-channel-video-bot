import json
from datetime import datetime, timezone

import pytest

from arm.feeds import Story, find_stories, is_relevant, parse_feed, topic_id_for
from arm.review import (
    LABEL_DONE, LABEL_DROPPED, LABEL_PENDING, decode_payload, encode_payload, handle_event, parse_command,
)
from arm.state import ArmLog
from arm.voice import words_from_alignment
from arm.writer import Scene, VideoScript, validate, write_script

NOW = datetime(2026, 12, 14, 9, 0, tzinfo=timezone.utc)

RSS = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>
<item><title>Meta adds new ad tools for small business advertisers</title><link>https://ex.com/a/</link>
<pubDate>Sun, 13 Dec 2026 10:00:00 +0000</pubDate><description>Advertisers on Instagram get...</description></item>
<item><title>Sony PS Portal update for Instagram fans</title><link>https://ex.com/b</link>
<pubDate>Sun, 13 Dec 2026 10:00:00 +0000</pubDate><description>ads</description></item>
<item><title>Old TikTok ads change</title><link>https://ex.com/c</link>
<pubDate>Sun, 01 Nov 2026 10:00:00 +0000</pubDate><description>ads</description></item>
</channel></rss>"""


def story(**kw):
    base = dict(topic_id="t1", title="Meta ads", url="https://ex.com/a", source="S", summary="", published=NOW)
    base.update(kw)
    return Story(**base)


def test_parse_and_filter_feed():
    found = find_stories(set(), now=NOW, feeds=(("S", "u"),), fetch=lambda url: RSS, log=lambda m: None)
    assert [s.url for s in found] == ["https://ex.com/a/"]


def test_used_topics_are_skipped_and_ids_ignore_trailing_slash():
    assert topic_id_for("https://ex.com/a/") == topic_id_for("https://EX.com/a?utm=1")
    found = find_stories({topic_id_for("https://ex.com/a")}, now=NOW, feeds=(("S", "u"),), fetch=lambda u: RSS, log=lambda m: None)
    assert found == []


def test_broken_feed_does_not_stop_run():
    def fetch(url):
        if url == "bad":
            raise OSError("down")
        return RSS
    found = find_stories(set(), now=NOW, feeds=(("A", "bad"), ("B", "good")), fetch=fetch, log=lambda m: None)
    assert len(found) == 1


def test_relevance_needs_platform_and_ads():
    assert is_relevant(story(title="TikTok launches new ad format for SMBs"))
    assert not is_relevant(story(title="TikTok wins music award"))
    assert not is_relevant(story(title="Nintendo Switch 2 Instagram ads"))


def test_words_from_alignment():
    text = "Bonjour à vous"
    al = {"characters": list(text),
          "character_start_times_seconds": [i * 0.1 for i in range(len(text))],
          "character_end_times_seconds": [i * 0.1 + 0.1 for i in range(len(text))]}
    words = words_from_alignment(al, offset=1.0)
    assert [w.text for w in words] == ["Bonjour", "à", "vous"]
    assert words[0].start == pytest.approx(1.0) and words[0].end == pytest.approx(1.7)


def good_scenes():
    filler = "Cette nouveauté change la manière de lancer vos campagnes sur Instagram et Facebook dès cette semaine."
    return [
        Scene("hook", filler + " " + filler, "Vos pubs *changent*", chip="META"),
        Scene("news", filler + " " + filler, "Ce qui change", chip="META"),
        Scene("stat", filler + " " + filler, "Le chiffre", value="30 %", label="de temps gagné"),
        Scene("steps", filler + " " + filler, "À faire", items=["Ouvrez Ads Manager", "Testez trois visuels"]),
        Scene("question", "Vous l'avez déjà testé ? Dites-moi en commentaire.", "Déjà testé ?"),
    ]


def test_validate_accepts_good_script_and_checks_numbers():
    script = VideoScript("t", "x", good_scenes(), "Une légende utile. #meta", "S", "u")
    assert validate(script, "Les annonceurs gagnent 30 % de temps.") == []
    problems = validate(script, "aucun chiffre ici")
    assert any("30" in p for p in problems)


def test_validate_refuses_tutoiement_and_subscribe():
    scenes = good_scenes()
    scenes[-1] = Scene("question", "Abonnez-vous pour la suite, tu vas adorer.", "Abonnez-vous")
    problems = validate(VideoScript("t", "x", scenes, "ok", "S", "u"), "30")
    assert any("interdit" in p for p in problems)


def test_write_script_rewrites_once_after_failed_fact_check():
    scenes = [s.__dict__ for s in good_scenes()]
    replies = iter([
        json.dumps({"title": "x", "caption": "Légende. #meta", "scenes": scenes}),
        json.dumps({"ok": False, "problemes": ["chiffre faux"]}),
        json.dumps({"title": "x", "caption": "Légende. #meta", "scenes": scenes}),
        json.dumps({"ok": True, "problemes": []}),
    ])
    seen = []

    def chat(messages, **kw):
        seen.append(messages[-1]["content"])
        return next(replies)

    script = write_script(story(), "Les annonceurs gagnent 30 % de temps.", chat=chat)
    assert "chiffre faux" in seen[2]
    assert script.caption.endswith("Source : S")


@pytest.mark.parametrize("body,expected", [
    ("/publier", ("publish", "")),
    ("/Publier\nMa légende\n#pme", ("publish", "Ma légende\n#pme")),
    ("/refuser", ("refuse", "")),
    ("super vidéo", ("", "")),
])
def test_parse_command(body, expected):
    assert parse_command(body) == expected


class FakeGH:
    repository = "RizkAdham96/repo"

    def __init__(self):
        self.calls = []

    def delete_asset(self, asset_id):
        self.calls.append(("delete", asset_id))

    def comment(self, number, text):
        self.calls.append(("comment", number, text))

    def close(self, number, label):
        self.calls.append(("close", number, label))


class FakePublisher:
    access_token = "tok"

    def __init__(self):
        self.caption = None

        class T:
            def get(self, url, params):
                return {"permalink": "https://instagram.com/p/x"}
        self.transport = T()

    def _url(self, path):
        return path

    def create_reel_container(self, url, caption):
        self.caption = caption
        return "c1"

    def wait_until_ready(self, c):
        return {}

    def publish_container(self, c):
        return "m1"


def event(body, login="RizkAdham96", labels=(LABEL_PENDING,)):
    payload = {"topic_id": "t1", "video_url": "https://v.mp4", "caption": "Proposée", "asset_ids": [1, 2]}
    return {
        "issue": {"number": 7, "state": "open", "labels": [{"name": n} for n in labels],
                  "body": f"x\n<!-- ARM_PAYLOAD {encode_payload(payload)} -->"},
        "comment": {"body": body, "user": {"login": login}},
    }


def test_publish_with_custom_caption(tmp_path):
    gh, pub = FakeGH(), FakePublisher()
    log = ArmLog(tmp_path / "log.json")
    assert handle_event(event("/publier\nMa légende"), gh, log, lambda: pub) == "published"
    assert pub.caption == "Ma légende"
    assert ("close", 7, LABEL_DONE) in gh.calls
    assert log.load()[-1]["status"] == "published"


def test_refuse_and_ignore_strangers(tmp_path):
    gh = FakeGH()
    log = ArmLog(tmp_path / "log.json")
    assert handle_event(event("/publier", login="someone"), gh, log, FakePublisher).startswith("ignored")
    assert handle_event(event("/refuser"), gh, log, FakePublisher) == "refused"
    assert ("close", 7, LABEL_DROPPED) in gh.calls
    assert log.used_topic_ids() == {"t1"}


def test_payload_roundtrip():
    assert decode_payload(f"<!-- ARM_PAYLOAD {encode_payload({'a': 'é'})} -->") == {"a": "é"}


def test_instagram_login_token_uses_instagram_host():
    from arm.review import make_publisher
    ig = make_publisher("", "IGAAtoken", "v26.0")
    assert ig._url("me/media").startswith("https://graph.instagram.com/")
    assert ig.ig_user_id == "me"
    fb = make_publisher("123", "EAAtoken", "v26.0")
    assert fb._url("x").startswith("https://graph.facebook.com/")


def test_validate_refuses_tu_imperative_and_jargon():
    scenes = good_scenes()
    scenes[0] = Scene("hook", scenes[0].spoken.replace("Cette", "Imagine que cette") + " Suivez votre ROAS.", "Vos pubs *changent*")
    problems = validate(VideoScript("t", "x", scenes, "ok", "S", "u"), "30")
    assert any("interdit" in p for p in problems)
    assert any("roas" in p for p in problems)
