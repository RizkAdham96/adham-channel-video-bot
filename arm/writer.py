"""Turn one course episode into a French video script, then check it.

The substance comes from the syllabus written for each series (series/*.json):
the model only turns the episode's points into spoken French and a scene
plan. An independent second call checks that nothing was added beyond the
syllabus. A script that fails a check is rewritten with the problems listed;
after three failures the run proposes nothing rather than a weak video.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from arm.series import Episode
from content.gem_script import ScriptRejected, groq_chat

SCENE_KINDS = ("hook", "concept", "stat", "calc", "list", "steps", "tip", "example", "question")
MIN_WORDS, MAX_WORDS = 140, 225  # about 60-92 seconds in Adham's voice
MIN_SCENES, MAX_SCENES = 5, 8
FORBIDDEN = re.compile(
    r"abonne[zr-]|abonne-toi|lien en bio|link in bio|\btu\b|\bton\b|\bta\b|\btes\b|\btoi\b|"
    r"(?:^|[.!?»]\s+)(imagine|regarde|découvre|teste|fais|essaie|sache|retiens|vérifie|active|utilise|pense|note)\b",
    re.IGNORECASE,
)
ACRONYM = re.compile(r"\b[A-Z][A-Z0-9]{1,5}\b")
ALLOWED_ACRONYMS = {"PME", "API", "QR", "SMS", "ET", "OU"}

AUDIENCE = (
    "Le public : des dirigeants de petites et moyennes entreprises françaises, surtout des "
    "restaurants et des entreprises de rénovation. Ils sont intelligents mais pas experts en marketing. "
    "Ils veulent des méthodes concrètes que les pros utilisent vraiment, jamais des généralités."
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
    series_name: str = ""
    episode_label: str = ""

    @property
    def spoken_text(self) -> str:
        return " ".join(scene.spoken for scene in self.scenes)

    def to_dict(self) -> dict:
        return {
            "topic_id": self.topic_id, "title": self.title, "caption": self.caption,
            "series": self.series_name, "episode": self.episode_label,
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


def applied_rules(path: str = "brain/applied.md") -> list[str]:
    """Improvements from the page monitor that Adham applied for the video bot."""
    from pathlib import Path
    p = Path(path)
    if not p.exists():
        return []
    return [line for line in p.read_text(encoding="utf-8").splitlines() if "[bot vidéo]" in line][-12:]


def _writer_messages(ep: Episode, problems: list[str], feedback: str) -> list[dict]:
    recap = (
        f"- Scène 1 (kind \"hook\") : commence par UNE phrase qui rappelle l'épisode précédent "
        f"(« {ep.previous_title} ») puis enchaîne sur l'accroche de cet épisode.\n"
        if ep.previous_title else
        "- Scène 1 (kind \"hook\") : présente la série en une phrase (ce qu'on va apprendre de A à Z), "
        "puis l'accroche de ce premier épisode.\n"
    )
    teaser = (
        f"- Dernière scène (kind \"question\") : annonce le prochain épisode (« {ep.next_title} ») "
        "en une phrase, puis pose une question précise qui invite à répondre en commentaire.\n"
        if ep.next_title else
        "- Dernière scène (kind \"question\") : conclus la série en une phrase, puis pose une question "
        "précise qui invite à répondre en commentaire.\n"
    )
    extra = ""
    from arm.learning import writer_context
    memory = writer_context()
    if memory:
        extra += "\n\n" + memory
    learned = applied_rules()
    if learned:
        extra += ("\n\nLeçons tirées des résultats du compte, validées par Adham (applique-les sauf si elles "
                  "contredisent une règle ci-dessus) :\n" + "\n".join(learned))
    if feedback:
        extra += f"\n\nAdham a refusé une version précédente de cet épisode avec ce commentaire, tiens-en compte : {feedback}"
    if problems:
        extra += "\n\nTa version précédente a été refusée pour ces raisons, corrige-les :\n- " + "\n- ".join(problems)
    return [
        {"role": "system", "content": (
            "Tu écris les vidéos d'Adham Rizk, consultant en marketing digital pour les PME à Paris. "
            "Il enseigne comme un formateur expert : direct, précis, concret, jamais de généralités ni de "
            "remplissage. Tu vouvoies toujours. Réponds uniquement en JSON."
        )},
        {"role": "user", "content": (
            f"{AUDIENCE}\n\nVoici le contenu de l'épisode, écrit par Adham. C'est ta SEULE source :\n"
            f"{ep.outline_text()}\n\n"
            "Écris le script d'une vidéo verticale de 60 à 90 secondes en voix off, en français, "
            f"entre {MIN_WORDS} et {MAX_WORDS} mots parlés au total, en {MIN_SCENES} à {MAX_SCENES} scènes.\n"
            "Règles :\n"
            f"{recap}"
            "- Ensuite, enseigne les points clés dans l'ordre logique, avec leurs chiffres et leurs exemples. "
            "Utilise \"concept\" pour expliquer, \"stat\" pour un chiffre fort, \"steps\" ou \"list\" pour une méthode, "
            "\"example\" pour l'exemple restaurant ou rénovation, \"tip\" pour l'astuce de pro.\n"
            "- CALCULS : dès que le contenu contient un calcul (division, multiplication, marge, coût par client, "
            "ROAS…), montre-le avec une scène \"calc\" au lieu d'un simple chiffre : le spectateur voit le calcul "
            "se construire pendant que vous le dites. items = les lignes du calcul dans l'ordre où vous les dites, "
            "2 à 4 lignes, chacune = un opérateur (sauf la première) + un nombre + 2 à 4 mots, et la dernière "
            "commence par « = ». Exemple : [\"3 000 € de budget\", \"÷ 25 devis\", \"= 120 € par devis\"]. "
            "Dans spoken, dites chaque nombre dans le même ordre (« 3 000 euros de budget, divisé par 25 devis, "
            "égale 120 euros par devis »).\n"
            f"{teaser}"
            "- N'ajoute AUCUN fait, chiffre, outil ou affirmation absent du contenu ci-dessus. Tu peux "
            "reformuler, raccourcir et choisir les points les plus forts, jamais inventer ni généraliser.\n"
            "- Chaque terme technique est expliqué en mots simples la première fois qu'il apparaît.\n"
            "- Vouvoiement strict, y compris dans l'accroche (« Imaginez », jamais « Imagine »). "
            "Jamais « abonnez-vous » ni « lien en bio ».\n"
            "- Le texte parlé s'écrit comme on parle : phrases courtes, nombres en chiffres, euros écrits « euros », "
            "aucun emoji ni symbole (écris « divisé par », « égal »). Les listes vont à l'écran, pas en « 1, 2, 3 » lus.\n"
            "- Texte à l'écran très court : title ≤ 7 mots, chaque item ≤ 6 mots. Dans title, entoure 1 ou 2 "
            "mots importants avec des astérisques pour les mettre en couleur.\n"
            "- Pour \"stat\" : value = le chiffre tel qu'il est écrit dans le contenu (ex. « 84 € »), label ≤ 6 mots.\n"
            "- Pour \"list\"/\"steps\" : 2 à 4 items.\n"
            "- caption : la légende Instagram, 2 à 4 phrases qui résument ce qu'on apprend, sans hashtags "
            "et sans « abonnez-vous ».\n\n"
            'Format : {"caption": "...", "scenes": [{"kind": "hook", "spoken": "...", "title": "...", '
            '"items": [], "value": "", "label": ""}, ...]}'
            f"{extra}"
        )},
    ]


def _checker_messages(ep: Episode, script: VideoScript) -> list[dict]:
    lines = []
    for i, scene in enumerate(script.scenes, 1):
        screen = " | ".join(x for x in [scene.title, scene.value, scene.label, *scene.items] if x)
        lines.append(f"Scène {i} — dit : {scene.spoken}\n  écran : {screen}")
    return [
        {"role": "system", "content": "Tu es un relecteur exigeant. Réponds uniquement en JSON."},
        {"role": "user", "content": (
            f"Contenu de référence de l'épisode :\n{ep.outline_text()}\n"
            + (f"Titre de l'épisode précédent (son rappel est autorisé tel quel) : « {ep.previous_title} »\n" if ep.previous_title else "")
            + (f"Titre de l'épisode suivant (son annonce est autorisée) : « {ep.next_title} »\n" if ep.next_title else "")
            + f"\nScript de la vidéo :\n" + "\n".join(lines) + f"\n\nLégende : {script.caption}\n\n"
            "Vérifie trois choses :\n"
            "1. Chaque fait, chiffre, outil et affirmation du script vient du contenu de référence, sans "
            "déformation ni généralisation. Le rappel de l'épisode précédent, l'annonce du suivant et la "
            "question finale ne sont pas des faits.\n"
            "2. Les calculs et chiffres sont exacts et cohérents avec le contenu.\n"
            "3. Le script reste concret et utile : signale toute phrase creuse ou générique "
            "(« le marketing est important », « soyez créatif »).\n"
            "N'est PAS un problème : un point du contenu de référence qui n'est pas mentionné. Une vidéo de "
            "60 secondes ne peut pas tout couvrir ; ne signale que ce qui est faux, déformé, inventé, mal "
            "calculé ou creux.\n"
            'Réponds : {"ok": true|false, "problemes": ["<problème précis>", ...]}'
        )},
    ]


SPOKEN_REPLACEMENTS = (("÷", " divisé par "), ("×", " fois "), ("=", " égale "), ("→", ", "), ("≈", " environ "), ("%", " %"))
EMOJI = re.compile(r"[\u2190-\u2BFF\U0001F000-\U0001FAFF\uFE0F\u20E3]")


def speakable(text: str) -> str:
    """Write symbols the voice would stumble on as words, and drop emoji."""
    for symbol, words in SPOKEN_REPLACEMENTS:
        text = text.replace(symbol, words)
    text = EMOJI.sub("", text)
    return re.sub(r"\s+", " ", text).replace(" ,", ",").replace(" .", ".").strip()


def _parse_script(data: dict, ep: Episode) -> VideoScript:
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
            spoken=speakable(str(raw.get("spoken", ""))),
            title=str(raw.get("title", "")).strip(),
            items=[str(x).strip() for x in items if str(x).strip()] if isinstance(items, list) else [],
            value=str(raw.get("value", "") or "").strip(),
            label=str(raw.get("label", "") or "").strip(),
        ))
    # The episode badge and the series chip are set by code, never by the model.
    if scenes:
        scenes[0].chip = ep.label.upper()
        for scene in scenes[1:]:
            scene.chip = ep.chip if scene.kind in {"concept", "steps", "list"} else ""
            if scene.kind == "calc":  # symbols stay on screen; the voice says them in words
                scene.items = [re.sub(r"^\s*[*xX]\s", "× ", re.sub(r"^\s*/\s", "÷ ", it)) for it in scene.items]
    return VideoScript(
        topic_id=ep.topic_id, title=f"{ep.series_name} — {ep.label} : {ep.title}", scenes=scenes,
        caption=str(data.get("caption", "")).strip(), source_name=ep.series_name, source_url="",
        series_name=ep.series_name, episode_label=ep.label,
    )


def _digits(text: str) -> set[str]:
    """Numbers in a text, with "5 000" and "5000" or "2,5" and "2.5" treated alike."""
    joined = re.sub(r"(?<=\d)[\s\u202f\u00a0](?=\d{3}\b)", "", text)
    return {n.replace(",", ".") for n in re.findall(r"\d+(?:[.,]\d+)?", joined)}


def _fmt(x: float) -> str:
    return (f"{x:.2f}".rstrip("0").rstrip(".")) if abs(x - round(x)) > 1e-9 else str(int(round(x)))


def _computed(numbers: list[str]) -> set[str]:
    """Results a calculation can reach from its own numbers: 2 000 × 0,10 = 200 is allowed
    even though 200 is not written in the episode content."""
    vals = [float(n) for n in numbers]
    out: set[str] = set()
    for a in vals:
        if 0 < a < 1:
            out.add(_fmt(a * 100))  # 0,10 written as 10 %
        for b in vals:
            for r in (a * b, a + b, a - b, a / b if b else None, a * b / 100):
                if r is not None and r >= 0:
                    out.add(_fmt(r))
    return out


def validate(script: VideoScript, reference: str) -> list[str]:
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
        if scene.kind == "calc":
            if not 2 <= len(scene.items) <= 4:
                problems.append(f"scène {i} : un calcul a 2 à 4 lignes")
            elif not scene.items[-1].lstrip().startswith("="):
                problems.append(f"scène {i} : la dernière ligne du calcul commence par « = »")
            # Numbers must come from the episode content, or be computed from it on the
            # previous lines. The voice may say them in words: the lines then appear on a
            # steady rhythm instead of on the word, so that is not a reason to reject.
            known = {_fmt(float(d)) for d in _digits(reference)}
            seen: list[str] = []
            for line in scene.items:
                for d in _digits(line):
                    n = _fmt(float(d))
                    if n not in known and n not in _computed(seen):
                        problems.append(f"scène {i} : le chiffre {d} n'est pas dans le contenu de l'épisode")
                    seen.append(n)
        if scene.kind == "stat":
            digits = re.findall(r"\d+(?:[.,]\d+)?", scene.value)
            if not digits:
                problems.append(f"scène {i} : value doit contenir un chiffre")
            for d in digits:
                if d not in reference and d.replace(",", ".") not in reference and d.replace(".", ",") not in reference:
                    problems.append(f"scène {i} : le chiffre {d} n'est pas dans le contenu de l'épisode")
        if re.search(r"[\u2190-\u2BFF\U0001F000-\U0001FAFF\uFE0F\u20E3=÷×]", scene.spoken):
            problems.append(f"scène {i} : pas d'emoji ni de symbole (=, ÷, ×) dans le texte lu, écris-les en mots")
        if FORBIDDEN.search(scene.spoken) or FORBIDDEN.search(scene.title):
            problems.append(f"scène {i} : tutoiement ou appel à s'abonner interdit")
    unknown = {a for a in ACRONYM.findall(script.spoken_text) if a not in ALLOWED_ACRONYMS and a not in reference}
    if unknown:
        problems.append("sigles absents du contenu de l'épisode : " + ", ".join(sorted(unknown)))
    if not script.caption or FORBIDDEN.search(script.caption) or "#" in script.caption:
        problems.append("légende absente, avec hashtags, tutoiement ou appel à s'abonner")
    return problems


def build_caption(ep: Episode, summary: str) -> str:
    lines = [f"📚 {ep.series_name} — {ep.label}", f"{ep.title}", "", summary.strip()]
    if ep.next_title:
        lines += ["", f"➡️ Prochain épisode : {ep.next_title}"]
    lines += ["", " ".join(ep.hashtags)]
    return "\n".join(lines)


def record_mistakes(problems: list[str]) -> None:
    try:
        from arm.learning import record_mistakes as _record
        _record(problems)
    except Exception:  # noqa: BLE001 - learning must never block an episode
        pass


def write_episode(ep: Episode, chat=groq_chat, attempts: int = 3, feedback: str = "") -> VideoScript:
    reference = ep.outline_text()
    problems: list[str] = []
    for _ in range(attempts):
        data = _json(chat(_writer_messages(ep, problems, feedback), max_tokens=7000, reasoning="medium"))
        try:
            script = _parse_script(data, ep)
        except ScriptRejected as exc:
            problems = [str(exc)]
            continue
        problems = validate(script, reference)
        if problems:
            record_mistakes(problems)
            continue
        verdict = _json(chat(_checker_messages(ep, script), max_tokens=3000, reasoning="medium"))
        if verdict.get("ok") is True and not verdict.get("problemes"):
            script.caption = build_caption(ep, script.caption)
            return script
        problems = [str(p) for p in verdict.get("problemes") or ["la relecture a refusé le script"]]
        record_mistakes(problems)
    raise ScriptRejected("script rejected after rewrites: " + "; ".join(problems))
