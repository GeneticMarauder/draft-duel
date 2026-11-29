"""Unfinity's sticker sheets: what is on each sheet, and the decal images players stick on cards.

A sheet (Scryfall set ``sunf``) holds three name stickers (its card name is the three
names in a row), three art stickers (pictures with no rules text), two ability stickers
and two power/toughness stickers, each with a ticket cost (the sheet's oracle text:
``{TK}{TK} — Haste``, ``{TK}{TK} — 1/4``). In game a sticker goes on a card as a TTS
decal (``Object.addDecal``), so it moves with the card; this module draws one PNG per
sticker (each art sticker cut out of the sheet's picture by its white outline,
:func:`cut_art_stickers`), and the script reads every sheet from the ``STICKERS``
header (:func:`sticker_header`).
"""

from __future__ import annotations

import re
import textwrap
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from draft_duel.models import Card
from draft_duel.sheets import save_hashed_png

# A sheet name that isn't one word per sticker.
NAME_SPLITS = {"Ancestral Hot Dog Minotaur": ("Ancestral", "Hot Dog", "Minotaur")}
ART_STICKERS = 3
TICKET = "{TK}"
# The art area of a sticker sheet, as fractions of the card image (left, top, right, bottom).
ART_BOX = (0.04, 0.115, 0.96, 0.565)
# Cutting the art stickers out: a sticker's die-cut outline is pure white; the starry
# background's nebulae are pale but tinted, so only near-grey pixels this bright count.
CUT_SCALE = 2        # find outlines on a half-size copy (the shape walk is plain Python)
CUT_WHITE = 232      # every channel above this...
CUT_SPREAD = 22      # ...and channels this close together
ART_SQUARE = 360     # each art sticker is centred on a transparent square this size

NAME_SIZE = (420, 96)
ABILITY_SIZE = (720, 200)
PT_SIZE = (260, 110)
ART_SIZE = (360, 260)
INK = (20, 20, 24, 255)
NAME_FILL = (226, 222, 214, 255)
ABILITY_FILL = (214, 206, 236, 255)
TICKET_FILL = (24, 24, 28, 255)
EDGE = (60, 56, 52, 255)


@dataclass(frozen=True)
class Sticker:
    """One sticker: ``kind`` is "name", "art", "ability" or "pt"; ``cost`` its ticket cost (0 for
    names and art); ``text`` what it says (a name, an ability, "1/4"; "" for art)."""

    kind: str
    text: str = ""
    cost: int = 0


@dataclass
class StickerSheet:
    """A sticker sheet: its card ``name`` and its ten stickers in sheet order
    (names, art, abilities, power/toughness). ``urls`` is filled in once rendered."""

    name: str
    stickers: list[Sticker]
    urls: list[str] = field(default_factory=list)


def _ticket_line(line: str) -> tuple[int, str]:
    """"{TK}{TK} — Haste" -> (2, "Haste")."""
    cost, _, text = line.partition(" — ")
    return cost.count(TICKET), text.strip()


def parse_sheet(card: Card) -> StickerSheet:
    """The stickers on a sticker-sheet card, from its name and oracle text."""
    name = card.front.name
    names = NAME_SPLITS.get(name) or tuple(name.split())
    if len(names) != 3:
        raise ValueError(f"sticker sheet {name!r}: can't split the name into three name stickers (add NAME_SPLITS)")
    stickers = [Sticker("name", n) for n in names] + [Sticker("art") for _ in range(ART_STICKERS)]
    abilities, pts = [], []
    for line in (l for l in card.front.text.splitlines() if TICKET in l):  # (the first line is the type line)
        cost, text = _ticket_line(line)
        if re.fullmatch(r"\d+/\d+", text):
            pts.append(Sticker("pt", text, cost))
        else:
            abilities.append(Sticker("ability", text, cost))
    return StickerSheet(name, stickers + abilities + pts)


def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    return ImageFont.load_default(size=size)


