import json
from datetime import datetime, timezone

import pytest

from arm.feeds import Story, find_stories, is_relevant, parse_feed, topic_id_for
from arm.review import (
    LABEL_DONE, LABEL_DROPPED, LABEL_PENDING, decode_payload, encode_payload, handle_event, parse_command,
)
from arm.state import ArmLog
from arm.voice import words_from_alignment
from arm.writer import Scene, VideoScript, validate, write_episode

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
    filler = "Cette méthode change la manière de lancer vos campagnes sur Instagram et Facebook dès cette semaine."
    return [
        Scene("hook", filler + " " + filler, "Vos pubs *changent*"),
        Scene("concept", filler + " " + filler, "Ce qui change"),
        Scene("stat", filler + " " + filler, "Le chiffre", value="84 €", label="de marge par an"),
        Scene("steps", filler + " " + filler, "À faire", items=["Calculez votre marge", "Fixez votre plafond"]),
        Scene("example", filler + " " + filler, "Le restaurant"),
        Scene("question", "Vous connaissez votre coût client maximum ? Dites-moi en commentaire.", "Votre chiffre ?"),
    ]


REF = "Un client fidèle rapporte 84 € de marge. API Conversions."


def test_validate_accepts_good_script_and_checks_numbers():
    script = VideoScript("t", "x", good_scenes(), "Une légende utile.", "S", "u")
    assert validate(script, REF) == []
    assert any("84" in p for p in validate(script, "aucun chiffre ici"))


def test_validate_refuses_tutoiement_hashtags_and_unknown_acronyms():
    scenes = good_scenes()
    scenes[0] = Scene("hook", scenes[0].spoken + " Imagine votre ROAS.", "Vos pubs")
    problems = validate(VideoScript("t", "x", scenes, "ok #meta", "S", "u"), REF)
    assert any("interdit" in p for p in problems)
    assert any("ROAS" in p for p in problems)
    assert any("hashtags" in p for p in problems)


def test_write_episode_rewrites_after_failed_review_and_sets_badges():
    from arm.series import all_episodes
    ep = all_episodes()[0]
    scenes = [s.__dict__ for s in good_scenes()]
    replies = iter([
        json.dumps({"caption": "Ce que vous allez apprendre.", "scenes": scenes}),
        json.dumps({"ok": False, "problemes": ["chiffre faux"]}),
        json.dumps({"caption": "Ce que vous allez apprendre.", "scenes": scenes}),
        json.dumps({"ok": True, "problemes": []}),
    ])
    seen = []

    def chat(messages, **kw):
        seen.append(messages[-1]["content"])
        return next(replies)

    script = write_episode(ep, chat=chat)
    assert "chiffre faux" in seen[2]
    assert script.scenes[0].chip == "ÉPISODE 1/10"
    assert "Meta Ads de A à Z" in script.caption and "#MetaAds" in script.caption


def test_series_files_are_complete():
    from arm.series import all_episodes
    eps = all_episodes()
    assert len(eps) == 40
    for ep in eps:
        assert ep.title and ep.goal and len(ep.points) >= 4 and ep.example


def test_next_episode_order_waits_and_redoes_refused():
    from arm.series import next_episode
    ep, _ = next_episode({})
    assert ep.topic_id == "meta-ads-01"
    ep, reason = next_episode({"meta-ads-01": {"status": "proposed"}})
    assert ep is None and "waiting" in reason
    ep, _ = next_episode({"meta-ads-01": {"status": "refused"}})
    assert ep.topic_id == "meta-ads-01"
    ep, _ = next_episode({"meta-ads-01": {"status": "published"}})
    assert ep.topic_id == "meta-ads-02" and ep.previous_title


