"""The course series: what comes next, in order.

Series live in series/<slug>.json and run in the order of series/order.json.
Each episode is one video. An episode waiting for approval blocks the next
one, so episodes always go out in order; a refused episode is remade.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

SERIES_DIR = Path(__file__).resolve().parent.parent / "series"


@dataclass(frozen=True)
class Episode:
    series_slug: str
    series_name: str
    chip: str
    hashtags: tuple[str, ...]
    number: int
    total: int
    title: str
    goal: str
    points: tuple[str, ...]
    example: str
    previous_title: str
    next_title: str

    @property
    def topic_id(self) -> str:
        return f"{self.series_slug}-{self.number:02d}"

    @property
    def label(self) -> str:
        return f"Épisode {self.number}/{self.total}"

    def outline_text(self) -> str:
        lines = [f"Série : {self.series_name} — {self.label} : {self.title}", f"Objectif : {self.goal}", "Points clés :"]
        lines += [f"- {p}" for p in self.points]
        lines.append(f"Exemple : {self.example}")
        return "\n".join(lines)


def load_series(slug: str, directory: Path = SERIES_DIR) -> dict:
    return json.loads((directory / f"{slug}.json").read_text(encoding="utf-8"))


def all_episodes(directory: Path = SERIES_DIR) -> list[Episode]:
    order = json.loads((directory / "order.json").read_text(encoding="utf-8"))
    episodes: list[Episode] = []
    for slug in order:
        data = load_series(slug, directory)
        eps = data["episodes"]
        for i, ep in enumerate(eps):
            episodes.append(Episode(
                series_slug=data["slug"], series_name=data["name"], chip=data["chip"],
                hashtags=tuple(data.get("hashtags", [])), number=i + 1, total=len(eps),
                title=ep["title"], goal=ep["goal"], points=tuple(ep["points"]), example=ep["example"],
                previous_title=eps[i - 1]["title"] if i > 0 else "",
                next_title=eps[i + 1]["title"] if i + 1 < len(eps) else "",
            ))
    return episodes


def next_episode(latest_status: dict[str, dict], directory: Path = SERIES_DIR) -> tuple[Episode | None, str]:
    """Return (episode to make, reason). None while an episode awaits approval or when all are done."""
    for episode in all_episodes(directory):
        record = latest_status.get(episode.topic_id)
        status = (record or {}).get("status")
        if status == "published":
            continue
        if status == "proposed":
            return None, f"{episode.series_name} {episode.label} is waiting for approval"
        return episode, ""
    return None, "every episode of every series is published"
