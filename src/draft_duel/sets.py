"""Magic sets drafted from play boosters (the eight-player save only).

``latest_sets`` asks Scryfall for the newest released expansions, so a rebuild
picks up a new set the day Scryfall lists it. A set's booster pool is its main
numbered run: every print numbered below its first basic land. (Scryfall's
``booster`` flag is false for every print of recent sets, and the showcase,
borderless and extended-art variants are numbered after the basics.) The set's
own basic lands come along for the land slot.
"""

from __future__ import annotations

import re
import time
from datetime import date
from typing import Any

import httpx

from draft_duel.models import Card, Cube
from draft_duel.sources import card_from_scryfall

DEFAULT_SETS = ("latest:3", "leb")  # the newest three expansions, then Limited Edition Beta
DRAFT_SET_TYPES = ("expansion",)  # draft sets; core sets are expansions now, masters/commander sets are not drafted
BASIC_NAMES = ("Plains", "Island", "Swamp", "Mountain", "Forest")
SEARCH_DELAY_S = 0.5            # between search pages: Scryfall limits /cards/search more than other calls
SEARCH_RETRY_S = (2, 5, 15, 30)  # waits after a 429 (Retry-After wins when Scryfall sends it)
PLAY_BOOSTERS_FROM = "2024-02-09"  # Murders at Karlov Manor: the first set sold in play boosters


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


def booster_pool(prints: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """A set's booster cards (numbered below its first basic land) and one print of each basic land."""
    basics = [p for p in prints if "Basic Land" in p.get("type_line", "") and _number(p) is not None]
    if not basics:
        raise ValueError(f"no basic lands in set {prints[0]['set'] if prints else '?'}: can't find its main run")
    first_basic = min(_number(p) for p in basics)
    main = sorted((p for p in prints if (n := _number(p)) is not None and n < first_basic), key=_number)
    lands: dict[str, dict[str, Any]] = {}
    for p in sorted(basics, key=_number):
        if p["name"] in BASIC_NAMES:
            lands.setdefault(p["name"], p)
    return main, [lands[n] for n in BASIC_NAMES if n in lands]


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
    """A set as a draftable ``Cube`` (``booster=True``): its booster cards, then its basic lands."""
    main, basics = booster_pool(fetch_set_prints(client, info["code"]))
    cards: list[Card] = [card_from_scryfall(p) for p in main + basics]
    return Cube(f"set-{info['code']}", info["name"], cards, booster=True, pack=pack_kind(info))
