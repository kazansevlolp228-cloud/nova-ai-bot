"""Create a visual design concept image before asking to generate the website."""

import re
from html import unescape
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageFilter

SITE_COMMAND = re.compile(
    r"^(?:пожалуйста[, ]+)?(?:создай|сделай|сгенерируй|собери|разработай|напиши|сверстай)"
    r"\s+(?:(?:мне|нам|простой|новый|современный|адаптивный|красивый|премиальный)\s+)*"
    r"(?:веб[- ]?сайт|сайт|лендинг|интернет[- ]магазин|портфолио)\b", re.I
)

CANVAS = (1080, 1350)
PALETTES = {
    "Кофейня": {"bg": "#F4EEE5", "ink": "#2D211B", "accent": "#A96845", "hero": "#2C1C16", "soft": "#E7D7C8"},
    "Интернет-магазин": {"bg": "#F5F5F8", "ink": "#171821", "accent": "#7357F6", "hero": "#1B1B26", "soft": "#E7E4FB"},
    "Корпоративный сайт": {"bg": "#F4F7FA", "ink": "#17233D", "accent": "#3B78D8", "hero": "#15243E", "soft": "#DFE9F7"},
    "Блог или медиа": {"bg": "#F8F5F0", "ink": "#252321", "accent": "#C66E45", "hero": "#29221F", "soft": "#F0E2D6"},
    "Лендинг": {"bg": "#F5F5F6", "ink": "#1D1D22", "accent": "#7658E8", "hero": "#201E2A", "soft": "#E8E3F8"},
    "Портфолио": {"bg": "#F5F5F0", "ink": "#20211D", "accent": "#78933D", "hero": "#20231D", "soft": "#E7EBD9"},
}
SECTIONS = {
    "Кофейня": ("Меню", "Атмосфера", "Часы и адрес"),
    "Интернет-магазин": ("Каталог", "Преимущества", "Доставка"),
    "Корпоративный сайт": ("Услуги", "О компании", "Контакты"),
    "Блог или медиа": ("Публикации", "Темы", "Об авторе"),
    "Портфолио": ("Избранные работы", "Обо мне", "Контакты"),
    "Лендинг": ("Предложение", "Преимущества", "Следующий шаг"),
}


