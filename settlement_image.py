"""Render a match settlement as a portrait-oriented PNG for chat."""

from functools import lru_cache
from io import BytesIO
import os
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps


WIDTH = 1080
MARGIN = 48
PANEL_RIGHT = WIDTH - MARGIN
HERO_TOP = 112
HERO_BOTTOM = 444
TABLE_TOP = 474
ROWS_TOP = 531
ROW_HEIGHT = 118
ROW_GAP = 10
IDENTITY_X = 169
KDA_LEFT = 581
KDA_RIGHT = 720
DAMAGE_LEFT = 749
DAMAGE_RIGHT = 996
PORTRAIT_SIZE = 80
AWARD_SIZE = 34
AWARD_GAP = 7
CHAMPION_AWARD_GAP = 13

INK = "#F0F3F5"
SECONDARY = "#A8B5BF"
MUTED = "#8595A0"
BORDER = "#2B343E"

THEMES = {
    True: {
        "hero_left": (20, 40, 40), "hero_right": (29, 56, 51),
        "accent": "#F0CF85", "line": "#496B5E", "track": "#274C45",
        "bar": "#6DDAB9", "highlight": "#1A2D2E", "pill": "#1C3730",
    },
    False: {
        "hero_left": (37, 27, 39), "hero_right": (61, 34, 46),
        "accent": "#FFA093", "line": "#7D505B", "track": "#483140",
        "bar": "#ED9CA7", "highlight": "#2B212B", "pill": "#3C272F",
    },
}

FONT_PAIRS = (
    ("assets/NotoSansSC-Regular.ttf", "assets/NotoSansSC-Bold.ttf"),
    ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"),
    ("/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc", "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc"),
    ("/usr/share/fonts/adobe-source-han-sans/SourceHanSansSC-Regular.otf", "/usr/share/fonts/adobe-source-han-sans/SourceHanSansSC-Bold.otf"),
    ("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc", ""),
    ("/System/Library/Fonts/PingFang.ttc", ""),
)

AWARD_PALETTE = {
    "damage": ("#492C24", "#FFAB70"),
    "kills": ("#45303B", "#F8B3C7"),
    "towers": ("#293642", "#B4D8F6"),
    "assists": ("#2B3D35", "#AAF1C4"),
    "gold": ("#3A3425", "#EBCC86"),
    "multikill3": ("#203D4A", "#ADE6FF"),
    "multikill4": ("#403354", "#E2C7FF"),
    "multikill5": ("#4B3925", "#FFE08A"),
}
MULTIKILL_DIGITS = {"multikill3": "3", "multikill4": "4", "multikill5": "5"}

SLOGAN_PALETTE = {
    "support": ("#2B3949", "#BBDAFF"),
    "cleanup": ("#493038", "#FFC1BD"),
    "burst": ("#443C28", "#FADE93"),
    "carried": ("#473344", "#FFD0EA"),
    "culprit": ("#5B3038", "#FFC2B8"),
}


def _font_paths(override):
    explicit = override or os.environ.get("ARAM_SETTLEMENT_FONT")
    if explicit:
        if not Path(explicit).is_file():
            raise RuntimeError("海斗结算图的中文字体路径无效")
        return str(explicit), str(explicit)
    windows = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    package = Path(__file__).resolve().parent
    pairs = (*FONT_PAIRS, (windows / "msyh.ttc", windows / "msyhbd.ttc"), (windows / "simhei.ttf", ""))
    for regular, bold in pairs:
        normal_path = package / regular
        bold_path = package / bold if bold else normal_path
        if normal_path.is_file():
            return str(normal_path), str(bold_path if bold_path.is_file() else normal_path)
    raise RuntimeError("海斗结算图找不到中文字体，请安装 Noto Sans CJK 或设置 ARAM_SETTLEMENT_FONT")


@lru_cache(maxsize=48)
def _load_font(path, size):
    return ImageFont.truetype(path, size)


def _fit(draw, text, font, width):
    text = " ".join(str(text).split())
    if draw.textlength(text, font=font) <= width:
        return text
    while text and draw.textlength(text + "…", font=font) > width:
        text = text[:-1]
    return text + "…"


def _name_style(draw, name, font_path, width, maximum_size, minimum_size):
    name = " ".join(str(name).split())
    font = _load_font(font_path, maximum_size)
    measured = draw.textlength(name, font=font)
    if measured > width:
        size = max(minimum_size, int(maximum_size * width / measured))
        font = _load_font(font_path, size)
    return _fit(draw, name, font, width), font


