"""Magic sets drafted from play boosters (the eight-player save only).

``latest_sets`` asks Scryfall for the newest released expansions, so a rebuild
picks up a new set the day Scryfall lists it. A set's booster pool is its main
numbered run: every print numbered below its first basic land. (Scryfall's
``booster`` flag is false for every print of recent sets, and the showcase,
borderless and extended-art variants are numbered after the basics.) The set's
own basic lands come along for the land slot.

The Un-sets (``UN_SETS``, ``--sets un``) open their own boosters (``UN_PACKS``):
Unstable's two Contraption slots, Unfinity's two Attraction slots. Their lettered
prints (Unstable's "3a".."3d" Amateur Auteurs, Unfinity's Attractions with
different lights on) are variants of one booster card: they share a ``group``, so
the booster draws the card once and then one of its variants. Unfinity also
brings its sticker sheets (``STICKER_SETS``): they are not drafted, each player
keeps the sheet of every pack they open.
"""

from __future__ import annotations

import re
import time
from dataclasses import replace
from datetime import date
from typing import Any

import httpx

from draft_duel.models import Card, Cube
from draft_duel.sources import card_from_scryfall

DEFAULT_SETS = ("latest:3", "leb", "un")  # the newest three expansions, Limited Edition Beta, the Un-sets
DRAFT_SET_TYPES = ("expansion",)  # draft sets; core sets are expansions now, masters/commander sets are not drafted
BASIC_NAMES = ("Plains", "Island", "Swamp", "Mountain", "Forest")
SEARCH_DELAY_S = 0.5            # between search pages: Scryfall limits /cards/search more than other calls
SEARCH_RETRY_S = (2, 5, 15, 30)  # waits after a 429 (Retry-After wins when Scryfall sends it)
PLAY_BOOSTERS_FROM = "2024-02-09"  # Murders at Karlov Manor: the first set sold in play boosters

# The Un-sets, oldest first; "--sets un" stands for all of them.
UN_SETS = ("ugl", "unh", "ust", "und", "unf")
# What their boosters hold, slot by slot ("rare" is a rare, or a mythic 1 in 8 when the set has mythics;
# "land" a basic; "contraption" / "attraction" one of those of any rarity). Unsanctioned was sold as two
# decks, never in boosters: its packs are like Unhinged's.
UN_PACKS: dict[str, tuple[tuple[str, int], ...]] = {
    "ugl": (("rare", 1), ("uncommon", 2), ("common", 6), ("land", 1)),                      # 10 cards
    "unh": (("rare", 1), ("uncommon", 3), ("common", 10), ("land", 1)),                     # 15
    "ust": (("rare", 1), ("uncommon", 3), ("common", 8), ("contraption", 2), ("land", 1)),  # 15
    "und": (("rare", 1), ("uncommon", 3), ("common", 10), ("land", 1)),                     # 15
    "unf": (("rare", 1), ("uncommon", 3), ("common", 7), ("attraction", 2), ("land", 1)),   # 14
}
STICKER_SETS = {"unf": "sunf"}  # a set whose packs each hold a sticker sheet -> the sheets' set code
SLOT_TYPES = ("Contraption", "Attraction")  # card subtypes with booster slots (and decks) of their own


def pack_kind(info: dict[str, Any]) -> str:
    """"play" for sets sold in play boosters, else "classic" (Beta's 15-card packs: 1 rare, 3 uncommons, 11 commons)."""
    return "play" if info.get("released_at", "") >= PLAY_BOOSTERS_FROM else "classic"


def pick_latest(sets: list[dict[str, Any]], count: int, today: date) -> list[dict[str, Any]]:
    """The ``count`` newest paper expansions released by ``today``, newest first."""
    released = [s for s in sets
                if s.get("set_type") in DRAFT_SET_TYPES and not s.get("digital")
                and s.get("released_at") and s["released_at"] <= today.isoformat()]
    released.sort(key=lambda s: s["released_at"], reverse=True)
    return released[:count]


def latest_sets(client: httpx.Client, count: int = 3, today: date | None = None) -> list[dict[str, Any]]:
    """Scryfall's set objects for the ``count`` newest released expansions."""
    resp = client.get("https://api.scryfall.com/sets")
    resp.raise_for_status()
    return pick_latest(resp.json()["data"], count, today or date.today())


def _number(card: dict[str, Any]) -> int | None:
    """A plain collector number ("123"), or None for numbers like "123a" or "★1"."""
    return int(card["collector_number"]) if re.fullmatch(r"\d+", card["collector_number"]) else None


