"""Portable, built-in theme values; custom input is declarative, not code."""

import re
from dataclasses import dataclass, replace
from types import MappingProxyType

THEME_CHOICES = (
    ("studio", "Studio"),
    ("minimal", "Minimal"),
    ("editorial", "Editorial"),
    ("dark", "Dark"),
)
_COLOR = re.compile(r"#[a-fA-F0-9]{6}\Z", re.ASCII)
_PREFIX = re.compile(r"\[\s*(?:стиль|style)\s*:", re.IGNORECASE)
_SUFFIX = re.compile(r"\[\s*(?:стиль|style)\s*:\s*([^\[\]]*)\]\s*\Z", re.IGNORECASE)
_FONTS = MappingProxyType({
    "sans": "system-ui,sans-serif",
    "serif": "Georgia,'Times New Roman',serif",
    "mono": "ui-monospace,Consolas,monospace",
})
# Radii, type scale and spacing are fixed presets, never user-provided CSS.
_LAYOUT = MappingProxyType({
    "studio": ("1.4rem", "1rem", "clamp(2rem,7vw,5rem)", "-.035em", "17rem"),
    "minimal": (".35rem", ".3rem", "clamp(1.7rem,6vw,4rem)", "-.045em", "16rem"),
    "editorial": ("0", "0", "clamp(2.4rem,9vw,6.6rem)", "-.055em", "20rem"),
    "dark": ("2rem", "1.25rem", "clamp(2.4rem,8vw,5.8rem)", "-.05em", "17rem"),
})


@dataclass(frozen=True)
class Theme:
    name: str
    paper: str
    ink: str
    hero: str
    on_hero: str
    link: str
    card: str
    font: str
    layout: str
    scheme: str = "light"


_THEMES = MappingProxyType({
    "studio": Theme("studio", "#f4f4eb", "#172e2b", "#12463d", "#ffffff", "#12463d", "#ffffff", "sans", "studio"),
    "minimal": Theme("minimal", "#f5f5f5", "#181818", "#151515", "#ffffff", "#252525", "#ffffff", "sans", "minimal"),
    "editorial": Theme("editorial", "#faf1df", "#2d2119", "#6e3029", "#ffffff", "#6e3029", "#fffaf1", "serif", "editorial"),
    "dark": Theme("dark", "#121327", "#f5f3ff", "#aa9cff", "#161229", "#bcb2ff", "#22243c", "sans", "dark", "dark"),
})
DEFAULT_THEME = _THEMES["studio"]
_ALIASES = {
    "студия": "studio", "минимал": "minimal", "минимализм": "minimal",
    "редакционный": "editorial", "журнал": "editorial",
    "тёмный": "dark", "темный": "dark", "журнальный": "editorial",
    "минималистичный": "minimal", "студийный": "studio",
}


def _luminance(color):
    channels = [int(color[n:n + 2], 16) / 255 for n in (1, 3, 5)]
    linear = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in channels]
    return sum(a * b for a, b in zip(linear, (.2126, .7152, .0722)))


def contrast(foreground, background):
    low, high = sorted((_luminance(foreground), _luminance(background)))
    return (high + .05) / (low + .05)


def _custom(value):
    pieces = [piece.strip() for piece in value.split(";")]
    if len(pieces) > 2:
        raise ValueError("Укажи цвет #RRGGBB и, если нужно, шрифт sans, serif или mono.")
    palette = pieces[0].removeprefix("цвет=").removeprefix("color=").strip()
    if not _COLOR.fullmatch(palette):
        raise ValueError("Неизвестный стиль. Доступны studio, minimal, editorial, dark или цвет #RRGGBB.")
    font = DEFAULT_THEME.font
    if len(pieces) == 2:
        field, sep, requested = pieces[1].partition("=")
        requested = requested.strip()
        if not sep or field.strip() not in {"font", "шрифт"} or requested not in _FONTS:
            raise ValueError("Шрифт должен быть sans, serif или mono.")
        font = requested
    on_hero = max(("#000000", "#ffffff"), key=lambda fg: contrast(fg, palette))
    link = palette if contrast(palette, DEFAULT_THEME.paper) >= 4.5 else DEFAULT_THEME.link
    return replace(DEFAULT_THEME, name="custom", hero=palette.lower(),
                   on_hero=on_hero, link=link.lower(), font=font)


def resolve_theme(prompt):
    """Return content without a trailing option and the vetted theme."""
    if not isinstance(prompt, str):
        raise ValueError("Описание сайта должно быть текстом.")
    options = list(_PREFIX.finditer(prompt))
    if not options:
        return prompt.strip(), DEFAULT_THEME
    match = _SUFFIX.search(prompt)
    if len(options) != 1 or match is None or match.start() != options[0].start():
        raise ValueError("В конце запроса укажи один стиль, например [стиль: studio].")
    clean = prompt[:match.start()].strip()
    if not clean:
        raise ValueError("Сначала напиши, какой сайт нужен, затем укажи стиль.")
    value = match[1].strip().casefold()
    theme = _THEMES.get(_ALIASES.get(value, value))
    return clean, theme if theme is not None else _custom(value)


def theme_css(theme):
    """Serialize strictly validated CSS variables; never interpolate raw strings."""
    if not isinstance(theme, Theme):
        raise ValueError("Неверный стиль.")
    colors = (theme.ink, theme.link, theme.paper, theme.hero, theme.on_hero, theme.card)
    if not all(isinstance(v, str) and _COLOR.fullmatch(v) for v in colors):
        raise ValueError("Неверный цвет.")
    if (theme.font not in _FONTS or theme.layout not in _LAYOUT
            or theme.scheme not in {"light", "dark"}):
        raise ValueError("Неверный шрифт или оформление.")
    for foreground, background in ((theme.ink, theme.paper), (theme.ink, theme.card),
                                   (theme.on_hero, theme.hero), (theme.link, theme.paper)):
        if contrast(foreground, background) < 4.5:
            raise ValueError("Недостаточная контрастность.")
    h_rad, c_rad, h_pad, tracking, column = _LAYOUT[theme.layout]
    return (
        f":root{{color-scheme:{theme.scheme};--ink:{theme.ink};--green:{theme.link};"
        f"--paper:{theme.paper};--hero:{theme.hero};--on-hero:{theme.on_hero};"
        f"--card:{theme.card};--font:{_FONTS[theme.font]};--hero-radius:{h_rad};"
        f"--card-radius:{c_rad};--hero-pad:{h_pad};--headline-tracking:{tracking};"
        f"--column-min:{column}}}"
    )
