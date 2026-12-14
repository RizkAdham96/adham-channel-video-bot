"""Make one video and send it to Adham for approval.

python -m arm.run --output-dir output            # full run: opens the review issue
python -m arm.run --output-dir output --dry-run  # renders only, nothing is sent
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from arm.feeds import fetch_article_text, find_stories
from arm.render import build_timeline, render_video, save_timeline
from arm.review import LABEL_PENDING, GitHub, issue_body
from arm.state import ArmLog
from arm.voice import join_scenes, probe_duration, synthesize_scenes
from arm.writer import choose_story, write_script
from content.gem_script import ScriptRejected

MAX_STORIES_PER_RUN = 8
MAX_SCRIPTS_PER_RUN = 3  # each costs a few model calls; unreadable articles don't count
MIN_SECONDS, MAX_SECONDS = 30.0, 80.0


def log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def make_script(state: ArmLog):
    stories = find_stories(state.used_topic_ids(), log=log)
    log(f"{len(stories)} candidate stories")
    scripts_tried = 0
    for _ in range(MAX_STORIES_PER_RUN):
        if not stories or scripts_tried >= MAX_SCRIPTS_PER_RUN:
            break
        story = choose_story(stories)
        stories = [s for s in stories if s.topic_id != story.topic_id]
        log(f"chosen: [{story.source}] {story.title}")
        article = fetch_article_text(story.url, fallback=f"{story.title}. {story.summary}")
        if len(article) < 300:
            log("article too thin to fact-check; next story")
            state.add(story.topic_id, "skipped", reason="article unreadable", title=story.title)
            continue
        scripts_tried += 1
        try:
            return story, write_script(story, article)
        except ScriptRejected as exc:
            log(f"script rejected: {exc}")
            state.add(story.topic_id, "skipped", reason=str(exc)[:300], title=story.title)
    return None, None


def run(output_dir: Path, state_path: Path, dry_run: bool) -> int:
    state = ArmLog(state_path)
    story, script = make_script(state)
    if not script:
        log("No story passed every check this time. Nothing proposed.")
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
    slug = script.topic_id
    video = render_video(timeline, voice, output_dir / f"arm-{slug}.mp4")
    thumb = render_video(timeline, voice, output_dir / f"arm-{slug}.jpg", only_frame=min(2.0, spans[0][1] - 0.2))
    final = probe_duration(video)
    log(f"rendered {video} ({final:.1f}s)")

    if dry_run:
        log("Dry run: nothing sent.")
        return 0

    gh = GitHub(os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_TOKEN"])
    gh.ensure_labels()
    video_asset = gh.upload(video, "video/mp4")
    thumb_asset = gh.upload(thumb, "image/jpeg")
    payload = {
        "topic_id": script.topic_id,
        "video_url": video_asset["browser_download_url"],
        "caption": script.caption,
        "asset_ids": [video_asset["id"], thumb_asset["id"]],
    }
    body = issue_body(
        video_url=video_asset["browser_download_url"], thumb_url=thumb_asset["browser_download_url"],
        caption=script.caption, spoken=script.spoken_text, source_name=script.source_name,
        source_url=script.source_url, duration=final, payload=payload,
    )
    issue = gh.call("POST", "/issues", {"title": f"🎬 À valider : {script.title}", "body": body, "labels": [LABEL_PENDING]})
    state.add(script.topic_id, "proposed", issue=issue["number"], title=script.title, source=script.source_url)  # type: ignore[index]
    log(f"review issue opened: {issue['html_url']}")  # type: ignore[index]
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", default="output")
    parser.add_argument("--state", default="state/arm_log.json")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    return run(Path(args.output_dir), Path(args.state), args.dry_run)


if __name__ == "__main__":
    sys.exit(main())
