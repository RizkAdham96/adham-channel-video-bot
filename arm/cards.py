"""Still images in the brand charter: the Reel cover and the carousel slides.

The cover (1080x1920) keeps everything inside the centre 1080x1440, the part
the profile grid shows, so the grid reads like a course catalogue:
series, episode number, title. The carousel (1080x1350) retells the episode
slide by slide, without any voice, for free.
"""

from __future__ import annotations

import html
import re
from pathlib import Path

from arm.series import Episode
from arm.writer import VideoScript

CSS = """
:root { --encre:#111111; --turquoise:#00A7C8; --glace:#E8F9FC; --blanc:#FFFFFF; --gris:#5B6670; }
* { box-sizing:border-box; margin:0; padding:0; }
body { font-family:"Montserrat","Inter","DejaVu Sans",sans-serif; color:var(--encre); background:var(--blanc); position:relative; overflow:hidden; }
.blob { position:absolute; border-radius:50%; background:var(--glace); }
.brand { position:absolute; left:80px; display:flex; align-items:center; gap:22px; }
.logo { width:84px; height:84px; border-radius:24px; background:var(--turquoise); color:#fff; font-weight:800; font-size:36px; display:flex; align-items:center; justify-content:center; }
.brand b { display:block; font-size:34px; font-weight:800; }
.brand span { display:block; font-size:25px; color:var(--gris); font-weight:500; margin-top:2px; }
.chip { display:inline-block; background:var(--turquoise); color:#fff; font-weight:800; font-size:30px; letter-spacing:3px; padding:14px 30px; border-radius:999px; }
.hl { color:var(--turquoise); }
.title { font-weight:800; letter-spacing:-2px; line-height:1.05; }
.card { background:var(--glace); border-radius:36px; padding:48px 52px; }
.item { display:flex; gap:26px; align-items:center; background:var(--glace); border-radius:28px; padding:26px 32px; font-weight:700; font-size:42px; line-height:1.15; margin-top:20px; }
.badge { flex:0 0 68px; height:68px; border-radius:50%; background:var(--turquoise); color:#fff; font-weight:800; font-size:36px; display:flex; align-items:center; justify-content:center; }
.wrap { position:absolute; left:80px; right:80px; top:190px; bottom:130px; display:flex; flex-direction:column; justify-content:center; }
.body { font-size:42px; line-height:1.35; color:#2A3238; font-weight:500; }
.foot { position:absolute; left:80px; right:80px; bottom:60px; display:flex; justify-content:space-between; align-items:center; font-weight:700; font-size:28px; color:var(--gris); }
.dots { display:flex; gap:10px; } .dots i { width:14px; height:14px; border-radius:50%; background:#C9E9F0; } .dots i.on { background:var(--turquoise); width:38px; border-radius:7px; }
"""


def _nb(text: str) -> str:
    """Keep French punctuation and units on the same line as the word before."""
    return re.sub(r" ([€:;!?%»])", "\u00a0\\1", text or "")


def _hl(text: str) -> str:
    """Escape, then colour the *starred* words."""
    parts = re.split(r"(\*[^*]+\*)", _nb(text))
    return "".join(f'<span class="hl">{html.escape(p[1:-1])}</span>' if p.startswith("*") and p.endswith("*") else html.escape(p) for p in parts)


def _brand(top: int, series: str) -> str:
    return (f'<div class="brand" style="top:{top}px"><div class="logo">AR</div>'
            f'<div><b>Adham Rizk Marketing</b><span>{html.escape(series)}</span></div></div>')


def cover_html(ep: Episode) -> str:
    return f"""<html><head><style>{CSS}</style></head><body style="width:1080px;height:1920px;background:var(--glace)">
<div class="blob" style="width:820px;height:820px;right:-300px;top:300px;background:#D3F3F9"></div>
<div class="blob" style="width:520px;height:520px;left:-220px;top:1280px;background:#D3F3F9"></div>
{_brand(300, ep.series_name)}
<div style="position:absolute;left:80px;right:80px;top:520px">
  <span class="chip">{html.escape(ep.chip)}</span>
  <div style="font-weight:800;font-size:250px;white-space:nowrap;line-height:1;color:var(--turquoise);letter-spacing:-8px;margin-top:36px">ÉP. {ep.number}</div>
  <div class="title" style="font-size:86px;margin-top:30px">{_hl(ep.title)}</div>
</div>
<div style="position:absolute;left:80px;top:1500px;font-weight:700;font-size:32px;color:var(--gris)">{ep.number}/{ep.total} · formation gratuite</div>
</body></html>"""


def _short(text: str, max_words: int = 34) -> str:
    sentences = re.split(r"(?<=[.!?])\s+", text.strip())
    out: list[str] = []
    for s in sentences:
        if len(" ".join(out + [s]).split()) > max_words and out:
            break
        out.append(s)
    return " ".join(out)


