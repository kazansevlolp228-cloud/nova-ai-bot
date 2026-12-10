"""Explicit brief choices take priority over a suggested visual structure."""
from dataclasses import dataclass
import re

LAYOUTS = frozenset({"split", "gallery", "menu", "editorial", "timeline"})
THREE = r"(?:3\s*[-–]?\s*[dд]|тр[её]хмер\w*|объ[её]мн\w+\s+(?:сцен\w*|анимаци\w*|куб\w*|сфер\w*))"
EFFECT_OFF = re.compile(r"(?:\bбез\s+(?:любой\s+|всякой\s+)?(?:" + THREE + r"|анимаци\w*)|\bне\s+(?:добавляй|делай|нужн\w*)\s+(?:" + THREE + r"|анимаци\w*))",re.I)
LAYOUT_PATTERNS = [
    ("gallery", r"(?:галере\w*|работы|кейсы).{0,26}(?:сразу|сверху|перв\w*\s+экран\w*)|(?:сначала|перв\w*\s+экран\w*).{0,28}(?:галере\w*|работы|кейсы)|галере[яю]\s+в\s+центре"),
    ("menu", r"(?:меню|каталог|цен\w*).{0,24}(?:перв\w*\s+экран\w*|сразу|сверху)|(?:сначала|перв\w*\s+экран\w*).{0,28}(?:меню|каталог|цены)"),
    ("timeline", r"таймлайн|хронологи\w*|вертикальн\w*\s+лент\w*|по\s+этапам"),
    ("editorial", r"только\s+текст|типографик\w*\s+на\s+перв\w*|одна\s+колонка|одноколоноч\w*|без\s+(?:картинок|изображений|иллюстраций)"),
    ("split", r"две\s+колонки|экран\s+пополам|текст\s+слева.{0,30}справа"),
]

@dataclass(frozen=True)
class Design:
    layout: str
    scene: str | None
    navigation: bool
    scene_left: bool
    layout_explicit: bool


def from_brief(brief: str, suggested=None) -> Design:
    clean = re.sub(r"\s+", " ", brief[:4000].lower())
    explicit = next((name for name, pattern in LAYOUT_PATTERNS if re.search(pattern, clean)), None)
    if explicit:
        layout = explicit
    elif isinstance(suggested, str) and suggested in LAYOUTS:
        layout = suggested
    elif re.search(r"портфолио|фотограф\w*|галере\w*", clean):
        layout = "gallery"
    elif re.search(r"кофейн|кафе|ресторан|меню\s*:", clean):
        layout = "menu"
    elif re.search(r"резюме|истори[яю]|хронологи", clean):
        layout = "timeline"
    else:
        layout = "split"
    scene = None
    # A name such as «3D Lab» does not request an animated object.
    instructions = re.sub(r'[«"][^»"]{1,110}[»"]', "", clean)
    effect = re.search(
        r"(?:\b(?:добавь|добавить|нужн\w*|используй|покажи|сделай|поставь|хочу)"
        r".{0,26}" + THREE + r"|" + THREE + r"[\s-]*(?:анимац\w*|сцен\w*|эффект\w*|объект\w*|"
        r"куб\w*|сфер\w*|шар\w*|орбит\w*)|(?:с\s+)" + THREE + r")",
        instructions,
    )
    if effect and not EFFECT_OFF.search(instructions):
        scene = ("cube" if re.search(r"куб\w*", clean) else
                 "sphere" if re.search(r"сфер\w*|\bшар\w*", clean) else "orbit")
    nav = not re.search(r"\bбез\s+(?:(?:верхн\w*|навигационн\w*)\s+)?(?:меню|навигаци\w*|шапки)\b|\bубери\s+(?:меню|навигаци\w*)", clean)
    scene_left = bool(re.search(r"(?:куб\w*|сфер\w*|сцен\w*|3[dд]).{0,12}слева|слева.{0,12}(?:куб\w*|сфер\w*|сцен\w*|3[dд])", clean))
    return Design(layout, scene, nav, scene_left, bool(explicit))
