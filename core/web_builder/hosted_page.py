"""Generate site content once; render portable HTML/CSS without model-written code."""

import json
from html import escape
from pathlib import Path

from core.web_builder.themes import DEFAULT_THEME, theme_css
from core.web_builder.prompt_design import from_brief
from core.web_builder.scene3d import SCENE_CSS, scene_markup

SYSTEM = (
    "Ты арт-директор. Промпт пользователя определяет состав, порядок разделов, "
    "первый экран, ограничения, тон и тексты сайта. Не заменяй эти указания стандартной структурой. "
    "Верни только JSON: title (до 100 знаков), tagline (до 350), layout (split, gallery, menu, "
    "editorial или timeline), sections — от 2 до 5 объектов heading (до 90), body (до 850). "
    "Расположи разделы в запрошенном порядке. Для gallery первым идёт галерея или работы, "
    "для menu — меню или каталог, для timeline — этапы. Пропускай явно запрещённые разделы. "
    "Не добавляй фиктивные контакты, отзывы, цены, изображения или обещания. "
    "Никакого HTML, CSS, JS или Markdown; только данные на языке запроса."
)

CSS = """
*{box-sizing:border-box}html{scroll-behavior:smooth;scroll-padding-top:1rem}
body{margin:0;background:var(--paper);color:var(--ink);font:16px/1.6 var(--font);overflow-wrap:anywhere}
header,main,footer{width:min(92%,75rem);margin-inline:auto}
.top,.foot{display:flex;justify-content:space-between;align-items:center;gap:1rem;flex-wrap:wrap}
.top{padding:1.35rem 0}.brand{font-weight:750;letter-spacing:-.03em}.top nav{display:flex;gap:.45rem 1.2rem;flex-wrap:wrap}
nav a,.foot a{color:var(--green);text-underline-offset:.2em}
.hero{position:relative;isolation:isolate;overflow:hidden;display:grid;grid-template-columns:1.18fr .82fr;
align-items:center;min-height:clamp(22rem,49vw,39rem);padding:var(--hero-pad);border-radius:var(--hero-radius);
background:var(--hero);color:var(--on-hero)}
.kicker{margin:0 0 1.4rem;letter-spacing:.14em;font:600 .76rem/1.3 system-ui,sans-serif;text-transform:uppercase}
h1{font-size:clamp(2.7rem,8vw,7.3rem);line-height:.96;letter-spacing:var(--headline-tracking);margin:0 0 .30em}
.hero p:not(.kicker){max-width:39ch;margin:0;font-size:clamp(1rem,2.1vw,1.3rem)}
.hero-cta{display:inline-flex;margin-top:1.6rem;gap:.9rem;align-items:center;color:inherit;
border:1px solid currentColor;border-radius:100px;padding:.65rem 1rem;text-decoration:none}
.hero-cta:hover{background:var(--on-hero);color:var(--hero)}
.visual{position:relative;min-height:15rem;aspect-ratio:1;align-self:stretch;overflow:hidden;margin:-1rem;
color:var(--on-hero);opacity:.84}
.orbit{position:absolute;inset:10%;border:1px solid currentColor;border-radius:50%;opacity:.62}
.orbit:nth-child(2){inset:20%}.orbit:nth-child(3){inset:31%}.disc{position:absolute;inset:39%;
background:currentColor;border-radius:48% 52% 62% 38%;transform:rotate(25deg)}
.spark{position:absolute;inset:17% auto auto 69%;font-size:clamp(2rem,4vw,4.2rem);line-height:1}
[data-theme=editorial] .orbit{border-radius:50% 50% 5% 5%;transform:rotate(-18deg)}
[data-theme=editorial] .disc{border-radius:0 80% 0 80%;transform:rotate(5deg)}
[data-theme=minimal] .orbit{border-radius:0;transform:rotate(45deg);opacity:.45}
[data-theme=minimal] .disc{border-radius:0;transform:rotate(45deg)}
[data-theme=dark] .orbit{aspect-ratio:1.3;transform:rotate(-28deg);opacity:.48}
[data-theme=dark] .disc{background:transparent;border:4px solid currentColor;box-shadow:0 0 1.3rem currentColor}
.content{padding:clamp(2.1rem,5vw,4.5rem) 0}.section-title{font-size:clamp(1.7rem,4vw,2.7rem);line-height:1;letter-spacing:-.045em;margin:0 0 1.3rem}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,var(--column-min)),1fr));gap:1rem}
.card{min-width:0;border-radius:var(--card-radius);background:var(--card);padding:clamp(1.1rem,3vw,2rem);
border:1px solid color-mix(in srgb,var(--ink) 16%,transparent)}
.ordinal{display:block;color:var(--green);font:600 .82rem/1 system-ui,sans-serif;margin-bottom:1.1rem}
.card h3{font-size:clamp(1.3rem,2.4vw,1.85rem);line-height:1.12;letter-spacing:-.03em;margin:0 0 .6rem}
.card p{white-space:pre-line;margin:0}.foot{border-top:1px solid;color:var(--ink);padding:1rem 0 2.3rem}
a:focus-visible{outline:2px solid currentColor;outline-offset:3px}
@media(max-width:680px){.hero{grid-template-columns:1fr;min-height:0}.visual{aspect-ratio:1.8;min-height:0;margin:1.35rem 0 -.3rem}.spark{font-size:2rem}}
@media(prefers-reduced-motion:reduce){html{scroll-behavior:auto}}
"""



