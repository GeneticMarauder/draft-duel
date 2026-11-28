"""Tokens the cards make: the curated list in ``data/tokens.csv`` first, then Scryfall.

One CSV row per token: its label, type line, P/T, rules text, image URLs and
the cube cards that make it ("Made by", separated by ``;``). Makers are matched
to cube cards by name, so the mapping survives reprints and cube reshuffles.
A card with no row gets the tokens Scryfall lists for it (``link_scryfall_tokens``).
"""

from __future__ import annotations

import csv
import io
import time
from importlib import resources
from typing import Any

import httpx

from draft_duel.models import Card, Token
from draft_duel.sources import IMAGE_SIZE, SCRYFALL_BATCH, SCRYFALL_DELAY_S


def load_tokens(text: str | None = None) -> list[Token]:
    """Parse the token CSV (the bundled ``data/tokens.csv`` unless ``text`` is given)."""
    if text is None:
        text = (resources.files("draft_duel") / "data" / "tokens.csv").read_text(encoding="utf-8-sig")
    tokens = []
    for row in csv.DictReader(io.StringIO(text)):
        type_line = f"{row['Type']}  {row['P/T']}".strip()
        rules = row["Rules text"].strip()
        makers = tuple(m.strip() for m in row["Made by (cube cards)"].split(";") if m.strip())
        tokens.append(Token(
            label=row["Token"].strip(),
            text=f"{type_line}\n{rules}" if rules else type_line,
            front_url=row["Image front"].strip(),
            back_url=row["Image back"].strip() or None,
            makers=makers,
        ))
    return tokens


def card_names(card: Card) -> list[str]:
    """Every name a maker can be listed under: the front, the back, and "front // back"."""
    names = [card.front.name]
    if card.back is not None:
        names += [card.back.name, f"{card.front.name} // {card.back.name}"]
    return names


def match_makers(tokens: list[Token], cards: list[Card]) -> tuple[list[Token], dict[str, list[str]], list[str]]:
    """Link tokens to cube cards.

    Returns the tokens at least one cube card makes (in CSV order), a map of
    cube card Scryfall id -> token labels it makes, and maker names that are not
    in the cube (worth a warning: the CSV may need updating).
    """
    by_name: dict[str, list[str]] = {}
    for card in cards:
        for name in card_names(card):
            by_name.setdefault(name.lower(), []).append(card.scryfall_id)
    used: list[Token] = []
    makers: dict[str, list[str]] = {}
    missing: list[str] = []
    for token in tokens:
        found = False
        for name in token.makers:
            ids = by_name.get(name.lower())
            if not ids:
                missing.append(name)
                continue
            found = True
            for card_id in ids:
                labels = makers.setdefault(card_id, [])
                if token.label not in labels:
                    labels.append(token.label)
        if found:
            used.append(token)
    return used, makers, sorted(set(missing))


def token_faces(tokens: list[Token]) -> list[str]:
    """Image URLs in sheet order: every front, then the backs of double-faced tokens."""
    return [t.front_url for t in tokens] + [t.back_url for t in tokens if t.back_url]


# ---------------------------------------------------------------- tokens from Scryfall

COLOR_NAMES = {"W": "White", "U": "Blue", "B": "Black", "R": "Red", "G": "Green"}


def token_label(data: dict[str, Any]) -> str:
    """A label in tokens.csv's style: "Bat 1/1 Black", "Construct 4/4 colorless", "Treasure"."""
    face = (data.get("card_faces") or [data])[0]
    name = face.get("name") or data["name"]
    if face.get("power") is None:
        return name
    colors = "/".join(COLOR_NAMES[c] for c in "WUBRG" if c in (face.get("colors") or data.get("colors") or []))
    return f"{name} {face['power']}/{face['toughness']} {colors or 'colorless'}"


def token_from_scryfall(data: dict[str, Any], makers: tuple[str, ...] = ()) -> Token:
    """A ``Token`` from a Scryfall token object (large images; a double-faced token gets its back)."""
    faces = data.get("card_faces") or []

    def text(face: dict[str, Any]) -> str:
        pt = f"{face['power']}/{face['toughness']}" if face.get("power") is not None else ""
        type_line = f"{face.get('type_line', '')}  {pt}".strip()
        rules = (face.get("oracle_text") or "").strip()
        return f"{type_line}\n{rules}" if rules else type_line

    if faces and "image_uris" not in data:
        return Token(token_label(data), text(faces[0]), faces[0]["image_uris"][IMAGE_SIZE],
                     faces[1]["image_uris"][IMAGE_SIZE], makers)
    return Token(token_label(data), text(faces[0] if faces else data), data["image_uris"][IMAGE_SIZE], None, makers)


def link_scryfall_tokens(cards: list[Card], found: dict[str, dict[str, Any]], used: list[Token],
                         makers: dict[str, list[str]], catalog: list[Token]) -> tuple[list[Token], dict[str, list[str]], int]:
    """Gives cards with no tokens.csv row the tokens Scryfall lists for them.

    ``found`` maps token Scryfall id -> token object. A token whose label is already in the CSV
    (``catalog``) is that row's token; two different Scryfall tokens with one label keep the first.
    Returns the tokens in use (CSV ones first), card id -> labels, and how many cards gained tokens.
    """
    used = list(used)
    makers = {k: list(v) for k, v in makers.items()}
    by_label = {t.label: t for t in [*catalog, *used]}
    in_use = {t.label for t in used}
    gained = 0
    for card in cards:
        if card.scryfall_id in makers or not card.token_ids:
            continue
        labels: list[str] = []
        for token_id in card.token_ids:
            data = found.get(token_id)
            if data is None:
                continue
            label = token_label(data)
            if label not in by_label:
                by_label[label] = token_from_scryfall(data, (card.front.name,))
            if label not in in_use:
                used.append(by_label[label])
                in_use.add(label)
            if label not in labels:
                labels.append(label)
        if labels:
            makers[card.scryfall_id] = labels
            gained += 1
    return used, makers, gained


def fetch_token_objects(client: httpx.Client, ids: list[str]) -> dict[str, dict[str, Any]]:
    """Scryfall token objects by id (batched; ids Scryfall doesn't know are skipped)."""
    found: dict[str, dict[str, Any]] = {}
    unique = list(dict.fromkeys(ids))
    for start in range(0, len(unique), SCRYFALL_BATCH):
        resp = client.post("https://api.scryfall.com/cards/collection",
                           json={"identifiers": [{"id": i} for i in unique[start:start + SCRYFALL_BATCH]]})
        resp.raise_for_status()
        for data in resp.json()["data"]:
            if data.get("image_uris") or data.get("card_faces"):
                found[data["id"]] = data
        time.sleep(SCRYFALL_DELAY_S)
    return found