def _stat_font(draw, text, font_path, width, size):
    font = _load_font(font_path, size)
    while size > 1 and draw.textlength(text, font=font) > width:
        size -= 1
        font = _load_font(font_path, size)
    return font


def _wrap(draw, text, font, width, max_lines):
    words = " ".join(str(text).split())
    lines = []
    while words and len(lines) < max_lines:
        if len(lines) + 1 == max_lines:
            lines.append(_fit(draw, words, font, width))
            break
        chunk = words
        while chunk and draw.textlength(chunk, font=font) > width:
            chunk = chunk[:-1]
        if not chunk:
            break
        words = words[len(chunk):].lstrip()
        if words and words[0] in "，。、；：？！）】」" and len(chunk) > 1:
            words = chunk[-1] + words
            chunk = chunk[:-1]
        lines.append(chunk.rstrip())
    return lines


def _number(value):
    return f"{value:,}" if value is not None else "—"


def _portrait(canvas, x, y, size, portrait, player, edge, font, radius):
    tile = None
    if portrait:
        try:
            source = BytesIO(portrait) if isinstance(portrait, bytes) else portrait
            with Image.open(source) as image:
                if 0 < image.width * image.height <= 16_000_000:
                    tile = ImageOps.fit(image.convert("RGB"), (size, size), Image.Resampling.LANCZOS)
        except (OSError, ValueError, TypeError, Image.DecompressionBombError):
            pass
    if tile is None:
        tile = Image.new("RGB", (size, size), "#24343C")
        design = ImageDraw.Draw(tile)
        design.polygon([(size, 0), (size, size), (0, size)], fill="#1C2C35")
        design.text((size / 2, size / 2), (player.champion or "？")[:1], font=font, fill=SECONDARY, anchor="mm")
    mask = Image.new("L", (size, size))
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size - 1, size - 1), radius, fill=255)
    canvas.paste(tile, (x, y), mask)
    ImageDraw.Draw(canvas).rounded_rectangle((x, y, x + size - 1, y + size - 1), radius, outline=edge, width=2)


def _hero_gradient(canvas, theme):
    width = PANEL_RIGHT - MARGIN
    height = HERO_BOTTOM - HERO_TOP
    panel = Image.new("RGB", (width, height))
    paint = ImageDraw.Draw(panel)
    left, right = theme["hero_left"], theme["hero_right"]
    for x in range(width):
        blend = x / (width - 1)
        color = tuple(round(a + (b - a) * blend) for a, b in zip(left, right))
        paint.line((x, 0, x, height), fill=color)
    geo = Image.new("RGBA", panel.size)
    mark = ImageDraw.Draw(geo)
    for x in (548, 588, 628, 668):
        mark.line((x, height, x + 210, 0), fill=(237, 234, 212, 19), width=2)
    mark.line((width - 225, 20, width - 20, 20, width - 20, 119), fill=(241, 228, 190, 41), width=2)
    mark.line((width - 220, height - 20, width - 20, height - 20, width - 20, height - 66), fill=(241, 228, 190, 28), width=2)
    panel.paste(geo, (0, 0), geo)
    mask = Image.new("L", panel.size)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, width - 1, height - 1), 25, fill=255)
    canvas.paste(panel, (MARGIN, HERO_TOP), mask)
    ImageDraw.Draw(canvas).rounded_rectangle((MARGIN, HERO_TOP, PANEL_RIGHT - 1, HERO_BOTTOM - 1), 25, outline=theme["line"], width=2)


def _draw_award_icon(draw, x, y, kind, color, background):
    def line(points, width=2, fill=color):
        draw.line([(x + px, y + py) for px, py in points], fill=fill, width=width)

    def shape(points, fill=color):
        draw.polygon([(x + px, y + py) for px, py in points], fill=fill)

    if kind == "damage":
        shape(((11, 0), (14, 4), (15, 8), (17, 5), (19, 9), (19, 14), (16, 18),
               (12, 20), (7, 19), (3, 17), (1, 13), (2, 9), (5, 5), (6, 9), (9, 6)))
        shape(((11, 9), (13, 13), (15, 14), (14, 17), (11, 19), (8, 17), (7, 15)), background)
    elif kind == "kills":
        shape(((7, 11), (15, 2), (18, 1), (17, 5), (10, 13)))
        line(((3, 10), (10, 17)))
        line(((3, 17), (7, 13)), 3)
    elif kind == "towers":
        line(((3, 3), (3, 8), (6, 8), (6, 15), (13, 15), (13, 8), (16, 8), (16, 3)))
        line(((8, 3), (8, 7), (11, 7), (11, 3)))
        line(((3, 16), (16, 16)))
    elif kind == "assists":
        shape(((2, 6), (4, 3), (7, 3), (8, 1), (11, 1), (12, 3), (15, 3),
               (17, 5), (18, 8), (18, 13), (14, 17), (14, 19), (7, 19), (7, 17),
               (3, 14), (1, 10)))
        line(((6, 5), (6, 8)), 1, background)
        line(((10, 4), (10, 8)), 1, background)
        line(((14, 5), (14, 8)), 1, background)
        line(((2, 10), (8, 10), (11, 13), (9, 15), (6, 13)), 1, background)
    elif kind == "gold":
        draw.ellipse((x + 1, y + 1, x + 18, y + 18), fill=color)
        draw.ellipse((x + 4, y + 4, x + 15, y + 15), outline=background, width=1)
        shape(((10, 6), (13, 10), (10, 13), (7, 10)), background)


