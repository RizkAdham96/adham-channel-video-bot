"""Make the next course episode and send it to Adham for approval.

python -m arm.run --output-dir output            # full run: opens the review issue
python -m arm.run --output-dir output --dry-run  # renders only, nothing is sent
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from arm.cards import carousel_caption, render_carousel, render_cover
from arm.freshness import check_episode
from arm.igtoken import refresh_if_due
from arm.render import build_timeline, pick_music, render_video, save_timeline
from arm.review import LABEL_PENDING, GitHub, issue_body, publish_due_carousels, publisher_from_env, scheduled_asset_ids
from arm.series import next_episode
from arm.state import ArmLog
from arm.voice import join_scenes, probe_duration, synthesize_scenes
from arm.writer import write_episode
from content.gem_script import ScriptRejected

MIN_SECONDS, MAX_SECONDS = 40.0, 100.0


def log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def housekeeping(state: ArmLog) -> None:
    """Keep the Instagram token alive and post carousels that are due."""
    log(f"instagram token: {refresh_if_due()}")
    if not os.getenv("GITHUB_TOKEN") or not os.getenv("ARM_INSTAGRAM_ACCESS_TOKEN"):
        return
    gh = GitHub(os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_TOKEN"])
    from arm import telegram
    gh.notify = telegram.notify
    try:
        from arm import linkedin, telegram
        reminder = linkedin.check_expiry()
        if reminder:
            telegram.notify(reminder)
    except Exception as exc:  # noqa: BLE001
        log(f"linkedin expiry check skipped: {exc}")
    try:
        from arm.igtoken import current_token
        from arm.insights import REEL_METRICS, _get, media_insights
        from arm.learning import update_performance
        base = "https://graph.instagram.com/" + os.getenv("ARM_META_API_VERSION", "v26.0")
        token = current_token()
        measured = update_performance(state, lambda mid: media_insights(
            mid, REEL_METRICS, lambda path, params: _get(base, path, params, token)))
        log(f"episodes measured for learning: {measured}")
    except Exception as exc:  # learning must not stop the day's episode
        log(f"performance learning skipped: {exc}")
    try:
        posted = publish_due_carousels(state, gh, publisher_from_env)
        if posted:
            log(f"carousels published: {', '.join(posted)}")
    except Exception as exc:  # a carousel problem must not stop the day's episode
        log(f"carousel publishing failed, will retry next run: {exc}")


def load_manual_script(path: Path, episode) -> "VideoScript":
    """A script written by hand (and fact-checked) for this episode, used instead of the AI writer."""
    from arm.writer import _parse_script, build_caption, validate
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("topic_id") != episode.topic_id:
        raise ScriptRejected(f"manual script is for {data.get('topic_id')}, next episode is {episode.topic_id}")
    script = _parse_script(data, episode)
    problems = validate(script, episode.outline_text())
    if problems:
        raise ScriptRejected("manual script: " + "; ".join(problems))
    script.caption = build_caption(episode, script.caption)
    return script


def run(output_dir: Path, state_path: Path, dry_run: bool, manual: Path | None = None) -> int:
    state = ArmLog(state_path)
    if not dry_run:
        housekeeping(state)
    latest = state.latest()
    episode, reason = next_episode(latest)
    if episode is None:
        log(f"Nothing to make: {reason}.")
        return 0
    feedback = str((latest.get(episode.topic_id) or {}).get("feedback", ""))
    log(f"making {episode.series_name} {episode.label}: {episode.title}" + (f" (feedback: {feedback})" if feedback else ""))
    freshness = check_episode(episode)
    log(f"freshness: {'checked' if freshness.checked else 'skipped'}, {len(freshness.flags)} flag(s) {freshness.note}")
    try:
        script = load_manual_script(manual, episode) if manual else write_episode(episode, feedback=feedback)
    except ScriptRejected as exc:
        log(f"script rejected: {exc}")
        log("Nothing proposed this time; the same episode will be tried again next run.")
        try:
            from arm import telegram
            telegram.notify(f"⚠️ Pas de vidéo aujourd'hui : le relecteur a refusé le script de « {episode.title} » "
                            f"après 3 essais.\nRaison : {str(exc)[:400]}\nLe même épisode sera retenté au prochain passage.")
        except Exception:  # noqa: BLE001
            pass
        return 0

    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "script.json").write_text(json.dumps(script.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")

    audio_parts = synthesize_scenes([s.spoken for s in script.scenes], output_dir / "voice")
    voice = output_dir / "voice.wav"
    spans, words = join_scenes(audio_parts, voice)
    duration = probe_duration(voice)
    if not MIN_SECONDS <= duration <= MAX_SECONDS:
        raise RuntimeError(f"voice is {duration:.1f}s, outside {MIN_SECONDS}-{MAX_SECONDS}s")

    timeline = build_timeline(script, spans, words, duration)
    save_timeline(timeline, output_dir / "timeline.json")
    music = pick_music(script.topic_id)
    log(f"music: {music.name if music else 'none'}")
    video = render_video(timeline, voice, output_dir / f"arm-{script.topic_id}.mp4", music=music)
    thumb = render_video(timeline, voice, output_dir / f"arm-{script.topic_id}.jpg", only_frame=min(2.5, spans[0][1] - 0.2))
    final = probe_duration(video)
    log(f"rendered {video} ({final:.1f}s)")
    cover = render_cover(episode, output_dir)
    slides = render_carousel(episode, script, output_dir)
    log(f"rendered cover and {len(slides)} carousel slides")

    if dry_run:
        log("Dry run: nothing sent.")
        return 0

    gh = GitHub(os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_TOKEN"])
    gh.ensure_labels()
    removed = gh.cleanup_assets(keep_extra=scheduled_asset_ids(state))
    if removed:
        log(f"removed {removed} old staged file(s)")
    video_asset = gh.upload(video, "video/mp4")
    thumb_asset = gh.upload(thumb, "image/jpeg")
    cover_asset = gh.upload(cover, "image/jpeg")
    slide_assets = [gh.upload(path, "image/jpeg") for path in slides]
    payload = {
        "topic_id": script.topic_id,
        "video_url": video_asset["browser_download_url"],
        "cover_url": cover_asset["browser_download_url"],
        "caption": script.caption,
        "yt_title": f"{episode.title} | {episode.series_name} ép. {episode.number}",
        "asset_ids": [video_asset["id"], thumb_asset["id"], cover_asset["id"]],
        "carousel": {
            "urls": [a["browser_download_url"] for a in slide_assets],
            "asset_ids": [a["id"] for a in slide_assets],
            "caption": carousel_caption(episode, script),
        },
    }
    previews = ("**Couverture et carrousel (publié 2 jours après le Reel) :**\n\n"
                + f'<img src="{cover_asset["browser_download_url"]}" width="120"> '
                + " ".join(f'<img src="{a["browser_download_url"]}" width="150">' for a in slide_assets))
    body = issue_body(
        video_url=video_asset["browser_download_url"], thumb_url=thumb_asset["browser_download_url"],
        caption=script.caption, spoken=script.spoken_text, source_name=script.series_name,
        source_url="", duration=final, payload=payload, extra=freshness.markdown(), previews=previews,
    )
    issue = gh.call("POST", "/issues", {"title": f"🎬 À valider : {script.title}", "body": body, "labels": [LABEL_PENDING]})
    state.add(script.topic_id, "proposed", issue=issue["number"], title=script.title,
              hook=script.scenes[0].spoken if script.scenes else "")  # type: ignore[index]
    log(f"review issue opened: {issue['html_url']}")  # type: ignore[index]
    from arm import telegram
    telegram.send_episode(video, issue=issue["number"], title=script.title,  # type: ignore[index]
                          caption=script.caption, issue_url=issue["html_url"])  # type: ignore[index]
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", default="output")
    parser.add_argument("--state", default="state/arm_log.json")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--script", default="", help="hand-written script JSON for the next episode")
    args = parser.parse_args()
    return run(Path(args.output_dir), Path(args.state), args.dry_run, Path(args.script) if args.script else None)


if __name__ == "__main__":
    sys.exit(main())
