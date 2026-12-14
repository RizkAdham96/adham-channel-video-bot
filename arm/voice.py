"""Adham's cloned voice through ElevenLabs, one request per scene.

Fixed settings from his own workflow: voice "Adham Rizk (naturel)", model
eleven_v4 through text-to-dialogue/with-timestamps, stability 0.5. Never
Multilingual v2 (it sounds AI). If ElevenLabs fails, the run stops: it never
falls back to a voice that is not his.
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

API_URL = "https://api.elevenlabs.io/v1/text-to-dialogue/with-timestamps?output_format=mp3_44100_128"
DEFAULT_VOICE_ID = "YwdEeBHMGyB3VmersTge"
DEFAULT_MODEL = "eleven_v4"
SCENE_GAP_SECONDS = 0.30


@dataclass(frozen=True)
class Word:
    text: str
    start: float
    end: float


@dataclass(frozen=True)
class SceneAudio:
    path: Path
    duration: float
    words: list[Word]


def words_from_alignment(alignment: dict | None, offset: float = 0.0) -> list[Word]:
    if not alignment:
        return []
    chars = alignment.get("characters") or []
    starts = alignment.get("character_start_times_seconds") or []
    ends = alignment.get("character_end_times_seconds") or []
    words: list[Word] = []
    current, w_start, w_end = "", None, 0.0
    for ch, s, e in zip(chars, starts, ends):
        if ch.isspace():
            if current:
                words.append(Word(current, offset + w_start, offset + w_end))
            current, w_start = "", None
            continue
        if w_start is None:
            w_start = float(s)
        current += ch
        w_end = float(e)
    if current and w_start is not None:
        words.append(Word(current, offset + w_start, offset + w_end))
    return words


def _post(payload: dict, api_key: str) -> dict:
    request = Request(
        API_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={"xi-api-key": api_key, "Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=180) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:400]
        raise RuntimeError(f"ElevenLabs refused the request ({exc.code}): {detail}") from exc


def probe_duration(path: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True, text=True, check=True,
    )
    return float(out.stdout.strip())


def synthesize_scene(text: str, output: Path, *, api_key: str, voice_id: str, model: str, post=_post) -> SceneAudio:
    data = post(
        {
            "inputs": [{"text": text, "voice_id": voice_id}],
            "model_id": model,
            "language_code": "fr",
            "settings": {"stability": 0.5},
        },
        api_key,
    )
    audio = data.get("audio_base64")
    if not audio:
        raise RuntimeError("ElevenLabs returned no audio")
    output.write_bytes(base64.b64decode(audio))
    words = words_from_alignment(data.get("alignment") or data.get("normalized_alignment"))
    duration = probe_duration(output)
    if not words:
        raise RuntimeError("ElevenLabs returned no timings; subtitles cannot be synced")
    return SceneAudio(output, duration, words)


def synthesize_scenes(texts: list[str], work_dir: Path, post=_post) -> list[SceneAudio]:
    api_key = os.getenv("ELEVENLABS_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("Missing ELEVENLABS_API_KEY")
    voice_id = os.getenv("ARM_VOICE_ID", "").strip() or DEFAULT_VOICE_ID
    model = os.getenv("ARM_VOICE_MODEL", "").strip() or DEFAULT_MODEL
    if "multilingual_v2" in model:
        raise RuntimeError("Multilingual v2 sounds AI; use eleven_v4")
    work_dir.mkdir(parents=True, exist_ok=True)
    return [
        synthesize_scene(text, work_dir / f"scene_{i:02d}.mp3", api_key=api_key, voice_id=voice_id, model=model, post=post)
        for i, text in enumerate(texts)
    ]


def join_scenes(scenes: list[SceneAudio], output: Path, gap: float = SCENE_GAP_SECONDS) -> tuple[list[tuple[float, float]], list[Word]]:
    """Concatenate scene audio with a short pause; return each scene's span and all word timings."""
    spans: list[tuple[float, float]] = []
    words: list[Word] = []
    inputs: list[str] = []
    filters: list[str] = []
    t = 0.0
    for i, scene in enumerate(scenes):
        spans.append((t, t + scene.duration + (gap if i < len(scenes) - 1 else 0.0)))
        words.extend(Word(w.text, w.start + t, w.end + t) for w in scene.words)
        inputs += ["-i", str(scene.path)]
        pad = gap if i < len(scenes) - 1 else 0.0
        filters.append(f"[{i}:a]aresample=44100,aformat=channel_layouts=mono,apad=pad_dur={pad:.3f}[a{i}]")
        t = spans[-1][1]
    concat = "".join(f"[a{i}]" for i in range(len(scenes))) + f"concat=n={len(scenes)}:v=0:a=1[out]"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", *inputs, "-filter_complex", ";".join(filters + [concat]),
         "-map", "[out]", "-c:a", "pcm_s16le", str(output)],
        check=True,
    )
    return spans, words