def _draw_player_name(draw, row, y, bold, slogan_font):
    slogans = [(tag, round(draw.textlength(tag.label, font=slogan_font)) + 22)
               for tag in row.tags if tag.kind in SLOGAN_PALETTE]
    reserved_width = sum(width + 9 for _, width in slogans)
    name_width = KDA_LEFT - IDENTITY_X - 17 - reserved_width
    name, name_font = _name_style(draw, row.nickname, bold, name_width, 35, 23)
    draw.text((IDENTITY_X, y), name, font=name_font, fill=INK, anchor="lm")
    x = IDENTITY_X + round(draw.textlength(name, font=name_font)) + 9
    for tag, width in slogans:
        back, foreground = SLOGAN_PALETTE[tag.kind]
        draw.rounded_rectangle((x, y - 15, x + width, y + 15), 8, fill=back)
        draw.text((x + width / 2, y), tag.label, font=slogan_font, fill=foreground, anchor="mm")
        x += width + 9


def _draw_champion_line(draw, row, y, champion_font, award_font):
    awards = [tag.kind for tag in row.tags if tag.kind in AWARD_PALETTE]
    awards_width = len(awards) * AWARD_SIZE + max(0, len(awards) - 1) * AWARD_GAP
    right = DAMAGE_LEFT - 27
    champion_width = right - IDENTITY_X - awards_width - CHAMPION_AWARD_GAP
    champion = _fit(draw, row.champion, champion_font, champion_width)
    draw.text((IDENTITY_X, y), champion, font=champion_font, fill=SECONDARY, anchor="lm")
    x = IDENTITY_X + round(draw.textlength(champion, font=champion_font)) + CHAMPION_AWARD_GAP
    top = y - AWARD_SIZE // 2
    for kind in awards:
        back, foreground = AWARD_PALETTE[kind]
        draw.rounded_rectangle((x, top, x + AWARD_SIZE - 1, top + AWARD_SIZE - 1), 8, fill=back)
        if digit := MULTIKILL_DIGITS.get(kind):
            draw.text((x + AWARD_SIZE // 2, y), digit, font=award_font, fill=foreground, anchor="mm")
        else:
            _draw_award_icon(draw, x + 7, top + 7, kind, foreground, back)
        x += AWARD_SIZE + AWARD_GAP


def _draw_damage(draw, row, y, bold, share_font, theme, featured):
    share = row.damage_share
    share_text = f"{share:.1%}" if share is not None else "—"
    damage_width = DAMAGE_RIGHT - DAMAGE_LEFT - draw.textlength(share_text, font=share_font) - 13
    damage_text = _number(row.damage)
    damage_font = _stat_font(draw, damage_text, bold, damage_width, 35)
    draw.rounded_rectangle((DAMAGE_LEFT - 13, y + 19, DAMAGE_RIGHT + 13, y + 99), 12, fill="#141C24")
    draw.text((DAMAGE_LEFT, y + 43), damage_text, font=damage_font, fill=INK, anchor="lm")
    draw.text((DAMAGE_RIGHT, y + 43), share_text, font=share_font, fill=theme["accent"] if featured else SECONDARY, anchor="rm")
    draw.rounded_rectangle((DAMAGE_LEFT, y + 74, DAMAGE_RIGHT, y + 82), 4, fill=theme["track"])
    if share:
        length = max(4, round((DAMAGE_RIGHT - DAMAGE_LEFT) * min(share, 1)))
        draw.rounded_rectangle((DAMAGE_LEFT, y + 74, DAMAGE_LEFT + length, y + 82), 4,
                               fill=theme["accent"] if featured else theme["bar"])


def render_settlement_image(card, portraits=None, *, reason=None, font_path=None) -> bytes:
    """Return a PNG using optional `{champion_id: portrait_bytes_or_path}` assets."""
    portraits = portraits or {}
    regular, bold = _font_paths(font_path)

    def font(size, heavy=False):
        return _load_font(bold if heavy else regular, size)

    count = len(card.players)
    height = ROWS_TOP + ROW_HEIGHT * count + ROW_GAP * (count - 1) + 80
    canvas = Image.new("RGB", (WIDTH, height), "#10161C")
    draw = ImageDraw.Draw(canvas)
    theme = THEMES[card.won]
    accent = theme["accent"]

    draw.polygon(((48, 46), (61, 38), (74, 46), (74, 61), (61, 69), (48, 61)), outline=accent, width=2)
    draw.polygon(((61, 45), (68, 54), (61, 63), (54, 54)), fill=accent)
    draw.text((91, 54), "海克斯大乱斗", font=font(35, True), fill=INK, anchor="lm")
    if card.duration:
        minutes, seconds = divmod(card.duration, 60)
        draw.text((910, 56), f"对局时长 {minutes:02d}:{seconds:02d}", font=font(24), fill=SECONDARY, anchor="rm")
    draw.rounded_rectangle((932, 32, PANEL_RIGHT, 77), radius=12, fill=theme["pill"], outline=theme["line"], width=1)
    draw.text((982, 55), "胜利" if card.won else "战败", font=font(25, True), fill=accent, anchor="mm")

    _hero_gradient(canvas, theme)
    player = card.featured
    draw.rounded_rectangle((85, 150, 111, 155), radius=2, fill=accent)
    draw.text((124, 152), "本局 MVP" if card.won else "本局战犯", font=font(32, True), fill=accent, anchor="lm")
    name, name_font = _name_style(draw, player.nickname, bold, 605, 61, 40)
    draw.text((85, 216), name, font=name_font, fill=INK, anchor="lm")
    champion_font = font(27)
    draw.text((86, 269), _fit(draw, player.champion, champion_font, 605), font=champion_font, fill=SECONDARY, anchor="lm")
    draw.line((86, 300, 684, 300), fill=theme["line"], width=1)
    reason_font = font(28)
    for index, line in enumerate(_wrap(draw, reason or card.reason, reason_font, 606, 3)):
        draw.text((86, 331 + index * 34), line, font=reason_font, fill=INK, anchor="lm")
    _portrait(canvas, 732, 153, 244, portraits.get(player.champion_id), player, theme["line"], font(100, True), 14)

    kda_x = (KDA_LEFT + KDA_RIGHT) // 2
    header_font = font(23)
    draw.text((MARGIN + 12, TABLE_TOP + 19), "我方五人", font=font(32, True), fill=INK, anchor="lm")
    draw.text((kda_x, TABLE_TOP + 20), "K/D/A", font=header_font, fill=SECONDARY, anchor="mm")
    draw.text((DAMAGE_LEFT, TABLE_TOP + 20), "对英雄伤害 / 占比", font=header_font, fill=SECONDARY, anchor="lm")
    y = ROWS_TOP
    slogan_font = font(20, True)
    award_font = font(24, True)
    share_font = font(28, True)
    for row in card.players:
        featured = row is player
        fill = theme["highlight"] if featured else "#18212A"
        edge = theme["line"] if featured else BORDER
        draw.rounded_rectangle((MARGIN, y, PANEL_RIGHT, y + ROW_HEIGHT), 15, fill=fill, outline=edge, width=1)
        if featured:
            draw.rounded_rectangle((MARGIN, y + 22, MARGIN + 4, y + 78), 2, fill=accent)
        _portrait(canvas, MARGIN + 21, y + 19, PORTRAIT_SIZE, portraits.get(row.champion_id), row, edge, font(34, True), 8)
        _draw_player_name(draw, row, y + 36, bold, slogan_font)
        _draw_champion_line(draw, row, y + 81, champion_font, award_font)
        kda = f"{row.kills} / {row.deaths} / {row.assists}"
        kda_font = _stat_font(draw, kda, bold, KDA_RIGHT - KDA_LEFT, 28)
        draw.text((kda_x, y + 42), kda, font=kda_font, fill=INK, anchor="mm")
        _draw_damage(draw, row, y, bold, share_font, theme, featured)
        y += ROW_HEIGHT + ROW_GAP

    footer_y = height - 42
    draw.text((MARGIN + 12, footer_y), "全队输出", font=font(22), fill=MUTED, anchor="lm")
    draw.text((DAMAGE_RIGHT, footer_y), _number(card.team_damage), font=font(24, True), fill=SECONDARY, anchor="rm")
    buffer = BytesIO()
    canvas.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()