@pytest.mark.parametrize("body,expected", [
    ("/publier", ("publish", "")),
    ("/Publier\nMa légende\n#pme", ("publish", "Ma légende\n#pme")),
    ("/refuser", ("refuse", "")),
    ("/refuser\ntrop long", ("refuse", "trop long")),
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

        outer = self

        class T:
            def get(self, url, params):
                return {"permalink": "https://instagram.com/p/x"}

            def post(self, url, params):
                outer.caption = params["caption"]
                outer.ai_flag = params.get("is_ai_generated")
                return {"id": "c1"}
        self.transport = T()

    def _url(self, path):
        return path

    def create_reel_container(self, url, caption):
        self.caption = caption
        return "c1"

    ig_user_id = "me"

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
    assert pub.ai_flag == "true"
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




def test_validate_refuses_emoji_in_spoken_text():
    scenes = good_scenes()
    scenes[1] = Scene("concept", scenes[1].spoken + " 1️⃣ Calculez = marge.", "Ce qui change")
    assert any("emoji" in p for p in validate(VideoScript("t", "x", scenes, "ok", "S", "u"), REF))


def test_freshness_flags_contradictions_and_skips_without_key(monkeypatch):
    from arm.freshness import check_episode
    from arm.series import all_episodes
    ep = all_episodes()[1]
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    assert not check_episode(ep).checked
    monkeypatch.setenv("TAVILY_API_KEY", "tvly-x")
    search = lambda q, d, k: [{"title": "Help", "url": "https://facebook.com/business/help/1", "content": "..."}]
    chat = lambda m, **kw: json.dumps({"flags": [{"point": "Pixel", "issue": "renamed", "source": 0}]})
    report = check_episode(ep, search=search, chat=chat)
    assert report.checked and report.flags[0]["source"].startswith("https://facebook.com")
    assert "⚠️" in report.markdown()


def test_token_refresh_stores_encrypted_and_waits_six_days(tmp_path):
    from datetime import timedelta
    from arm.igtoken import current_token, refresh_if_due
    tok, meta = tmp_path / "t.enc", tmp_path / "t.json"
    calls = []
    req = lambda t: calls.append(t) or {"access_token": "IGnew", "expires_in": 5184000}
    assert "refreshed" in refresh_if_due(now=NOW, secret="IGold", request=req, token_path=tok, meta_path=meta)
    assert current_token("IGold", tok) == "IGnew"
    assert "IGnew" not in tok.read_text()  # encrypted at rest
    assert "fresh" in refresh_if_due(now=NOW + timedelta(days=2), secret="IGold", request=req, token_path=tok, meta_path=meta)
    refresh_if_due(now=NOW + timedelta(days=7), secret="IGold", request=req, token_path=tok, meta_path=meta)
    assert calls == ["IGold", "IGnew"]
    assert current_token("IGreplaced", tok) == "IGreplaced"  # a new secret wins


class CarouselPub(FakePublisher):
    def __init__(self):
        super().__init__()
        self.posts = []
        outer = self

        class T:
            def post(self, url, params):
                outer.posts.append(params)
                return {"id": f"id{len(outer.posts)}"}

            def get(self, url, params):
                return {}
        self.transport = T()

    def publish_container(self, c):
        return "m-carousel"


def test_publish_schedules_carousel_then_posts_it_when_due(tmp_path):
    from datetime import timedelta
    from arm.review import publish_due_carousels, scheduled_asset_ids, create_labeled_reel
    gh, pub = FakeGH(), FakePublisher()
    log = ArmLog(tmp_path / "log.json")
    ev = event("/publier")
    payload = {"topic_id": "meta-ads-01", "video_url": "https://v.mp4", "cover_url": "https://c.jpg", "caption": "C",
               "asset_ids": [1, 2, 3], "carousel": {"urls": ["https://s1.jpg", "https://s2.jpg"], "asset_ids": [7, 8], "caption": "CC"}}
    ev["issue"]["body"] = f"x\n<!-- ARM_PAYLOAD {encode_payload(payload)} -->"
    assert handle_event(ev, gh, log, lambda: pub) == "published"
    assert log.latest()["meta-ads-01"]["status"] == "published"
    assert scheduled_asset_ids(log) == {7, 8}
    assert publish_due_carousels(log, gh, CarouselPub) == []  # not due yet
    cp = CarouselPub()
    done = publish_due_carousels(log, gh, lambda: cp, now=datetime.now(timezone.utc) + timedelta(days=3))
    assert done == ["meta-ads-01#carousel"]
    assert cp.posts[-1]["media_type"] == "CAROUSEL" and cp.posts[-1]["children"] == "id1,id2"
    assert scheduled_asset_ids(log) == set()
    from arm.series import next_episode
    assert next_episode(log.latest())[0].topic_id == "meta-ads-02"


def test_reel_gets_cover_and_ai_label():
    from arm.review import create_labeled_reel
    pub = CarouselPub()
    cid, labeled = create_labeled_reel(pub, "https://v.mp4", "cap", "https://cover.jpg")
    assert labeled and pub.posts[0]["cover_url"] == "https://cover.jpg" and pub.posts[0]["is_ai_generated"] == "true"


def test_weekly_report_ranks_saves_and_watch_time():
    from arm.insights import build_report, media_insights
    items = [
        {"topic_id": "meta-ads-01", "kind": "Reel", "permalink": "https://i/p/1", "at": NOW,
         "metrics": {"reach": 1000, "views": 1500, "saved": 40, "shares": 5, "comments": 3, "ig_reels_avg_watch_time": 9500}},
        {"topic_id": "meta-ads-01", "kind": "Carrousel", "permalink": "", "at": NOW,
         "metrics": {"reach": 400, "views": 600, "saved": 30, "shares": 12, "comments": 1}},
    ]
    report = build_report(items, 150, 120, NOW)
    assert "+30" in report and "9.5 s" in report and "7.5 %" in report and "3.0 %" in report
    from urllib.error import HTTPError

    def fetch(path, params):
        if "," in params["metric"]:
            raise HTTPError("u", 400, "bad metric", {}, None)
        if params["metric"] == "views":
            raise HTTPError("u", 400, "bad metric", {}, None)
        return {"data": [{"name": params["metric"], "values": [{"value": 7}]}]}
    m = media_insights("1", ["reach", "views", "saved"], fetch)
    assert m == {"reach": 7.0, "saved": 7.0}


def test_youtube_metadata_and_publish_note(monkeypatch):
    from arm.youtube import metadata
    m = metadata("Votre coût client maximum | Meta Ads de A à Z ép. 1", "desc", ["#MetaAds"])
    assert m["snippet"]["title"].endswith("#Shorts") and m["status"]["containsSyntheticMedia"] is True
    assert m["snippet"]["tags"] == ["MetaAds"] and m["status"]["privacyStatus"] == "private"
    from arm.review import post_to_youtube
    import arm.youtube as yt
    monkeypatch.setattr(yt, "download", lambda url: b"mp4")
    note = post_to_youtube({"video_url": "https://v.mp4"}, "Titre\n#MetaAds", uploader=lambda v, t, d, tags: "abc123")
    assert "youtube.com/shorts/abc123" in note
    note = post_to_youtube({"video_url": "https://v.mp4"}, "T", uploader=lambda *a: (_ for _ in ()).throw(RuntimeError("quota")))
    assert "échoué" in note


def test_calc_scene_validation():
    from arm.writer import Scene, VideoScript, validate
    ref = "Budget 3 000 € divisé par 25 devis = 120 € par devis."
    def script(items, spoken):
        scenes = [Scene("hook", "Accroche claire ici.", "Titre"),
                  Scene("calc", spoken, "Le *coût* par devis", items=items),
                  Scene("question", "Et vous, combien payez-vous ?", "Votre coût ?")]
        return VideoScript("t", "T", scenes, "Légende simple.", "", "")
    ok = validate(script(["3 000 € de budget", "÷ 25 devis", "= 120 € par devis"],
                         "3 000 euros de budget, divisé par 25 devis, égale 120 euros par devis."), ref)
    assert not [p for p in ok if "calcul" in p or "chiffre" in p]
    bad = validate(script(["3 000 € de budget", "÷ 25 devis", "120 € par devis"],
                          "3 000 euros divisé par 25."), ref)
    assert any("« = »" in p for p in bad)
    bad = validate(script(["3 000 € de budget", "÷ 30 devis", "= 100 € par devis"],
                          "3 000 euros divisé par 30, égale 100."), ref)
    assert any("30 n'est pas" in p for p in bad)


def test_learning_loop(tmp_path, monkeypatch):
    from datetime import datetime, timedelta, timezone
    from arm import learning
    from arm.state import ArmLog
    monkeypatch.chdir(tmp_path)
    assert learning.record_refusal("meta-ads-02", "trop lent, plus d'exemples restaurant")
    assert not learning.record_refusal("meta-ads-02", "trop lent, plus d'exemples restaurant")
    learning.record_mistakes(["scène 3 : le chiffre 40 n'est pas dans le contenu"])
    learning.record_mistakes(["scène 5 : le chiffre 12 n'est pas dans le contenu"])
    assert learning.frequent_mistakes() == ["le chiffre N n'est pas dans le contenu"]
    log = ArmLog(tmp_path / "log.json")
    for n, saves in enumerate([10, 2, 30], 1):
        log.add(f"ep-{n}", "proposed", hook=f"Accroche {n}")
        log.add(f"ep-{n}", "published", media_id=str(n))
    later = datetime.now(timezone.utc) + timedelta(days=4)
    metrics = {"1": {"views": 1000, "saved": 10}, "2": {"views": 1000, "saved": 2}, "3": {"views": 1000, "saved": 30}}
    assert learning.update_performance(log, lambda mid: metrics[mid], now=later) == 3
    best, worst = learning.performance_examples()
    assert "Accroche 3" in best[0] and "Accroche 2" in worst[0]
    ctx = learning.writer_context()
    assert "plus d'exemples restaurant" in ctx and "Accroche 3" in ctx and "chiffre N" in ctx


def test_linkedin_caption_and_escape():
    from arm.linkedin import caption_for_linkedin, escape
    cap = "📚 Meta Ads — Épisode 1\nVotre coût (max) : 30 €\n\n#metaads #pme #marketing #restaurant"
    out = caption_for_linkedin(cap)
    assert out.endswith("#PME #MarketingDigital #metaads")
    assert "#restaurant" not in out
    esc = escape("Coût (max) #PME")
    assert "\\(max\\)" in esc and "{hashtag|\\#|PME}" in esc