def _text(value, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError("invalid site field")
    return escape(value.strip())


def render_site(answer, folder, theme=DEFAULT_THEME, *, brief=""):
    data = json.loads(answer)
    if not isinstance(data, dict):
        raise ValueError("invalid site object")
    title = _text(data.get("title"), 120)
    tagline = _text(data.get("tagline"), 450)
    sections = data.get("sections")
    if not isinstance(sections, list) or not 2 <= len(sections) <= 5:
        raise ValueError("invalid site section count")
    design = from_brief(brief, suggested=data.get("layout"))
    # Select a real section for the first screen only when it exists.
    pattern = {"gallery": ("галере", "работ", "проект", "кейс"), "menu": ("меню", "каталог", "товар", "цен")}.get(design.layout)
    lead = next((i for i, part in enumerate(sections)
                 if pattern and isinstance(part, dict) and isinstance(part.get("heading"), str)
                 and any(x in part["heading"].casefold() for x in pattern)), None)
    if lead is not None and (design.layout_explicit or not data.get("layout")):
        sections = [sections[lead], *sections[:lead], *sections[lead + 1:]]
        lead = 0
    nav = lambda content: '<nav aria-label="Разделы">' + content + '</nav>' if design.navigation else ""
    items, links = [], []
    for i, section in enumerate(sections):
        if not isinstance(section, dict):
            raise ValueError("invalid site section")
        heading = _text(section.get("heading"), 110)
        body = _text(section.get("body"), 1100)
        links.append(f'<a href="#section-{i}">{heading}</a>')
        items.append(f'<section class="card" id="section-{i}"><span class="ordinal">{i+1:02d}</span>'
                     f'<h3>{heading}</h3><p>{body}</p></section>')
    scene = scene_markup(design.scene)
    visual = ('<div class="visual scene-anchor">' + scene + '</div>' if scene else "")
    if not visual and design.layout == "split":
        visual = ('<div class="visual" aria-hidden="true"><div class="orbit"></div>'
                  '<div class="orbit"></div><div class="orbit"></div><div class="disc"></div>'
                  '<div class="spark">✦</div></div>')
    heroclass = "hero hero-left" if visual and design.scene_left else "hero"
    if not visual:
        heroclass += " hero-text"
    shown = items[lead] if lead is not None else ""
    remaining = "".join(item for i, item in enumerate(items) if i != lead)
    if design.layout == "gallery":
        lead_block = f'<div class="lead-cards" aria-label="Главный раздел">{shown}</div>' if shown else ""
        hero = f'<section class="{heroclass} gallery-intro"><div><h1>{title}</h1><p>{tagline}</p></div>{visual}{lead_block}</section>'
        block = f'<div class="content gallery-grid">{remaining}</div>'
    elif design.layout == "menu":
        lead_block = f'<div class="menu-board" aria-label="Главный раздел">{shown}</div>' if shown else ""
        hero = f'<section class="{heroclass} menu-intro"><div><h1>{title}</h1><p>{tagline}</p></div>{visual}{lead_block}</section>'
        block = f'<div class="content menu-details">{remaining}</div>'
    elif design.layout == "timeline":
        hero = f'<section class="{heroclass} timeline-intro"><div><h1>{title}</h1><p>{tagline}</p></div>{visual}</section>'
        block = f'<div class="content timeline">{"".join(items)}</div>'
    elif design.layout == "editorial":
        hero = f'<section class="{heroclass} editorial-intro"><div><h1>{title}</h1><p>{tagline}</p></div>{visual}</section>'
        block = f'<div class="content editorial-flow">{"".join(items)}</div>'
    else:
        visual_left, visual_right = (visual, "") if design.scene_left else ("", visual)
        hero = (f'<section class="{heroclass}">{visual_left}<div><h1>{title}</h1><p>{tagline}</p>'
                f'<a class="hero-cta" href="#section-0">Подробнее <span aria-hidden="true">↘</span></a>'
                f'</div>{visual_right}</section>')
        block = f'<div class="content"><div class="cards">{"".join(items)}</div></div>'
    page = f"""<!doctype html>
<html lang="ru" data-theme="{escape(theme.layout)}" data-layout="{design.layout}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title><link rel="stylesheet" href="style.css">
</head><body id="top"><header class="top"><strong class="brand">{title}</strong>{nav("".join(links))}</header>
<main>{hero}{block}</main><footer class="foot"><strong>{title}</strong><a href="#top">Наверх ↑</a></footer></body></html>"""
    folder = Path(folder)
    (folder / "index.html").write_text(page, encoding="utf-8")
    (folder / "style.css").write_text(theme_css(theme) + "\n" + CSS + "\n" + LAYOUT_CSS + (SCENE_CSS if scene else ""), encoding="utf-8")
    return folder

LAYOUT_CSS = """
.hero-text{grid-template-columns:1fr}
.hero h1{overflow-wrap:anywhere}
.hero-left:not(.hero-text){grid-template-columns:.82fr 1.18fr}
.hero-left:not(.hero-text) .scene-anchor{order:-1}
.scene-anchor{display:grid;place-items:center;min-height:0;margin:0}
.gallery-intro{background:transparent;color:var(--ink);border-radius:0;min-height:0;padding:clamp(2rem,7vw,5rem) 0}
.lead-cards,.menu-board{grid-column:1/-1;margin-top:1.6rem}
.gallery-intro h1{font-size:clamp(3.1rem,10vw,8rem);max-width:12ch}
.lead-cards>.card{background:var(--hero);color:var(--on-hero);padding:clamp(1.6rem,6vw,4rem)}
.lead-cards>.card .ordinal,.menu-board>.card .ordinal{color:inherit}
.gallery-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,19rem),1fr));gap:1rem}
.menu-intro{min-height:0;padding-block:clamp(1.4rem,4vw,3rem)}
.menu-intro h1{font-size:clamp(2.3rem,7vw,5.6rem)}
.menu-board{color:var(--ink);background:var(--card);border-radius:var(--card-radius);overflow:hidden}
.menu-board>.card{border:0;border-radius:0;padding:clamp(1.2rem,4vw,3rem)}
.menu-board>.card p{font-size:clamp(1.08rem,2.4vw,1.58rem);line-height:1.75}
.menu-details{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,15rem),1fr));gap:1rem}
.timeline-intro,.editorial-intro{min-height:0;background:transparent;color:var(--ink);border-radius:0;padding-inline:0;border-bottom:1px solid var(--ink)}
.timeline{max-width:46rem;display:grid;gap:1.35rem}
.timeline .card{border:0;border-inline-start:2px solid var(--green);border-radius:0;padding-inline:clamp(1.4rem,4vw,3rem);background:transparent}
.editorial-flow{max-width:46rem}
.editorial-flow .card{border:0;border-bottom:1px solid var(--ink);border-radius:0;padding-inline:0;background:transparent}
.editorial-flow .ordinal{display:none}
@media(max-width:680px){.hero-left:not(.hero-text){grid-template-columns:1fr}.hero-left:not(.hero-text) .scene-anchor{order:initial}.scene-anchor{aspect-ratio:1.7}.gallery-intro .scene-anchor,.menu-intro .scene-anchor{order:2}.lead-cards,.menu-board{margin-top:1.15rem}}
"""
