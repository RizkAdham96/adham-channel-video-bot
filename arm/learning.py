"""The video bot learns from its own mistakes and results.

Three sources, all stored in brain/ (public, read by the page monitor in
ai-marketing-team, which copies them into the team's memory):

1. Refusals: every "/refuser + reason" becomes a permanent lesson, not only a
   fix for that one episode (brain/lessons.md).
2. Its own writing mistakes: each problem the validator or the fact-checker
   finds is counted; the most frequent ones are given to the writer up front so
   it stops repeating them (state/arm_mistakes.json).
3. Results: 72 h after an episode is published, its Instagram numbers are
   compared with the other episodes. The hooks that beat the median and the
   ones that fell short are shown to the writer as examples (brain/performance.md).

Applied improvements from the page monitor live in brain/applied.md (written by
the Telegram listener). The writer reads all of it.
"""

from __future__ import annotations

import json
import re
import statistics
from datetime import datetime, timedelta, timezone
from pathlib import Path

LESSONS = Path("brain/lessons.md")
PERFORMANCE_JSON = Path("brain/performance.json")
PERFORMANCE_MD = Path("brain/performance.md")
MISTAKES = Path("state/arm_mistakes.json")
LESSONS_HEADER = ("# Leçons du bot vidéo\n\nTirées des refus d'Adham. Le bot vidéo les applique à chaque épisode ; "
                  "le moniteur de page (ai-marketing-team) les recopie dans growth-os/memory/rules.md.\n\n")
MATURE_AFTER = timedelta(hours=72)


def _today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


# ------------------------------------------------------------ 1. refusals

def record_refusal(topic_id: str, feedback: str, path: Path = LESSONS) -> bool:
    feedback = " ".join((feedback or "").split())
    if not feedback:
        return False
    current = path.read_text(encoding="utf-8") if path.exists() else LESSONS_HEADER
    line = f"- {_today()} [bot vidéo] (refus {topic_id}) {feedback}"
    if feedback in current:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(current.rstrip("\n") + "\n" + line + "\n", encoding="utf-8")
    return True


def lessons(path: Path = LESSONS, limit: int = 15) -> list[str]:
    if not path.exists():
        return []
    return [line for line in path.read_text(encoding="utf-8").splitlines() if line.startswith("- ")][-limit:]


# ------------------------------------------------------------ 2. own mistakes

def _normalise(problem: str) -> str:
    text = re.sub(r"^scène \d+ : ", "", problem.strip())
    text = re.sub(r"« [^»]* »", "« … »", text)
    text = re.sub(r"\d+", "N", text)
    return text[:160]


def record_mistakes(problems: list[str], path: Path = MISTAKES) -> None:
    if not problems:
        return
    counts = json.loads(path.read_text()) if path.exists() else {}
    for p in {_normalise(p) for p in problems}:
        counts[p] = counts.get(p, 0) + 1
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(dict(sorted(counts.items(), key=lambda kv: -kv[1])), ensure_ascii=False, indent=1))


def frequent_mistakes(path: Path = MISTAKES, limit: int = 6, minimum: int = 2) -> list[str]:
    if not path.exists():
        return []
    counts = json.loads(path.read_text())
    return [p for p, n in sorted(counts.items(), key=lambda kv: -kv[1]) if n >= minimum][:limit]


# ------------------------------------------------------------ 3. results

def _score(m: dict) -> float:
    """Signal over activity: saves and shares per 1,000 views, then watch time."""
    views = m.get("views") or m.get("reach") or 0
    if not views:
        return 0.0
    return 1000 * (m.get("saved", 0) * 2 + m.get("shares", 0) * 2 + m.get("comments", 0)) / views


def update_performance(log, insights, now: datetime | None = None,
                       json_path: Path = PERFORMANCE_JSON, md_path: Path = PERFORMANCE_MD) -> int:
    """Measure published episodes once they are 72 h old. `insights(media_id)` returns metrics."""
    now = now or datetime.now(timezone.utc)
    data = json.loads(json_path.read_text()) if json_path.exists() else {}
    hooks = {r.get("topic_id"): r.get("hook") or r.get("title", "") for r in log.load() if r.get("status") == "proposed"}
    added = 0
    for topic_id, rec in log.latest().items():
        if rec.get("status") != "published" or not rec.get("media_id") or topic_id in data:
            continue
        at = datetime.fromisoformat(rec["at"]) if rec.get("at") else None
        if at and now - at < MATURE_AFTER:
            continue
        metrics = insights(str(rec["media_id"]))
        if not metrics:
            continue
        data[topic_id] = {"hook": hooks.get(topic_id, ""), "title": rec.get("title", ""), "measured": now.date().isoformat(),
                          **{k: int(v) for k, v in metrics.items()}, "score": round(_score(metrics), 1)}
        added += 1
    if added:
        json_path.parent.mkdir(parents=True, exist_ok=True)
        json_path.write_text(json.dumps(data, ensure_ascii=False, indent=1))
        md_path.write_text(performance_markdown(data), encoding="utf-8")
    return added


def performance_markdown(data: dict) -> str:
    rows = sorted(data.items(), key=lambda kv: -kv[1]["score"])
    lines = ["# Résultats des épisodes (mesurés à 72 h)", "",
             "Score = (2 × enregistrements + 2 × partages + commentaires) pour 1 000 vues.", "",
             "| Épisode | Accroche | Vues | Enreg. | Partages | Temps moyen (s) | Score |", "|---|---|---|---|---|---|---|"]
    for tid, d in rows:
        watch = round(d.get("ig_reels_avg_watch_time", 0) / 1000, 1)
        lines.append(f"| {tid} | {d['hook'][:70]} | {d.get('views', 0)} | {d.get('saved', 0)} | {d.get('shares', 0)} | {watch} | {d['score']} |")
    return "\n".join(lines) + "\n"


def performance_examples(json_path: Path = PERFORMANCE_JSON) -> tuple[list[str], list[str]]:
    """Hooks above and below the median, once at least 3 episodes are measured."""
    if not json_path.exists():
        return [], []
    data = json.loads(json_path.read_text())
    measured = [d for d in data.values() if d.get("hook")]
    if len(measured) < 3:
        return [], []
    median = statistics.median(d["score"] for d in measured)
    ranked = sorted(measured, key=lambda d: -d["score"])
    fmt = lambda d: f"« {d['hook']} » (score {d['score']}, médiane {median:.1f})"  # noqa: E731
    best = [fmt(d) for d in ranked if d["score"] > median][:3]
    worst = [fmt(d) for d in reversed(ranked) if d["score"] < median][:3]
    return best, worst


# ------------------------------------------------------------ for the writer

def writer_context() -> str:
    parts = []
    learned = lessons()
    if learned:
        parts.append("Leçons tirées des refus d'Adham (à respecter à chaque épisode) :\n" + "\n".join(learned))
    mistakes = frequent_mistakes()
    if mistakes:
        parts.append("Erreurs que tu as déjà faites plusieurs fois, évite-les dès la première version :\n- "
                     + "\n- ".join(mistakes))
    best, worst = performance_examples()
    if best:
        parts.append("Accroches qui ont le mieux marché sur le compte (inspire-toi de leur mécanique, "
                     "pas de leurs mots) :\n- " + "\n- ".join(best))
    if worst:
        parts.append("Accroches qui ont le moins marché (évite cette mécanique) :\n- " + "\n- ".join(worst))
    return "\n\n".join(parts)
