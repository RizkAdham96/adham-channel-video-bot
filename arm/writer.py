"""Pick a story and write the French script, then fact-check it.

Three model calls: choose the story, write the script and scene plan, and an
independent check of every claim against the article. A script that fails a
check is rewritten once with the problems listed; if it still fails, the run
proposes nothing rather than a doubtful video.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from arm.feeds import Story
from content.gem_script import ScriptRejected, groq_chat

SCENE_KINDS = ("hook", "news", "stat", "list", "steps", "tip", "question")
MIN_WORDS, MAX_WORDS = 110, 175  # about 45-70 seconds in Adham's voice
MIN_SCENES, MAX_SCENES = 4, 7
FORBIDDEN = re.compile(
    r"abonne[zr-]|abonne-toi|lien en bio|link in bio|\btu\b|\bton\b|\bta\b|\btes\b|\btoi\b|"
    r"\b(imagine|regarde|découvre|teste|fais|essaie|sache|pense|note|retiens|vérifie|active|utilise)\b",
    re.IGNORECASE,
)
JARGON = re.compile(r"\b(ROAS|CPA|CPM|CPC|CTR|CTV|KPI|LTV|CAC|SKAN|view[- ]through|incrémental\w*)\b", re.IGNORECASE)

AUDIENCE = (
    "Le public : des dirigeants de PME françaises (restaurants, artisans du bâtiment, "
    "e-commerçants, commerces locaux) qui font ou veulent faire de la publicité sur "
    "Meta (Facebook, Instagram), TikTok et Google. Ils ne sont pas experts."
)


@dataclass
class Scene:
    kind: str
    spoken: str
    title: str
    items: list[str] = field(default_factory=list)
    value: str = ""
    label: str = ""
    chip: str = ""


@dataclass
class VideoScript:
    topic_id: str
    title: str
    scenes: list[Scene]
    caption: str
    source_name: str
    source_url: str

    @property
    def spoken_text(self) -> str:
        return " ".join(scene.spoken for scene in self.scenes)

    def to_dict(self) -> dict:
        return {
            "topic_id": self.topic_id,
            "title": self.title,
            "caption": self.caption,
            "source_name": self.source_name,
            "source_url": self.source_url,
            "scenes": [scene.__dict__ for scene in self.scenes],
        }


def _json(text: str) -> dict:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ScriptRejected(f"invalid JSON from the model: {exc}") from exc
    if not isinstance(data, dict):
        raise ScriptRejected("the model did not return a JSON object")
    return data


def choose_story(stories: list[Story], chat=groq_chat) -> Story:
    if not stories:
        raise ScriptRejected("no candidate story")
    shortlist = stories[:15]
    listing = "\n".join(
        f"{i}. [{s.source}] {s.title} — {s.summary[:280]}" for i, s in enumerate(shortlist)
    )
    messages = [
        {"role": "system", "content": "Tu es le rédacteur en chef d'un compte Instagram de marketing digital pour PME. Réponds uniquement en JSON."},
        {"role": "user", "content": (
            f"{AUDIENCE}\n\nVoici les actualités de la semaine :\n{listing}\n\n"
            "Choisis LA plus utile pour ce public : un changement concret (nouvelle fonctionnalité, "
            "règle, format, outil, changement d'algorithme) qu'une PME peut utiliser ou doit connaître "
            "dès maintenant, disponible en France ou dans le monde. Écarte ce qui ne concerne que les "
            "grands comptes, les marchés hors Europe, la finance, la politique et les procès. "
            'Réponds : {"index": <numéro>, "raison": "<une phrase>"}. '
            'Si aucune ne convient, réponds {"index": -1, "raison": "..."}.'
        )},
    ]
    data = _json(chat(messages, max_tokens=1200))
    index = data.get("index")
    if not isinstance(index, int) or not 0 <= index < len(shortlist):
        raise ScriptRejected(f"no story judged useful: {data.get('raison', '')}")
    return shortlist[index]


def _writer_messages(story: Story, article: str, problems: list[str]) -> list[dict]:
    retry = ""
    if problems:
        retry = "\n\nTa version précédente a été refusée pour ces raisons, corrige-les :\n- " + "\n- ".join(problems)
    return [
        {"role": "system", "content": (
            "Tu écris les vidéos d'Adham Rizk, consultant en marketing digital pour les PME à Paris. "
            "Ton : direct, concret, expert mais simple, comme un consultant qui parle à un client. "
            "Tu vouvoies toujours. Réponds uniquement en JSON."
        )},
        {"role": "user", "content": (
            f"{AUDIENCE}\n\nArticle source ({story.source}) : {story.title}\n{article}\n\n"
            "Écris le script d'une vidéo verticale de 45 à 65 secondes en voix off, en français, "
            f"entre {MIN_WORDS} et {MAX_WORDS} mots parlés au total, découpée en {MIN_SCENES} à {MAX_SCENES} scènes.\n"
            "Règles :\n"
            "- Scène 1 (kind \"hook\") : une accroche qui arrête le scroll, sur ce que ça change pour la PME.\n"
            "- Ensuite : ce qui change (\"news\"), un chiffre clé s'il y en a un dans l'article (\"stat\"), "
            "ce que la PME doit faire concrètement (\"steps\" ou \"list\" ou \"tip\").\n"
            "- Dernière scène (kind \"question\") : une question qui invite à répondre en commentaire. "
            "Jamais « abonnez-vous » ni « lien en bio ».\n"
            "- N'utilise QUE des faits présents dans l'article. Aucun chiffre, date, pays ou nom inventé. "
            "Ne généralise pas et n'ajoute aucune capacité ou bénéfice que l'article ne cite pas mot pour mot "
            "(ex. ne dis pas « CRM » si l'article cite seulement un outil précis, ni « en temps réel » s'il ne le dit pas). "
            "Quand tu donnes un conseil pratique, présente-le clairement comme un conseil (« testez », « vérifiez »), pas comme un fait. "
            "Si l'article ne dit pas que c'est disponible en France, ne le dis pas.\n"
            "- UNE seule idée principale : la nouveauté la plus utile pour une PME. Si l'article annonce plusieurs "
            "nouveautés, garde la meilleure (au maximum 2) et ignore le reste.\n"
            "- Parle comme à un restaurateur ou un artisan : aucun sigle (ROAS, CPA, CTV, CPM…), aucun jargon "
            "non expliqué. Dis « le coût par client » plutôt que « CPA ».\n"
            "- Vouvoiement strict, y compris dans l'accroche (« Imaginez », jamais « Imagine »).\n"
            "- Le texte parlé s'écrit comme on parle : phrases courtes, pas d'abréviations, nombres en chiffres.\n"
            "- Texte à l'écran très court : title ≤ 7 mots, chaque item ≤ 6 mots, chip ≤ 2 mots "
            "(ex. « META », « TIKTOK », « GOOGLE ADS », « CONSEIL »). Dans title, entoure 1 ou 2 mots "
            "importants avec des astérisques pour les mettre en couleur.\n"
            "- Pour \"stat\" : value = le chiffre tel qu'écrit dans l'article (ex. « 30 % »), label ≤ 6 mots.\n"
            "- Pour \"list\"/\"steps\" : 2 à 4 items.\n"
            "- caption : la légende Instagram, 2 à 4 phrases utiles + 5 à 8 hashtags pertinents en français, "
            "uniquement liés au sujet et à la plateforme concernée (pas #Meta pour une actu Google), "
            "sans « abonnez-vous ».\n\n"
            'Format : {"title": "<titre interne court>", "caption": "...", "scenes": ['
            '{"kind": "hook", "spoken": "...", "title": "...", "chip": "", "items": [], "value": "", "label": ""}, ...]}'
            f"{retry}"
        )},
    ]


def _checker_messages(article: str, script: VideoScript) -> list[dict]:
    lines = []
    for i, scene in enumerate(script.scenes, 1):
        screen = " | ".join(x for x in [scene.chip, scene.title, scene.value, scene.label, *scene.items] if x)
        lines.append(f"Scène {i} — dit : {scene.spoken}\n  écran : {screen}")
    return [
        {"role": "system", "content": "Tu es un fact-checker rigoureux. Réponds uniquement en JSON."},
        {"role": "user", "content": (
            f"Article source :\n{article}\n\nScript de la vidéo :\n" + "\n".join(lines) +
            f"\n\nLégende : {script.caption}\n\n"
            "Vérifie chaque affirmation factuelle (chiffres, dates, disponibilité, pays, noms de "
            "fonctionnalités, ce que fait la fonctionnalité) contre l'article. Un conseil pratique "
            "général n'est pas une erreur ; une affirmation absente de l'article ou déformée en est une. "
            'Réponds : {"ok": true|false, "problemes": ["<affirmation fausse ou non sourcée et pourquoi>", ...]}'
        )},
    ]


def _parse_script(data: dict, story: Story) -> VideoScript:
    scenes_raw = data.get("scenes")
    if not isinstance(scenes_raw, list):
        raise ScriptRejected("no scenes")
    scenes = []
    for raw in scenes_raw:
        if not isinstance(raw, dict):
            raise ScriptRejected("a scene is not an object")
        items = raw.get("items") or []
        scenes.append(Scene(
            kind=str(raw.get("kind", "")).strip().lower(),
            spoken=str(raw.get("spoken", "")).strip(),
            title=str(raw.get("title", "")).strip(),
            items=[str(x).strip() for x in items if str(x).strip()] if isinstance(items, list) else [],
            value=str(raw.get("value", "") or "").strip(),
            label=str(raw.get("label", "") or "").strip(),
            chip=str(raw.get("chip", "") or "").strip().upper(),
        ))
    return VideoScript(
        topic_id=story.topic_id,
        title=str(data.get("title", story.title)).strip() or story.title,
        scenes=scenes,
        caption=str(data.get("caption", "")).strip(),
        source_name=story.source,
        source_url=story.url,
    )


def validate(script: VideoScript, article: str) -> list[str]:
    problems: list[str] = []
    if not MIN_SCENES <= len(script.scenes) <= MAX_SCENES:
        problems.append(f"il faut {MIN_SCENES} à {MAX_SCENES} scènes, pas {len(script.scenes)}")
    words = len(script.spoken_text.split())
    if not MIN_WORDS <= words <= MAX_WORDS:
        problems.append(f"le texte parlé fait {words} mots, il en faut {MIN_WORDS} à {MAX_WORDS}")
    if script.scenes and script.scenes[0].kind != "hook":
        problems.append("la première scène doit être \"hook\"")
    if script.scenes and script.scenes[-1].kind != "question":
        problems.append("la dernière scène doit être \"question\"")
    for i, scene in enumerate(script.scenes, 1):
        if scene.kind not in SCENE_KINDS:
            problems.append(f"scène {i} : kind inconnu « {scene.kind} »")
        if not scene.spoken or not scene.title:
            problems.append(f"scène {i} : spoken et title sont obligatoires")
        if len(scene.title.replace("*", "").split()) > 9:
            problems.append(f"scène {i} : title trop long")
        if scene.kind in {"list", "steps"} and not 2 <= len(scene.items) <= 4:
            problems.append(f"scène {i} : il faut 2 à 4 items")
        if any(len(item.split()) > 8 for item in scene.items):
            problems.append(f"scène {i} : un item est trop long")
        if scene.kind == "stat":
            digits = re.findall(r"\d+(?:[.,]\d+)?", scene.value)
            if not digits:
                problems.append(f"scène {i} : value doit contenir un chiffre")
            for d in digits:
                if d not in article and d.replace(",", ".") not in article and d.replace(".", ",") not in article:
                    problems.append(f"scène {i} : le chiffre {d} n'est pas dans l'article")
        if FORBIDDEN.search(scene.spoken) or FORBIDDEN.search(scene.title):
            problems.append(f"scène {i} : tutoiement ou appel à s'abonner interdit")
    jargon = set(m.lower() for m in JARGON.findall(script.spoken_text))
    if jargon:
        problems.append("jargon interdit dans le texte parlé : " + ", ".join(sorted(jargon)))
    if not script.caption or FORBIDDEN.search(script.caption):
        problems.append("légende absente, ou avec tutoiement / appel à s'abonner")
    return problems


def write_script(story: Story, article: str, chat=groq_chat, attempts: int = 3) -> VideoScript:
    problems: list[str] = []
    for _ in range(attempts):
        data = _json(chat(_writer_messages(story, article, problems), max_tokens=6000, reasoning="medium"))
        try:
            script = _parse_script(data, story)
        except ScriptRejected as exc:
            problems = [str(exc)]
            continue
        problems = validate(script, article)
        if problems:
            continue
        verdict = _json(chat(_checker_messages(article, script), max_tokens=3000, reasoning="medium"))
        if verdict.get("ok") is True and not verdict.get("problemes"):
            script.caption = f"{script.caption}\n\nSource : {story.source}"
            return script
        problems = [str(p) for p in verdict.get("problemes") or ["le fact-check a refusé le script"]]
    raise ScriptRejected("script rejected after rewrite: " + "; ".join(problems))
