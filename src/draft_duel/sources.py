"""Network sources: the cube list from CubeCobra, card data and images from Scryfall.

Scryfall rejects generic HTTP-library user agents (including the one Tabletop
Simulator sends), so every request here identifies this app, and requests are
paced to stay under Scryfall's published rate limit.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import httpx

from draft_duel.models import Card, Face

USER_AGENT = "draft-duel/0.2 (+https://github.com/GeneticMarauder/draft-duel)"
SCRYFALL_BATCH = 75
SCRYFALL_DELAY_S = 0.12
# Scryfall's "large" card images (672 x 936), the sharpest JPEGs it serves; the sheets keep them
# at full size (sheets.py).
IMAGE_SIZE = "large"
# The standard Magic card back (Scryfall card_back_id 0aeebaf5-...), large size.
MAGIC_CARD_BACK = "https://backs.scryfall.io/large/0/a/0aeebaf5-8c7d-4636-9e82-8c27447861f7.jpg"
# Cards we play in place of ones on the CubeCobra list: cube card name -> replacement name.
CARD_SWAPS = {"Cogwork Librarian": "Booster Tutor"}


def make_client() -> httpx.Client:
    """HTTP client with the identifying headers Scryfall requires."""
    return httpx.Client(
        headers={"User-Agent": USER_AGENT, "Accept": "application/json;q=0.9,*/*;q=0.8"},
        timeout=30.0,
        follow_redirects=True,
    )


def fetch_cube_ids(client: httpx.Client, cube_id: str) -> tuple[list[str], list[str]]:
    """Scryfall ids of the cube's mainboard and its basic lands (printings as chosen by the cube owner)."""
    resp = client.get(f"https://cubecobra.com/cube/api/cubeJSON/{cube_id}")
    resp.raise_for_status()
    cards = resp.json()["cards"]
    return [c["cardID"] for c in cards["mainboard"]], [c["cardID"] for c in cards.get("basics", [])]


def _face_text(face: dict[str, Any]) -> str:
    """Hover text for a face: type line, cost, rules text and P/T or loyalty."""
    lines = [f"{face.get('type_line', '')} {face.get('mana_cost', '')}".strip()]
    if face.get("oracle_text"):
        lines.append(face["oracle_text"])
    if face.get("power") is not None:
        lines.append(f"[b]{face['power']}/{face['toughness']}[/b]")
    elif face.get("loyalty") is not None:
        lines.append(f"[b]Loyalty {face['loyalty']}[/b]")
    return "\n".join(lines)


def card_from_scryfall(data: dict[str, Any]) -> Card:
    """Convert a Scryfall card object into a :class:`Card`.

    Double-faced cards (faces with their own images) get a ``back``; split,
    adventure and flip cards share one image, so their faces' text is joined.
    """
    faces = data.get("card_faces") or []
    front_type = faces[0].get("type_line", "") if faces else data.get("type_line", "")
    identity = data.get("color_identity") or []
    common = {"scryfall_id": data["id"], "cmc": data.get("cmc", 0), "is_land": "Land" in front_type,
              "colors": "".join(c for c in "WUBRG" if c in identity), "rarity": data.get("rarity", ""),
              "basic": "Basic Land" in front_type,
              "token_ids": tuple(dict.fromkeys(p["id"] for p in data.get("all_parts") or []
                                               if p.get("component") == "token" and p.get("id") != data["id"]))}
    if faces and "image_uris" not in data:
        front, back = faces[0], faces[1]
        return Card(
            front=Face(front["name"], _face_text(front), front["image_uris"][IMAGE_SIZE]),
            back=Face(back["name"], _face_text(back), back["image_uris"][IMAGE_SIZE]),
            **common,
        )
    text = "\n\n".join(f"{f['name']}\n{_face_text(f)}" for f in faces) if faces else _face_text(data)
    return Card(front=Face(data["name"], text, data["image_uris"][IMAGE_SIZE]), **common)


def fetch_cards(client: httpx.Client, ids: list[str]) -> list[Card]:
    """Look up cards by Scryfall id (batched), returned in the same order as ``ids``."""
    by_id: dict[str, Card] = {}
    unique = list(dict.fromkeys(ids))
    for start in range(0, len(unique), SCRYFALL_BATCH):
        batch = unique[start : start + SCRYFALL_BATCH]
        resp = client.post(
            "https://api.scryfall.com/cards/collection",
            json={"identifiers": [{"id": i} for i in batch]},
        )
        resp.raise_for_status()
        body = resp.json()
        if body.get("not_found"):
            raise RuntimeError(f"Scryfall could not find: {body['not_found']}")
        for data in body["data"]:
            by_id[data["id"]] = card_from_scryfall(data)
        time.sleep(SCRYFALL_DELAY_S)
    return [by_id[i] for i in ids]


def _name_key(name: str) -> str:
    return name.replace("’", "'").strip().casefold()


def fetch_cards_by_name(client: httpx.Client, names: list[str]) -> dict[str, Card]:
    """Look up cards by name (batched); returns them keyed by the requested name.

    A name may be the full name ("Fire // Ice") or any face's name ("Delver of
    Secrets"); Scryfall picks its default printing.
    """
    unique = list(dict.fromkeys(names))
    found: dict[str, Card] = {}
    missing: list[str] = []
    for start in range(0, len(unique), SCRYFALL_BATCH):
        batch = unique[start : start + SCRYFALL_BATCH]
        resp = client.post("https://api.scryfall.com/cards/collection",
                           json={"identifiers": [{"name": n} for n in batch]})
        resp.raise_for_status()
        body = resp.json()
        by_key: dict[str, Card] = {}
        for data in body["data"]:
            card = card_from_scryfall(data)
            for name in [data["name"], *(f["name"] for f in data.get("card_faces") or [])]:
                by_key.setdefault(_name_key(name), card)
        for name in batch:
            card = by_key.get(_name_key(name))
            if card is None:
                missing.append(name)
            else:
                found[name] = card
        time.sleep(SCRYFALL_DELAY_S)
    # /cards/collection misses some split cards by full name ("Life // Death");
    # the single-card exact lookup finds them.
    still_missing = []
    for name in missing:
        resp = client.get("https://api.scryfall.com/cards/named", params={"exact": name})
        time.sleep(SCRYFALL_DELAY_S)
        if resp.status_code == 404:
            still_missing.append(name)
            continue
        resp.raise_for_status()
        found[name] = card_from_scryfall(resp.json())
    if still_missing:
        raise RuntimeError(f"Scryfall could not find: {still_missing}")
    return found


def swap_cards(cards: list[Card], swaps: dict[str, Card]) -> tuple[list[Card], list[str]]:
    """Replace cube cards by name (same position in the list); also returns swap names not in the cube."""
    out = [swaps.get(c.front.name, c) for c in cards]
    present = {c.front.name for c in cards}
    return out, [name for name in swaps if name not in present]


def download_image(client: httpx.Client, url: str, cache_dir: Path) -> Path:
    """Download a card image once; later builds reuse the cached file."""
    # Front and back faces share an id, so keep the "large/front/b/d/" path parts in the name
    # (the size too: a "normal" and a "large" image of one card are different files).
    name = "_".join(url.split("?")[0].rstrip("/").split("/")[-5:])
    path = cache_dir / name
    if path.exists() and path.stat().st_size > 0:
        return path
    cache_dir.mkdir(parents=True, exist_ok=True)
    resp = client.get(url, headers={"Accept": "image/*"})
    resp.raise_for_status()
    path.write_bytes(resp.content)
    time.sleep(SCRYFALL_DELAY_S)
    return path
