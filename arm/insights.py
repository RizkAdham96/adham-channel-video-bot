"""Weekly performance report for @adhamrizkmarketing, as a GitHub issue.

Reads Instagram insights for everything the bot published in the last 30
days and ranks what works: watch time for Reels (the hook held people),
saves and shares per reach (the content was worth keeping or sending).
Needs the instagram_business_manage_insights permission on the token.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import urlopen

from arm.state import ArmLog

REEL_METRICS = ["reach", "views", "saved", "shares", "comments", "likes", "ig_reels_avg_watch_time"]
CAROUSEL_METRICS = ["reach", "views", "saved", "shares", "comments", "likes"]
REPORT_STATE = Path("state/arm_report.json")


def _get(base: str, path: str, params: dict, token: str) -> dict:
    url = f"{base}/{path}?{urlencode({**params, 'access_token': token})}"
    with urlopen(url, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


def media_insights(media_id: str, metrics: list[str], fetch) -> dict[str, float]:
    """All metrics in one call; if Instagram refuses one, ask for them one by one."""
    def parse(data: dict) -> dict[str, float]:
        out = {}
        for item in data.get("data", []):
            values = item.get("values") or [{}]
            value = item.get("total_value", {}).get("value", values[0].get("value", 0))
            out[item.get("name", "")] = float(value or 0)
        return out
    try:
        return parse(fetch(f"{media_id}/insights", {"metric": ",".join(metrics)}))
    except HTTPError:
        result: dict[str, float] = {}
        for metric in metrics:
            try:
                result.update(parse(fetch(f"{media_id}/insights", {"metric": metric})))
            except HTTPError:
                continue
        return result


def published_items(log: ArmLog, since: datetime) -> list[dict]:
    items = []
    for record in log.load():
        if record.get("status") not in {"published", "carousel_published"} or not record.get("media_id"):
            continue
        at = datetime.fromisoformat(record["at"])
        if at < since:
            continue
        kind = "Carrousel" if record["status"] == "carousel_published" else "Reel"
        items.append({"topic_id": record["topic_id"].replace("#carousel", ""), "kind": kind,
                      "media_id": str(record["media_id"]), "title": record.get("title", ""),
                      "permalink": record.get("permalink", ""), "at": at})
    return items


def _fmt_seconds(ms: float) -> str:
    return f"{ms / 1000:.1f} s" if ms else "–"


def build_report(items: list[dict], followers: int, previous_followers: int | None, now: datetime) -> str:
    lines = [f"### 📊 Rapport du {now:%d/%m/%Y}", ""]
    if previous_followers is not None:
        delta = followers - previous_followers
        lines.append(f"**Abonnés : {followers}** ({'+' if delta >= 0 else ''}{delta} en 7 jours)")
    else:
        lines.append(f"**Abonnés : {followers}**")
    lines.append("")
    if not items:
        lines.append("Aucune publication du bot sur les 30 derniers jours.")
        return "\n".join(lines)
    lines += ["| Épisode | Type | Portée | Vues | Temps moyen regardé | Enregistrements | Partages | Commentaires |",
              "|---|---|---|---|---|---|---|---|"]
    for it in sorted(items, key=lambda x: x["at"], reverse=True):
        m = it["metrics"]
        name = f"[{it['topic_id']}]({it['permalink']})" if it["permalink"] else it["topic_id"]
        lines.append(f"| {name} | {it['kind']} | {int(m.get('reach', 0))} | {int(m.get('views', 0))} | "
                     f"{_fmt_seconds(m.get('ig_reels_avg_watch_time', 0)) if it['kind'] == 'Reel' else '–'} | "
                     f"{int(m.get('saved', 0))} | {int(m.get('shares', 0))} | {int(m.get('comments', 0))} |")
    lines.append("")

    def rate(it: dict, key: str) -> float:
        reach = it["metrics"].get("reach", 0)
        return it["metrics"].get(key, 0) / reach if reach else 0.0

    reels = [it for it in items if it["kind"] == "Reel" and it["metrics"].get("reach")]
    lines.append("**Ce qui marche :**")
    if reels:
        best_hook = max(reels, key=lambda it: it["metrics"].get("ig_reels_avg_watch_time", 0))
        lines.append(f"- Accroche qui retient le plus : **{best_hook['topic_id']}** "
                     f"({_fmt_seconds(best_hook['metrics'].get('ig_reels_avg_watch_time', 0))} regardées en moyenne).")
    ranked = [it for it in items if it["metrics"].get("reach")]
    if ranked:
        best_save = max(ranked, key=lambda it: rate(it, "saved"))
        best_share = max(ranked, key=lambda it: rate(it, "shares"))
        lines.append(f"- Le plus enregistré : **{best_save['topic_id']}** ({best_save['kind']}, "
                     f"{rate(best_save, 'saved') * 100:.1f} % de la portée) : le sujet que les gens veulent garder.")
        lines.append(f"- Le plus partagé : **{best_share['topic_id']}** ({best_share['kind']}, "
                     f"{rate(best_share, 'shares') * 100:.1f} % de la portée) : le meilleur signal pour toucher de nouvelles personnes.")
        reels_reach = [it["metrics"]["reach"] for it in ranked if it["kind"] == "Reel"]
        car_reach = [it["metrics"]["reach"] for it in ranked if it["kind"] == "Carrousel"]
        if reels_reach and car_reach:
            lines.append(f"- Portée moyenne : Reels {sum(reels_reach) / len(reels_reach):.0f} · "
                         f"carrousels {sum(car_reach) / len(car_reach):.0f}.")
    return "\n".join(lines)


def run(state_path: Path = Path("state/arm_log.json"), now: datetime | None = None) -> int:
    from arm.igtoken import current_token
    from arm.review import GitHub

    now = now or datetime.now(timezone.utc)
    token = current_token()
    base = "https://graph.instagram.com/" + os.getenv("ARM_META_API_VERSION", "v26.0")
    fetch = lambda path, params: _get(base, path, params, token)  # noqa: E731
    items = published_items(ArmLog(state_path), now - timedelta(days=30))
    for it in items:
        it["metrics"] = media_insights(it["media_id"], REEL_METRICS if it["kind"] == "Reel" else CAROUSEL_METRICS, fetch)
    try:
        followers = int(fetch("me", {"fields": "followers_count"}).get("followers_count", 0))
    except HTTPError:
        followers = 0
    previous = json.loads(REPORT_STATE.read_text()) if REPORT_STATE.exists() else {}
    body = build_report(items, followers, previous.get("followers"), now)
    REPORT_STATE.parent.mkdir(parents=True, exist_ok=True)
    REPORT_STATE.write_text(json.dumps({"followers": followers, "at": now.isoformat(timespec="seconds")}, indent=2))
    gh = GitHub(os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_TOKEN"])
    issue = gh.call("POST", "/issues", {"title": f"📊 Rapport de la semaine — {now:%d/%m/%Y}", "body": body})
    print(f"report: {issue['html_url']}", file=sys.stderr)  # type: ignore[index]
    from arm import telegram
    telegram.notify(f"📊 Rapport de la semaine\n\n{body[:3300]}\n\n{issue['html_url']}")  # type: ignore[index]
    return 0


if __name__ == "__main__":
    sys.exit(run())
