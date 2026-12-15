"""Render the animated 1080x1920 video from the scene plan and the voice timings.

The page in template.html draws any instant on request (window.seek(t)), so
every frame is exact: Playwright screenshots each frame and pipes it to ffmpeg.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from arm.voice import Word
from arm.writer import VideoScript

TEMPLATE = Path(__file__).with_name("template.html")
WIDTH, HEIGHT, FPS = 1080, 1920, 30
END_HOLD_SECONDS = 1.2


def build_timeline(script: VideoScript, spans: list[tuple[float, float]], words: list[Word], audio_duration: float, layout: str = "none") -> dict:
    scenes = []
    for scene, (start, end) in zip(script.scenes, spans):
        scenes.append({
            "kind": scene.kind, "title": scene.title, "items": scene.items, "value": scene.value,
            "label": scene.label, "chip": scene.chip, "start": round(start, 3), "end": round(end, 3),
        })
    duration = audio_duration + END_HOLD_SECONDS
    if scenes:
        scenes[-1]["end"] = round(duration, 3)
    return {
        "series": getattr(script, "series_name", ""),
        "layout": layout,
        "duration": round(duration, 3),
        "scenes": scenes,
        "words": [{"text": w.text, "start": round(w.start, 3), "end": round(w.end, 3)} for w in words],
    }


MUSIC_DIR = Path(__file__).resolve().parent.parent / "assets" / "music"


def pick_music(key: str, music_dir: Path = MUSIC_DIR) -> Path | None:
    """Same episode -> same track; consecutive episodes rotate through the library."""
    import os
    import zlib
    if os.getenv("ARM_MUSIC", "on").lower() in {"off", "0", "false", "no"}:
        return None
    tracks = sorted(music_dir.glob("*.mp3"))
    if not tracks:
        return None
    return tracks[zlib.crc32(key.encode()) % len(tracks)]


def audio_args(audio: Path, music: Path | None, duration: float, voice: str | None = None) -> list[str]:
    """ffmpeg inputs + filters: the voice, and the music looped, low and faded under it.
    `voice` overrides the voice filter (e.g. "anull" for audio that is already final)."""
    import os
    voice = voice or f"loudnorm=I=-15:TP=-1.5,apad=pad_dur={END_HOLD_SECONDS}"
    if music is None:
        return ["-i", str(audio), "-af", voice, "-map", "0:v", "-map", "1:a"]
    volume = float(os.getenv("ARM_MUSIC_VOLUME", "0.12"))
    fade_out = max(0.0, duration - 2.0)
    # The voice chain is exactly the one used without music. The music is
    # carved out of the voice frequencies (EQ) instead of ducked, so the voice
    # keeps its natural sound and nothing "pumps".
    graph = (f"[1:a]{voice}[v];"
             f"[2:a]aresample=48000,highpass=f=60,equalizer=f=1000:t=q:w=0.6:g=-9,"
             f"equalizer=f=3000:t=q:w=1:g=-6,volume={volume},"
             f"afade=t=in:d=1.5,afade=t=out:st={fade_out:.2f}:d=2[m];"
             f"[v][m]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95:level=false[a]")
    return ["-i", str(audio), "-stream_loop", "-1", "-i", str(music),
            "-filter_complex", graph, "-map", "0:v", "-map", "[a]"]


def render_video(timeline: dict, audio: Path, output: Path, *, fps: int = FPS, only_frame: float | None = None,
                 music: Path | None = None) -> Path:
    from playwright.sync_api import sync_playwright

    output.parent.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--disable-gpu", "--font-render-hinting=none"])
        page = browser.new_page(viewport={"width": WIDTH, "height": HEIGHT}, device_scale_factor=1)
        page.goto(TEMPLATE.resolve().as_uri())
        page.evaluate("tl => window.setup(tl)", timeline)
        page.evaluate("document.fonts.ready")

        if only_frame is not None:  # a still, used for the review thumbnail
            page.evaluate("t => window.seek(t)", only_frame)
            page.screenshot(path=str(output), type="jpeg", quality=88)
            browser.close()
            return output

        frames = int(timeline["duration"] * fps)
        silent = output.with_suffix(".video.mp4")
        ffmpeg = subprocess.Popen(
            ["ffmpeg", "-y", "-v", "error", "-f", "image2pipe", "-framerate", str(fps), "-c:v", "mjpeg", "-i", "-",
             "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", str(silent)],
            stdin=subprocess.PIPE,
        )
        assert ffmpeg.stdin is not None
        for i in range(frames):
            page.evaluate("t => window.seek(t)", i / fps)
            ffmpeg.stdin.write(page.screenshot(type="jpeg", quality=92))
        ffmpeg.stdin.close()
        if ffmpeg.wait() != 0:
            raise RuntimeError("ffmpeg failed while encoding frames")
        browser.close()

    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", str(silent), *audio_args(audio, music, timeline["duration"]),
         "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-shortest",
         "-movflags", "+faststart", str(output)],
        check=True,
    )
    silent.unlink(missing_ok=True)
    return output


def save_timeline(timeline: dict, path: Path) -> None:
    path.write_text(json.dumps(timeline, ensure_ascii=False, indent=2), encoding="utf-8")
