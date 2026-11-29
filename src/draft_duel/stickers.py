"""Unfinity's sticker sheets: what is on each sheet, and the decal images players stick on cards.

A sheet (Scryfall set ``sunf``) holds three name stickers (its card name is the three
names in a row), three art stickers (pictures with no rules text), two ability stickers
and two power/toughness stickers, each with a ticket cost (the sheet's oracle text:
``{TK}{TK} — Haste``, ``{TK}{TK} — 1/4``). In game a sticker goes on a card as a TTS
decal (``Object.addDecal``), so it moves with the card; this module draws one PNG per
sticker (the three art stickers share one: a crop of the sheet's art), and the script
reads every sheet from the ``STICKERS`` header (:func:`sticker_header`).
"""

from __future__ import annotations

import re
import textwrap
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from draft_duel.models import Card
from draft_duel.sheets import save_hashed_png

# A sheet name that isn't one word per sticker.
NAME_SPLITS = {"Ancestral Hot Dog Minotaur": ("Ancestral", "Hot Dog", "Minotaur")}
ART_STICKERS = 3
TICKET = "{TK}"
# The art area of a sticker sheet, as fractions of the card image (left, top, right, bottom).
ART_BOX = (0.06, 0.12, 0.94, 0.56)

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


def render_sticker(sticker: Sticker, art: Image.Image | None = None) -> Image.Image:
    """The decal image of one sticker (transparent corners)."""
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
    in sheet order; the art stickers share one image). Files are content-hashed PNGs in ``out_dir``."""
    out = []
    for i, card in enumerate((c for c in cards if c.slot == "sticker"), 1):
        sheet = parse_sheet(card)
        with Image.open(images[card.front.image_url]) as art:
            art.load()
            files: list[str] = []
            art_file = None
            for k, sticker in enumerate(sheet.stickers, 1):
                if sticker.kind == "art":
                    art_file = art_file or save_hashed_png(render_sticker(sticker, art), out_dir, f"sticker{i:02d}art")
                    files.append(art_file)
                else:
                    files.append(save_hashed_png(render_sticker(sticker), out_dir, f"sticker{i:02d}-{k:02d}"))
        out.append((sheet, files))
    return out


def sticker_header(sheets: list[StickerSheet]) -> dict[str, list[dict[str, object]]]:
    """``STICKERS`` for the script: sheet name -> its stickers (kind, text, cost, decal url)."""
    return {s.name: [{"kind": st.kind, "text": st.text, "cost": st.cost, "url": url}
                     for st, url in zip(s.stickers, s.urls, strict=True)] for s in sheets}