def _font(size, bold=False):
    candidates = (
        [
            Path(r"C:\Windows\Fonts\arialbd.ttf"),
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
            Path("/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf"),
        ]
        if bold else [
            Path(r"C:\Windows\Fonts\arial.ttf"),
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
            Path("/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf"),
        ]
    )
    for path in candidates:
        if path.is_file():
            try:
                return ImageFont.truetype(str(path), size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _wrap(draw, text, font, max_width, max_lines=3):
    words = " ".join(str(text).split()).split(" ")
    lines, line = [], ""
    for word in words:
        candidate = f"{line} {word}".strip()
        try:
            width = draw.textbbox((0, 0), candidate, font=font)[2]
        except (UnicodeEncodeError, AttributeError):
            width = len(candidate) * max(7, getattr(font, "size", 14) // 2)
        if width <= max_width or not line:
            line = candidate
        else:
            lines.append(line)
            line = word
            if len(lines) >= max_lines - 1:
                break
    if line and len(lines) < max_lines:
        lines.append(line)
    return lines


def _text(draw, xy, text, font, fill, max_width=None, max_lines=3, gap=8):
    x, y = xy
    lines = _wrap(draw, text, font, max_width, max_lines) if max_width else [text]
    for line in lines:
        try:
            draw.text((x, y), line, font=font, fill=fill)
            height = draw.textbbox((x, y), line, font=font)[3] - y
        except (UnicodeEncodeError, AttributeError):
            fallback = "NOVA WEBSITE CONCEPT" if any(ord(char) > 127 for char in line) else line
            draw.text((x, y), fallback, font=font, fill=fill)
            height = getattr(font, "size", 14)
        y += height + gap
    return y


def _site_name(prompt, site_type):
    match = re.search(r'[«"]([^»"\n]{1,90})[»"]', prompt)
    if match:
        return unescape(match.group(1).strip())
    subject = SITE_COMMAND.sub("", prompt).strip(" .,:—-\n")
    subject = re.split(r"\b(?:меню|часы работы|адрес|услуги|каталог)\s*:", subject, maxsplit=1, flags=re.I)[0]
    return (subject[:72] or site_type).strip()


def _design_notes(prompt, site_type):
    known_items = (
        "эспрессо", "флэт уайт", "фильтр", "капучино", "латте", "американо", "чай", "матча", "какао", "лимонад"
    )
    found = [item.title() for item in known_items if re.search(r"\b" + re.escape(item) + r"\b", prompt, re.I)]
    if site_type == "Кофейня" and found:
        return "Меню: " + " · ".join(found[:4])
    match = re.search(r"(?:услуги|категории|разделы)\s*[:—-]\s*([^.;\n]{1,130})", prompt, re.I)
    return match.group(1).strip() if match else "Концепция и разделы собраны из твоего описания"


def render_design_preview(prompt, site_type):
    """Return a PNG mockup image for Telegram; this is a concept, not the site."""
    palette = PALETTES.get(site_type, PALETTES["Лендинг"])
    image = Image.new("RGB", CANVAS, palette["bg"])
    draw = ImageDraw.Draw(image)
    width, height = CANVAS
    margin = 72
    title = _site_name(prompt, site_type)
    sections = SECTIONS.get(site_type, ("О проекте", "Основные разделы", "Контакты"))

    # Header
    draw.text((margin, 46), "NOVA", font=_font(28, True), fill=palette["ink"])
    draw.text((margin + 112, 54), "DESIGN PREVIEW", font=_font(15, True), fill=palette["accent"])
    draw.rounded_rectangle((width - 264, 42, width - margin, 96), radius=27, fill="#FFFFFF")
    draw.text((width - 224, 59), "КОНЦЕПТ · 01", font=_font(16, True), fill=palette["ink"])

    # Hero with subtle depth and decorative artwork
    hero = (margin, 130, width - margin, 730)
    shadow = Image.new("RGBA", CANVAS, (0, 0, 0, 0))
    shadow_draw = ImageDraw.Draw(shadow)
    shadow_draw.rounded_rectangle((hero[0], hero[1] + 14, hero[2], hero[3] + 14), radius=38, fill=(20, 15, 10, 36))
    image = Image.alpha_composite(image.convert("RGBA"), shadow.filter(ImageFilter.GaussianBlur(18))).convert("RGB")
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle(hero, radius=38, fill=palette["hero"])

    # Editorial art made from shapes so the preview works without remote images.
    art_center = (width - 290, 420)
    draw.ellipse((art_center[0] - 190, art_center[1] - 190, art_center[0] + 190, art_center[1] + 190), fill=palette["accent"])
    draw.ellipse((art_center[0] - 126, art_center[1] - 126, art_center[0] + 126, art_center[1] + 126), fill=palette["soft"])
    draw.ellipse((art_center[0] - 64, art_center[1] - 64, art_center[0] + 64, art_center[1] + 64), fill=palette["hero"])
    draw.ellipse((art_center[0] + 74, art_center[1] - 190, art_center[0] + 112, art_center[1] - 152), fill="#FFFFFF")

    text_x, text_y = margin + 54, 194
    draw.text((text_x, text_y), site_type.upper(), font=_font(17, True), fill=palette["soft"])
    title_font = _font(67, True)
    text_y = _text(draw, (text_x, text_y + 58), title, title_font, "#FFFFFF", max_width=520, max_lines=3, gap=2)
    note = _design_notes(prompt, site_type)
    _text(draw, (text_x, text_y + 24), note, _font(23), "#F3EAE3", max_width=510, max_lines=2, gap=7)
    draw.rounded_rectangle((text_x, 604, text_x + 226, 664), radius=30, fill=palette["accent"])
    draw.text((text_x + 27, 621), "Открыть концепцию", font=_font(17, True), fill="#FFFFFF")

    # Section previews
    draw.text((margin, 792), "СТРУКТУРА САЙТА", font=_font(16, True), fill=palette["accent"])
    draw.text((margin, 826), "Основные разделы", font=_font(36, True), fill=palette["ink"])
    card_top, card_h, gap = 906, 278, 18
    card_w = (width - 2 * margin - 2 * gap) // 3
    for index, label in enumerate(sections):
        x0 = margin + index * (card_w + gap)
        x1 = x0 + card_w
        draw.rounded_rectangle((x0, card_top, x1, card_top + card_h), radius=24, fill="#FFFFFF")
        draw.rounded_rectangle((x0 + 20, card_top + 20, x0 + 76, card_top + 76), radius=18, fill=palette["soft"])
        draw.text((x0 + 37, card_top + 37), f"{index + 1:02}", font=_font(16, True), fill=palette["accent"])
        _text(draw, (x0 + 20, card_top + 104), label, _font(22, True), palette["ink"], max_width=card_w - 40, max_lines=2, gap=5)
        draw.rounded_rectangle((x0 + 20, card_top + 190, x1 - 20, card_top + 202), radius=6, fill=palette["soft"])
        draw.rounded_rectangle((x0 + 20, card_top + 220, x1 - 72, card_top + 232), radius=6, fill=palette["soft"])

    draw.text((margin, 1230), "Визуальный макет по твоему промпту · финальный сайт появится после согласия", font=_font(15), fill=palette["ink"])
    output = BytesIO()
    image.save(output, format="PNG", optimize=True)
    return output.getvalue()

