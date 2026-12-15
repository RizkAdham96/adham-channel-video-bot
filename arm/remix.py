"""Add the background music to a video that is already waiting for approval.

Costs no ElevenLabs credits: the voice is taken from the existing video,
untouched, and the music is mixed under it. The review issue and Telegram
then get the new version.

    python -m arm.remix 35
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.request import Request, urlopen

from arm.render import audio_args, pick_music
from arm.review import GitHub, decode_payload, encode_payload


def remix(gh: GitHub, number: int, work: Path) -> str:
    issue = gh.call("GET", f"/issues/{number}")
    body = issue["body"]  # type: ignore[index]
    payload = decode_payload(body)
    old_url = payload["video_url"]
    src = work / "src.mp4"
    with urlopen(Request(old_url, headers={"User-Agent": "arm-video-bot"}), timeout=300) as r:
        src.write_bytes(r.read())
    duration = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                     str(src)], capture_output=True, text=True, check=True).stdout)
    voice = work / "voice.wav"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(src), "-vn", "-c:a", "pcm_s16le", str(voice)], check=True)
    music = pick_music(payload["topic_id"])
    if music is None:
        raise RuntimeError("no music in assets/music")
    out = work / f"arm-{payload['topic_id']}-music-{int(time.time())}.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(src), *audio_args(voice, music, duration, voice="anull"),
                    "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-shortest",
                    "-movflags", "+faststart", str(out)], check=True)
    asset = gh.upload(out, "video/mp4")
    new_url = asset["browser_download_url"]
    old_ids = set(payload.get("asset_ids", []))
    payload["video_url"] = new_url
    payload["asset_ids"] = [asset["id"], *payload.get("asset_ids", [])]
    old_encoded = encode_payload(decode_payload(body))
    body = body.replace(old_url, new_url).replace(old_encoded, encode_payload(payload))
    gh.call("PATCH", f"/issues/{number}", {"body": body})
    gh.call("POST", f"/issues/{number}/comments",
            {"body": f"🎵 Musique de fond ajoutée ({music.stem}). La vidéo ci-dessus est la nouvelle version."})
    from arm import telegram
    title = issue["title"].replace("🎬 À valider : ", "")  # type: ignore[index]
    telegram.send_episode(out, issue=number, title=f"🎵 Nouvelle version avec musique\n{title}",
                          caption="", issue_url=issue["html_url"])  # type: ignore[index]
    del old_ids
    return new_url


def main() -> int:
    gh = GitHub(os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_TOKEN"])
    number = int(sys.argv[1]) if len(sys.argv) > 1 else int(os.environ["ARM_ISSUE"])
    with tempfile.TemporaryDirectory() as tmp:
        print(remix(gh, number, Path(tmp)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
