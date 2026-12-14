"""Check an episode against today's official documentation (Tavily search).

The syllabus is written once; platforms keep renaming features and changing
rules. Before each episode, this searches the platforms' own help pages for
the episode's subject and asks the model to flag any point the sources now
contradict. The result goes into the approval issue for Adham to judge; it
never rewrites the episode on its own.

Free tier friendly: 2 searches per episode. Without TAVILY_API_KEY the check
is skipped and the issue says so.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from arm.series import Episode
from content.gem_script import groq_chat

TAVILY_URL = "https://api.tavily.com/search"

OFFICIAL_DOMAINS = {
    "meta-ads": ["facebook.com", "meta.com", "about.fb.com"],
    "google-ads": ["support.google.com", "blog.google", "ads.google.com", "business.google.com"],
    "analytics": ["support.google.com", "developers.google.com", "cnil.fr", "facebook.com"],
    "content": ["about.instagram.com", "creators.instagram.com", "help.instagram.com", "facebook.com"],
}

PLATFORM_WORDS = {
    "meta-ads": "Meta Ads",
    "google-ads": "Google Ads",
    "analytics": "Google Analytics 4 marketing measurement",
    "content": "Instagram Reels creators",
}


@dataclass
class FreshnessReport:
    checked: bool
    note: str = ""
    flags: list[dict] = field(default_factory=list)
    sources: list[dict] = field(default_factory=list)

    def markdown(self) -> str:
        if not self.checked:
            return f"**Vérification d'actualité :** non faite ({self.note})."
        lines = ["**Vérification d'actualité (sources officielles, aujourd'hui) :**"]
        if self.flags:
            for f in self.flags:
                src = f" — [source]({f['source']})" if f.get("source") else ""
                lines.append(f"- ⚠️ {f.get('point', '')} → {f.get('issue', '')}{src}")
            lines.append("Corrigez avec `/refuser` + ce qu'il faut changer si c'est confirmé.")
        else:
            lines.append("- ✅ Rien de contredit par les sources officielles consultées.")
        if self.sources:
            lines.append("<details><summary>Sources consultées</summary>\n")
            lines += [f"- [{s['title'][:90]}]({s['url']})" for s in self.sources]
            lines.append("</details>")
        return "\n".join(lines)


def _tavily(query: str, domains: list[str], api_key: str) -> list[dict]:
    payload = {
        "query": query,
        "search_depth": "basic",
        "max_results": 5,
        "include_domains": domains,
        "include_answer": False,
    }
    request = Request(
        TAVILY_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request, timeout=40) as response:
        data = json.loads(response.read().decode("utf-8"))
    return [
        {"title": str(r.get("title", "")), "url": str(r.get("url", "")), "content": str(r.get("content", ""))[:1200]}
        for r in data.get("results", [])
        if r.get("url")
    ]


def queries_for(ep: Episode) -> list[str]:
    platform = PLATFORM_WORDS.get(ep.series_slug, ep.series_name)
    return [f"{platform} {ep.title}", f"{platform} {ep.goal}"]


def _judge_messages(ep: Episode, sources: list[dict]) -> list[dict]:
    blocks = "\n\n".join(f"[{i}] {s['title']} ({s['url']})\n{s['content']}" for i, s in enumerate(sources))
    return [
        {"role": "system", "content": "Tu es un expert publicitaire qui vérifie qu'une formation est à jour. Réponds uniquement en JSON."},
        {"role": "user", "content": (
            f"Contenu de l'épisode :\n{ep.outline_text()}\n\nExtraits de documentation officielle récupérés aujourd'hui :\n{blocks}\n\n"
            "Signale UNIQUEMENT les points de l'épisode que ces extraits contredisent clairement : fonctionnalité "
            "renommée ou supprimée, règle ou seuil qui a changé, option qui n'existe plus. N'invente rien : si un "
            "extrait ne parle pas d'un point, ce n'est pas une contradiction. Un conseil de méthode n'est pas contredit "
            "par l'absence de mention.\n"
            'Réponds : {"flags": [{"point": "<le point de l\'épisode>", "issue": "<ce qui a changé, en une phrase>", '
            '"source": <numéro de l\'extrait>}]} — liste vide si rien n\'est contredit.'
        )},
    ]


def check_episode(ep: Episode, *, search=_tavily, chat=groq_chat) -> FreshnessReport:
    api_key = os.getenv("TAVILY_API_KEY", "").strip()
    if not api_key:
        return FreshnessReport(False, "clé TAVILY_API_KEY absente")
    domains = OFFICIAL_DOMAINS.get(ep.series_slug, [])
    sources: list[dict] = []
    seen: set[str] = set()
    try:
        for query in queries_for(ep):
            for result in search(query, domains, api_key):
                if result["url"] not in seen:
                    seen.add(result["url"])
                    sources.append(result)
    except (HTTPError, URLError, TimeoutError, ValueError) as exc:
        return FreshnessReport(False, f"recherche indisponible : {exc.__class__.__name__}")
    if not sources:
        return FreshnessReport(True, "aucune source officielle trouvée")
    sources = sources[:8]
    try:
        data = json.loads(chat(_judge_messages(ep, sources), max_tokens=3000, reasoning="medium"))
    except Exception as exc:  # the check is advisory: never block a video on it
        return FreshnessReport(False, f"analyse indisponible : {exc.__class__.__name__}", sources=sources)
    flags = []
    for flag in data.get("flags") or []:
        if not isinstance(flag, dict):
            continue
        index = flag.get("source")
        url = sources[index]["url"] if isinstance(index, int) and 0 <= index < len(sources) else ""
        flags.append({"point": str(flag.get("point", ""))[:300], "issue": str(flag.get("issue", ""))[:300], "source": url})
    return FreshnessReport(True, flags=flags, sources=sources)
