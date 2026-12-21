"""One-off videos written by hand (no AI script), e.g. a project presentation.

python -m arm.special specials/gamerquest/video.json --output-dir output [--dry-run]

Same voice, render, review issue and Telegram buttons as the daily episodes:
approving publishes to Instagram, YouTube Shorts and LinkedIn. Scene kind
"shot" shows a screenshot (file next to the JSON) under the title.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
from pathlib import Path

from arm.render import build_timeline, pick_music, render_video, save_timeline
from arm.review import LABEL_PENDING, GitHub, issue_body
from arm.run import MAX_SECONDS, log
from arm.state import ArmLog
from arm.voice import join_scenes, probe_duration, synthesize_scenes
from arm.writer import Scene, VideoScript, speakable

MIME = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png"}


def load(spec_path: Path) -> tuple[VideoScript, dict]:
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    scenes = []
    for raw in spec["scenes"]:
        value = str(raw.get("value", ""))
        if raw.get("image"):
            img = spec_path.parent / raw["image"]
            value = f"data:{MIME[img.suffix.lower()]};base64," + base64.b64encode(img.read_bytes()).decode()
        scenes.append(Scene(kind=raw["kind"], spoken=speakable(raw["spoken"]), title=raw["title"],
                            items=list(raw.get("items", [])), value=value, label=raw.get("label", ""),
                            chip=raw.get("chip", "")))
    script = VideoScript(topic_id=spec["topic_id"], title=spec["title"], scenes=scenes, caption=spec["caption"],
                         source_name=spec.get("series", ""), source_url="", series_name=spec.get("series", ""))
    return script, spec


def trim(source_url: str, cut: float, output: Path) -> Path:
    """Keep the first `cut` seconds of an already rendered video, hold the last frame, fade out."""
    import subprocess
    import urllib.request
    src = output.with_name("source.mp4")
    urllib.request.urlretrieve(source_url, src)
    hold = 1.0
    end = cut + hold
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(src), "-filter_complex",
                    f"[0:v]trim=0:{cut},setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop_duration={hold},"
                    f"fade=t=out:st={end - 0.6}:d=0.6[v];"
                    f"[0:a]atrim=0:{cut},asetpts=PTS-STARTPTS,apad=pad_dur={hold},afade=t=out:st={cut - 0.8}:d={hold + 0.8}[a]",
                    "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                    "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(output)],
                   check=True)
    return output


def _ff(*args: str) -> None:
    import subprocess
    subprocess.run(["ffmpeg", "-y", "-v", "error", *args], check=True)


def with_outro(source_url: str, cut: float, outro: dict, output_dir: Path, topic_id: str, series: str) -> Path:
    """First `cut` seconds of a rendered video + a new short closing scene in the same style.
    Only the closing sentence is voiced (a few dozen characters), and the music
    carries on from where the first part stopped."""
    import urllib.request
    from arm.render import MUSIC_DIR
    src = output_dir / "source.mp4"
    urllib.request.urlretrieve(source_url, src)
    head = output_dir / "head.mp4"
    _ff("-i", str(src), "-t", f"{cut}", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000", str(head))
    total_before = probe_duration(src)
    scene = Scene(kind="contact", spoken=speakable(outro["spoken"]), title=outro["title"],
                  label=outro.get("label", ""), chip=outro.get("chip", ""))
    script = VideoScript(topic_id=topic_id, title="outro", scenes=[scene], caption="", source_name=series,
                         source_url="", series_name=series)
    parts = synthesize_scenes([scene.spoken], output_dir / "outro-voice")
    voice = output_dir / "outro-voice.wav"
    spans, words = join_scenes(parts, voice)
    timeline = build_timeline(script, spans, words, probe_duration(voice))
    timeline["pstart"], timeline["ptotal"] = cut, cut + timeline["duration"]
    del total_before
    plain = render_video(timeline, voice, output_dir / "outro-plain.mp4", music=None)
    tail = output_dir / "outro.mp4"
    music = pick_music(topic_id)
    if music is not None:
        import os
        length = probe_duration(music)
        offset = cut % length if length else 0
        volume = float(os.getenv("ARM_MUSIC_VOLUME", "0.12"))
        dur = probe_duration(plain)
        graph = (f"[1:a]aresample=48000,highpass=f=60,equalizer=f=1000:t=q:w=0.6:g=-9,equalizer=f=3000:t=q:w=1:g=-6,"
                 f"volume={volume},afade=t=out:st={max(0.0, dur - 2):.2f}:d=2[m];"
                 f"[0:a][m]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95:level=false[a]")
        _ff("-i", str(plain), "-stream_loop", "-1", "-ss", f"{offset:.3f}", "-i", str(music), "-filter_complex", graph,
            "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-shortest", str(tail))
    else:
        tail = plain
    final = output_dir / f"arm-{topic_id}.mp4"
    _ff("-i", str(head), "-i", str(tail), "-filter_complex", "[0:v][0:a][1:v][1:a]concat=n=2:v=1:a=1[v][a]",
        "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart", str(final))
    return final


def make(spec_path: Path, output_dir: Path, state_path: Path, dry_run: bool,
         source_url: str = "", cut: float = 0.0) -> int:
    script, spec = load(spec_path)
    output_dir.mkdir(parents=True, exist_ok=True)
    if source_url and spec.get("outro"):
        video = with_outro(source_url, cut, spec["outro"], output_dir, script.topic_id, script.series_name)
        return send(script, spec, video, output_dir, state_path, dry_run, 2.5)
    if source_url:
        return send(script, spec, trim(source_url, cut, output_dir / f"arm-{script.topic_id}.mp4"),
                    output_dir, state_path, dry_run, cut)
    parts = synthesize_scenes([s.spoken for s in script.scenes], output_dir / "voice")
    voice = output_dir / "voice.wav"
    spans, words = join_scenes(parts, voice)
    duration = probe_duration(voice)
    if duration > MAX_SECONDS + 20:
        raise RuntimeError(f"voice is {duration:.1f}s, too long")
    timeline = build_timeline(script, spans, words, duration)
    save_timeline(timeline, output_dir / "timeline.json")
    music = pick_music(script.topic_id)
    video = render_video(timeline, voice, output_dir / f"arm-{script.topic_id}.mp4", music=music)
    log(f"rendered {video}, music {music.name if music else 'none'}")
    return send(script, spec, video, output_dir, state_path, dry_run, min(2.5, spans[0][1] - 0.2))


def send(script: VideoScript, spec: dict, video: Path, output_dir: Path, state_path: Path, dry_run: bool,
         thumb_at: float = 2.5) -> int:
    import subprocess
    final = probe_duration(video)
    thumb = output_dir / f"arm-{script.topic_id}.jpg"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", str(min(2.5, thumb_at)), "-i", str(video),
                    "-frames:v", "1", "-q:v", "3", str(thumb)], check=True)
    log(f"video ready: {video} ({final:.1f}s)")
    if dry_run:
        return 0
    gh = GitHub(os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_TOKEN"])
    gh.ensure_labels()
    video_asset = gh.upload(video, "video/mp4")
    thumb_asset = gh.upload(thumb, "image/jpeg")
    payload = {
        "topic_id": script.topic_id,
        "video_url": video_asset["browser_download_url"],
        "cover_url": thumb_asset["browser_download_url"],
        "caption": script.caption,
        "yt_title": spec.get("yt_title") or script.title,
        "asset_ids": [video_asset["id"], thumb_asset["id"]],
    }
    body = issue_body(video_url=video_asset["browser_download_url"], thumb_url=thumb_asset["browser_download_url"],
                      caption=script.caption, spoken=script.spoken_text, source_name=script.series_name,
                      source_url="", duration=final, payload=payload, extra="", previews="")
    issue = gh.call("POST", "/issues", {"title": f"🎬 À valider : {script.title}", "body": body, "labels": [LABEL_PENDING]})
    ArmLog(state_path).add(script.topic_id, "proposed", issue=issue["number"], title=script.title)
    log(f"review issue opened: {issue['html_url']}")
    from arm import telegram
    telegram.send_episode(video, issue=issue["number"], title=script.title, caption=script.caption,
                          issue_url=issue["html_url"])
    return 0


def resend(issue_number: int, output_dir: Path) -> int:
    """Send a pending review video to Telegram again (e.g. after a network error)."""
    import urllib.request
    from arm import telegram
    from arm.review import decode_payload
    gh = GitHub(os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_TOKEN"])
    issue = gh.call("GET", f"/issues/{issue_number}")
    payload = decode_payload(issue["body"])
    output_dir.mkdir(parents=True, exist_ok=True)
    video = output_dir / "resend.mp4"
    urllib.request.urlretrieve(payload["video_url"], video)
    title = issue["title"].replace("🎬 À valider : ", "")
    telegram.send_episode(video, issue=issue_number, title=title, caption=payload["caption"], issue_url=issue["html_url"])
    log(f"sent issue #{issue_number} to Telegram again")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("spec")
    ap.add_argument("--output-dir", default="output")
    ap.add_argument("--state", default="state/arm_log.json")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--from-url", default="", help="trim an already rendered video instead of making a new one")
    ap.add_argument("--cut", type=float, default=0.0, help="seconds to keep with --from-url")
    ap.add_argument("--resend", type=int, default=0, help="send this review issue to Telegram again")
    a = ap.parse_args()
    if a.resend:
        return resend(a.resend, Path(a.output_dir))
    return make(Path(a.spec), Path(a.output_dir), Path(a.state), a.dry_run, a.from_url, a.cut)


if __name__ == "__main__":
    raise SystemExit(main())
