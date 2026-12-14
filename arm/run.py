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

from arm.freshness import check_episode
from arm.render import build_timeline, render_video, save_timeline
from arm.review import LABEL_PENDING, GitHub, issue_body
from arm.series import next_episode
from arm.state import ArmLog
from arm.voice import join_scenes, probe_duration, synthesize_scenes
from arm.writer import write_episode
from content.gem_script import ScriptRejected

MIN_SECONDS, MAX_SECONDS = 40.0, 100.0


def log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def run(output_dir: Path, state_path: Path, dry_run: bool) -> int:
    state = ArmLog(state_path)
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
        script = write_episode(episode, feedback=feedback)
    except ScriptRejected as exc:
        log(f"script rejected: {exc}")
        log("Nothing proposed this time; the same episode will be tried again next run.")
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
    video = render_video(timeline, voice, output_dir / f"arm-{script.topic_id}.mp4")
    thumb = render_video(timeline, voice, output_dir / f"arm-{script.topic_id}.jpg", only_frame=min(2.5, spans[0][1] - 0.2))
    final = probe_duration(video)
    log(f"rendered {video} ({final:.1f}s)")

    if dry_run:
        log("Dry run: nothing sent.")
        return 0

    gh = GitHub(os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_TOKEN"])
    gh.ensure_labels()
    removed = gh.cleanup_assets()
    if removed:
        log(f"removed {removed} old staged file(s)")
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
        caption=script.caption, spoken=script.spoken_text, source_name=script.series_name,
        source_url="", duration=final, payload=payload, extra=freshness.markdown(),
    )
    issue = gh.call("POST", "/issues", {"title": f"🎬 À valider : {script.title}", "body": body, "labels": [LABEL_PENDING]})
    state.add(script.topic_id, "proposed", issue=issue["number"], title=script.title)  # type: ignore[index]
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