def slide_htmls(ep: Episode, script: VideoScript) -> list[str]:
    scenes = script.scenes
    total = max(len(scenes), 2)  # first slide replaces the hook; last slide is the question

    def frame(i: int, inner: str) -> str:
        dots = "".join(f'<i class="{"on" if j == i else ""}"></i>' for j in range(total))
        swipe = "Glissez →" if i < total - 1 else ""
        return (f'<html><head><style>{CSS}</style></head><body style="width:1080px;height:1350px">'
                f'<div class="blob" style="width:620px;height:620px;right:-260px;top:-160px"></div>'
                f'{_brand(64, ep.series_name)}{inner}'
                f'<div class="foot"><div class="dots">{dots}</div><div>{swipe}</div></div></body></html>')

    pages = [frame(0, f"""<div class="wrap"><div><span class="chip">{html.escape(ep.chip)} · ÉP. {ep.number}/{ep.total}</span>
  <div class="title" style="font-size:96px;margin-top:40px">{_hl(ep.title)}</div>
  <div class="body" style="margin-top:44px">{html.escape(_nb(ep.goal))}</div></div></div>""")]
    for i, scene in enumerate(scenes[1:-1], start=1):
        block = ""
        if scene.kind == "stat" and scene.value:
            block = (f'<div class="card" style="margin-top:34px"><div style="font-weight:800;font-size:170px;color:var(--turquoise);'
                     f'line-height:1;letter-spacing:-5px">{html.escape(scene.value)}</div>'
                     f'<div style="font-weight:700;font-size:44px;margin-top:18px">{html.escape(scene.label)}</div></div>')
        elif scene.kind == "calc" and scene.items:
            rows = []
            for line in scene.items:
                op, rest = (line[0], line[1:].strip()) if line[:1] in "+−-×÷=" else ("", line)
                res = op == "="
                rows.append(f'<div style="display:flex;gap:22px;align-items:baseline;font-weight:800;'
                            f'font-size:{88 if res else 64}px;padding:10px 0;{"border-top:5px solid var(--encre);margin-top:10px;padding-top:22px;" if res else ""}">'
                            f'<span style="width:60px;text-align:center;color:var(--turquoise)">{html.escape(op)}</span>'
                            f'<span style="{"color:var(--turquoise)" if res else ""}">{html.escape(_nb(rest))}</span></div>')
            block = f'<div class="card" style="margin-top:34px">{"".join(rows)}</div>'
        elif scene.items:
            block = "".join(f'<div class="item"><div class="badge">{n}</div><div>{html.escape(it)}</div></div>'
                            for n, it in enumerate(scene.items, 1))
        pages.append(frame(i, f"""<div class="wrap">
  <div class="title" style="font-size:78px">{_hl(scene.title)}</div>{block}
  <div class="body" style="margin-top:40px">{html.escape(_nb(_short(scene.spoken)))}</div></div>"""))
    end = scenes[-1] if scenes else None
    nxt = f'<div class="card" style="margin-top:40px"><div style="font-size:30px;font-weight:700;color:var(--gris)">PROCHAIN ÉPISODE</div><div class="title" style="font-size:52px;margin-top:12px">{html.escape(ep.next_title)}</div></div>' if ep.next_title else ""
    pages.append(frame(total - 1, f"""<div class="wrap">
  <div style="width:150px;height:150px;border-radius:50%;background:var(--turquoise);color:#fff;font-weight:800;font-size:100px;display:flex;align-items:center;justify-content:center">?</div>
  <div class="title" style="font-size:66px;margin-top:34px">{_hl(end.title if end else '')}</div>
  <div class="body" style="margin-top:24px">Répondez en commentaire, je lis tout.</div>{nxt}</div>"""))
    return pages


def render_pages(pages: list[str], size: tuple[int, int], out_dir: Path, stem: str) -> list[Path]:
    from playwright.sync_api import sync_playwright

    out_dir.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": size[0], "height": size[1]})
        for i, markup in enumerate(pages):
            page.set_content(markup)
            page.evaluate("document.fonts.ready")
            path = out_dir / (f"{stem}-{i + 1:02d}.jpg" if len(pages) > 1 else f"{stem}.jpg")
            page.screenshot(path=str(path), type="jpeg", quality=92)
            paths.append(path)
        browser.close()
    return paths


def render_cover(ep: Episode, out_dir: Path) -> Path:
    return render_pages([cover_html(ep)], (1080, 1920), out_dir, f"cover-{ep.topic_id}")[0]


def render_carousel(ep: Episode, script: VideoScript, out_dir: Path) -> list[Path]:
    return render_pages(slide_htmls(ep, script), (1080, 1350), out_dir, f"carousel-{ep.topic_id}")


def carousel_caption(ep: Episode, script: VideoScript) -> str:
    base = script.caption.split("\n\n#")[0].split("\n\n" + " ".join(ep.hashtags))[0]
    lines = [base, "", "🎬 La version vidéo de cet épisode est sur le profil.", "", " ".join(ep.hashtags)]
    return "\n".join(lines).replace("📚 ", "📚 (carrousel) ", 1)