def _label(size: tuple[int, int], fill: tuple[int, ...]) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((3, 3, size[0] - 4, size[1] - 4), radius=min(size) // 4, fill=fill, outline=EDGE, width=5)
    return img, draw


def _fit(draw: ImageDraw.ImageDraw, text: str, box_w: int, box_h: int, start: int,
         wrap: bool = False) -> tuple[str, ImageFont.FreeTypeFont | ImageFont.ImageFont]:
    """The biggest font (from ``start`` down) at which ``text`` fits the box, wrapped when ``wrap``."""
    for size in range(start, 9, -2):
        font = _font(size)
        lines = [text]
        if wrap:
            per_line = max(8, int(box_w / (size * 0.52)))
            lines = textwrap.wrap(text, per_line) or [""]
        body = "\n".join(lines)
        x0, y0, x1, y1 = draw.multiline_textbbox((0, 0), body, font=font, spacing=4)
        if x1 - x0 <= box_w and y1 - y0 <= box_h:
            return body, font
    return text, _font(10)


def _ticket(draw: ImageDraw.ImageDraw, box: tuple[int, int, int, int], cost: int) -> None:
    """A black ticket strip with the cost on it."""
    draw.rounded_rectangle(box, radius=14, fill=TICKET_FILL)
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    draw.text((cx, cy), str(cost), fill=(255, 255, 255, 255), font=_font(int((box[3] - box[1]) * 0.45)), anchor="mm")


def _art_area(img: Image.Image) -> Image.Image:
    w, h = img.size
    return img.convert("RGB").crop((int(w * ART_BOX[0]), int(h * ART_BOX[1]), int(w * ART_BOX[2]), int(h * ART_BOX[3])))


def cut_art_stickers(img: Image.Image, count: int = ART_STICKERS) -> list[Image.Image]:
    """The art stickers on a sheet's picture, cut out by their white outlines (largest ``count``
    shapes, in reading order), each RGBA with the background transparent. Fewer when a sheet's
    outlines can't be told apart from its background (the caller fills in)."""
    art = _art_area(img)
    small = art.resize((art.width // CUT_SCALE, art.height // CUT_SCALE), Image.BILINEAR)
    sw, sh = small.size
    rgb = np.asarray(small, dtype=np.int16)
    lo, hi = rgb.min(axis=2), rgb.max(axis=2)
    white = Image.fromarray(((lo > CUT_WHITE) & (hi - lo < CUT_SPREAD)).astype(np.uint8) * 255)
    white = white.filter(ImageFilter.MaxFilter(3))  # close small gaps in the outlines
    wp = white.load()
    # Everything reachable from the edge without crossing an outline is background.
    outside = [[False] * sw for _ in range(sh)]
    queue = deque((x, y) for x in range(sw) for y in (0, sh - 1))
    queue.extend((x, y) for y in range(sh) for x in (0, sw - 1))
    while queue:
        x, y = queue.popleft()
        if 0 <= x < sw and 0 <= y < sh and not outside[y][x] and wp[x, y] == 0:
            outside[y][x] = True
            queue.extend(((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)))
    # The rest falls into shapes: each sticker (its outline and what it encloses), and specks.
    seen = [[False] * sw for _ in range(sh)]
    shapes: list[list[tuple[int, int]]] = []
    for y0 in range(sh):
        for x0 in range(sw):
            if outside[y0][x0] or seen[y0][x0]:
                continue
            seen[y0][x0] = True
            shape, queue = [], deque([(x0, y0)])
            while queue:
                x, y = queue.popleft()
                shape.append((x, y))
                for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                    if 0 <= nx < sw and 0 <= ny < sh and not seen[ny][nx] and not outside[ny][nx]:
                        seen[ny][nx] = True
                        queue.append((nx, ny))
            shapes.append(shape)
    shapes = sorted(shapes, key=len, reverse=True)[:count]
    shapes = [s for s in shapes if len(s) > sw * sh // 200]  # specks are no stickers
    shapes.sort(key=lambda s: (min(y for _, y in s) // 20, min(x for x, _ in s)))  # reading order
    pieces = []
    for shape in shapes:
        mask = Image.new("L", small.size, 0)
        mp = mask.load()
        for x, y in shape:
            mp[x, y] = 255
        mask = mask.resize(art.size, Image.BILINEAR).filter(ImageFilter.GaussianBlur(1))
        piece = art.convert("RGBA")
        piece.putalpha(mask)
        pieces.append(piece.crop(mask.point(lambda v: 255 if v > 128 else 0).getbbox()))
    return pieces


def _square(piece: Image.Image) -> Image.Image:
    """An art sticker centred on a transparent ``ART_SQUARE`` square (so decals and tokens keep its shape)."""
    out = Image.new("RGBA", (ART_SQUARE, ART_SQUARE), (0, 0, 0, 0))
    piece = piece.copy()
    piece.thumbnail((ART_SQUARE - 8, ART_SQUARE - 8), Image.LANCZOS)
    out.alpha_composite(piece, ((ART_SQUARE - piece.width) // 2, (ART_SQUARE - piece.height) // 2))
    return out


def render_sticker(sticker: Sticker, art: Image.Image | None = None) -> Image.Image:
    """The decal image of one sticker (transparent corners). For an art sticker ``art`` is either its
    cut-out (:func:`cut_art_stickers`, centred on a square) or, failing that, the sheet's whole picture."""
    if sticker.kind == "name":
        img, draw = _label(NAME_SIZE, NAME_FILL)
        body, font = _fit(draw, sticker.text, NAME_SIZE[0] - 40, NAME_SIZE[1] - 24, 64)
        draw.text((NAME_SIZE[0] / 2, NAME_SIZE[1] / 2), body, fill=INK, font=font, anchor="mm")
        return img
    if sticker.kind == "pt":
        img, draw = _label(PT_SIZE, NAME_FILL)
        _ticket(draw, (10, 10, 70, PT_SIZE[1] - 10), sticker.cost)
        draw.text((165, PT_SIZE[1] / 2), sticker.text, fill=INK, font=_font(64), anchor="mm")
        return img
    if sticker.kind == "ability":
        img, draw = _label(ABILITY_SIZE, ABILITY_FILL)
        _ticket(draw, (10, 10, 80, ABILITY_SIZE[1] - 10), sticker.cost)
        text = re.sub(r"\s*\([^)]*\)", "", sticker.text)  # reminder text off the decal (the tooltip keeps it)
        body, font = _fit(draw, text, ABILITY_SIZE[0] - 120, ABILITY_SIZE[1] - 30, 48, wrap=True)
        draw.multiline_text((100, ABILITY_SIZE[1] / 2), body, fill=INK, font=font, anchor="lm", spacing=4)
        return img
    if sticker.kind == "art" and art is not None and art.mode == "RGBA" and art.size != ART_SIZE:
        return _square(art)
    if sticker.kind == "art":
        img = Image.new("RGBA", ART_SIZE, (0, 0, 0, 0))
        if art is not None:
            w, h = art.size
            crop = art.convert("RGB").crop((int(w * ART_BOX[0]), int(h * ART_BOX[1]),
                                            int(w * ART_BOX[2]), int(h * ART_BOX[3])))
            crop = crop.resize(ART_SIZE, Image.LANCZOS)
            mask = Image.new("L", ART_SIZE, 0)
            ImageDraw.Draw(mask).rounded_rectangle((0, 0, ART_SIZE[0] - 1, ART_SIZE[1] - 1), radius=40, fill=255)
            img.paste(crop, (0, 0), mask)
        draw = ImageDraw.Draw(img)
        draw.rounded_rectangle((2, 2, ART_SIZE[0] - 3, ART_SIZE[1] - 3), radius=40, outline=(255, 255, 255, 255),
                               width=8)
        return img
    raise ValueError(f"unknown sticker kind {sticker.kind!r}")


def render_sheets(cards: list[Card], images: dict[str, Path], out_dir: Path) -> list[tuple[StickerSheet, list[str]]]:
    """Every sticker sheet among ``cards`` with the file names of its stickers' decals (one per sticker,
    in sheet order; each art sticker cut out of the sheet's picture, or the whole picture for one that
    couldn't be). Files are content-hashed PNGs in ``out_dir``."""
    out = []
    for i, card in enumerate((c for c in cards if c.slot == "sticker"), 1):
        sheet = parse_sheet(card)
        with Image.open(images[card.front.image_url]) as art:
            art.load()
            cut = cut_art_stickers(art)
            files: list[str] = []
            arts = 0
            for k, sticker in enumerate(sheet.stickers, 1):
                if sticker.kind == "art":
                    piece = cut[arts] if arts < len(cut) else art
                    arts += 1
                    files.append(save_hashed_png(render_sticker(sticker, piece), out_dir, f"sticker{i:02d}art{arts}"))
                else:
                    files.append(save_hashed_png(render_sticker(sticker), out_dir, f"sticker{i:02d}-{k:02d}"))
        out.append((sheet, files))
    return out


def sticker_header(sheets: list[StickerSheet]) -> dict[str, list[dict[str, object]]]:
    """``STICKERS`` for the script: sheet name -> its stickers (kind, text, cost, decal url)."""
    return {s.name: [{"kind": st.kind, "text": st.text, "cost": st.cost, "url": url}
                     for st, url in zip(s.stickers, s.urls, strict=True)] for s in sheets}