def _prefix(card: dict[str, Any]) -> int | None:
    """The number of a plain or lettered print ("123" or "123a" -> 123); None for "123★" and the like."""
    m = re.fullmatch(r"(\d+)[a-z]?", card["collector_number"])
    return int(m.group(1)) if m else None


def _variant_key(card: dict[str, Any]) -> tuple[int, str]:
    return (_prefix(card) or 0, card["name"])


def booster_pool(prints: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """A set's booster cards (numbered below its first basic land) and one print of each basic land.

    Lettered prints ("3a", "3b"...) are kept when the card has no plain-numbered print: they are the
    booster card's variants (see :func:`variant_groups`); beside a plain print a lettered one is a promo."""
    basics = [p for p in prints if "Basic Land" in p.get("type_line", "") and _number(p) is not None]
    if not basics:
        raise ValueError(f"no basic lands in set {prints[0]['set'] if prints else '?'}: can't find its main run")
    first_basic = min(_number(p) for p in basics)
    run = [p for p in prints if (n := _prefix(p)) is not None and n < first_basic]
    plain = {_variant_key(p) for p in run if _number(p) is not None}
    main = sorted((p for p in run if _number(p) is not None or _variant_key(p) not in plain),
                  key=lambda p: (_prefix(p), p["collector_number"]))
    lands: dict[str, dict[str, Any]] = {}
    for p in sorted(basics, key=_number):
        if p["name"] in BASIC_NAMES:
            lands.setdefault(p["name"], p)
    return main, [lands[n] for n in BASIC_NAMES if n in lands]


def variant_groups(main: list[dict[str, Any]]) -> list[int]:
    """Per print of a booster pool, its variant group: prints of one card under one number ("3a".."3d")
    share a group (numbered from 1, in pool order); a card with a single print gets 0."""
    counts: dict[tuple[int, str], int] = {}
    for p in main:
        counts[_variant_key(p)] = counts.get(_variant_key(p), 0) + 1
    ids: dict[tuple[int, str], int] = {}
    out = []
    for p in main:
        key = _variant_key(p)
        if counts[key] > 1:
            ids.setdefault(key, len(ids) + 1)
        out.append(ids.get(key, 0))
    return out


def slot_of(card: dict[str, Any]) -> str:
    """"contraption" / "attraction" for the cards with booster slots of their own, else ""."""
    subtypes = card.get("type_line", "").partition("—")[2].split()
    return next((t.lower() for t in SLOT_TYPES if t in subtypes), "")


def expand_un(codes: list[str]) -> list[str]:
    """Set codes with "un" replaced by every Un-set (``UN_SETS``)."""
    return [c for code in codes for c in (UN_SETS if code == "un" else (code,))]


def fetch_set_prints(client: httpx.Client, code: str) -> list[dict[str, Any]]:
    """Every print of a set (all pages of a Scryfall search)."""
    url: str | None = "https://api.scryfall.com/cards/search"
    params: dict[str, str] | None = {"q": f"e:{code}", "unique": "prints", "order": "set"}
    prints: list[dict[str, Any]] = []
    while url:
        resp = client.get(url, params=params)
        for wait in SEARCH_RETRY_S:  # Scryfall answers 429 when searches come too fast
            if resp.status_code != 429:
                break
            time.sleep(float(resp.headers.get("Retry-After") or wait))
            resp = client.get(url, params=params)
        resp.raise_for_status()
        body = resp.json()
        prints += body["data"]
        url, params = body.get("next_page"), None
        time.sleep(SEARCH_DELAY_S)
    return prints


def load_set(client: httpx.Client, info: dict[str, Any]) -> Cube:
    """A set as a draftable ``Cube`` (``booster=True``): its booster cards (with their variant groups and
    slots), then its basic lands, then its sticker sheets (Unfinity)."""
    code = info["code"]
    main, basics = booster_pool(fetch_set_prints(client, code))
    cards: list[Card] = [replace(card_from_scryfall(p), slot=slot_of(p), group=g,
                                 lights=tuple(p.get("attraction_lights") or ()))
                         for p, g in zip(main, variant_groups(main), strict=True)]
    cards += [card_from_scryfall(p) for p in basics]
    if code in STICKER_SETS:
        cards += [replace(card_from_scryfall(p), slot="sticker") for p in fetch_set_prints(client, STICKER_SETS[code])]
    slots = UN_PACKS.get(code, ())
    return Cube(f"set-{code}", info["name"], cards, booster=True, pack="slots" if slots else pack_kind(info),
                slots=slots)
