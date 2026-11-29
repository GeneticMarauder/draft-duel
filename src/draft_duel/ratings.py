"""17lands pick orders for the 8P save's Magic sets: a stack rank the CPU drafters follow.

17lands (https://www.17lands.com) publishes per-card draft data for the sets drafted on
MTG Arena. Its ratings page hides averages and win rates until a card has thousands of
games, which a new set doesn't (Reality Fracture had none two weeks in), but it always
gives the raw counts: how often drafters saw a card in a pack and how often they took it.
So the stack rank is the card's **pick rate**, picks / times seen, summed over every
draft format (``DRAFT_FORMATS``) and pulled toward the set's average by ``PRIOR_SEEN``
sightings, so a card seen three times and taken three times doesn't top the list.
A card 17lands never saw ranks as an average card; basic lands are not ranked.

A set with too little data (``MIN_SET_PICKS``: The Hobbit, not on Arena; Beta) gets no
ranks, and its CPUs draft by colors alone, as before. Each build fetches the data again,
so the ranks sharpen as a set is played.

Each ranked card gets ``Card.pick``: 1 for the set's best card down to ~0 for its worst
(its place in the stack, ``1 - (rank - 1) / n``), written to GMNotes as ``pick``.
"""

from __future__ import annotations

import time
from dataclasses import replace
from datetime import date

import httpx

from draft_duel.models import Card, Cube

RATINGS_URL = "https://www.17lands.com/card_ratings/data"
DRAFT_FORMATS = ("PremierDraft", "QuickDraft", "TradDraft", "PickTwoDraft")
FIRST_DATE = "2020-01-01"   # 17lands counts from start_date; this is before any set we draft
REQUEST_DELAY_S = 1.0       # between requests: one per format per set, politely spaced
PRIOR_SEEN = 20             # sightings of an average card added to each card's own counts
MIN_SET_PICKS = 1000        # fewer picks recorded for the whole set: no ranks


Counts = dict[str, tuple[int, int]]  # card name -> (times seen in a pack, times picked)


def fetch_counts(client: httpx.Client, code: str, today: date | None = None) -> Counts:
    """Seen and picked counts per card name for set ``code``, summed over ``DRAFT_FORMATS``.

    A format 17lands can't answer is skipped with a warning (the build carries on)."""
    counts: dict[str, list[int]] = {}
    end = (today or date.today()).isoformat()
    for fmt in DRAFT_FORMATS:
        try:
            resp = client.get(RATINGS_URL, params={"expansion": code.upper(), "format": fmt,
                                                   "start_date": FIRST_DATE, "end_date": end})
            resp.raise_for_status()
            rows = resp.json()
        except (httpx.HTTPError, ValueError) as err:
            print(f"  17lands {code.upper()} {fmt}: no data ({type(err).__name__})")
            rows = []
        for row in rows:
            seen_picked = counts.setdefault(row["name"], [0, 0])
            seen_picked[0] += row.get("seen_count") or 0
            seen_picked[1] += row.get("pick_count") or 0
        time.sleep(REQUEST_DELAY_S)
    return {name: (seen, picked) for name, (seen, picked) in counts.items()}


def _names(card: Card) -> tuple[str, ...]:
    """The names 17lands may list a card under: "Front // Back", then the front face's."""
    if card.back is None:
        return (card.front.name,)
    return (f"{card.front.name} // {card.back.name}", card.front.name)


def card_counts(card: Card, counts: Counts) -> tuple[int, int]:
    """A card's (seen, picked) counts, (0, 0) if 17lands doesn't list it."""
    for name in _names(card):
        if name in counts:
            return counts[name]
    return (0, 0)


def rank_cards(cards: list[Card], counts: Counts) -> list[Card]:
    """``cards`` with ``pick`` set from the 17lands pick rates (basics and too little data: unset)."""
    ranked = [c for c in cards if not c.basic]
    own = [card_counts(c, counts) for c in ranked]
    total_seen = sum(seen for seen, _ in own)
    total_picked = sum(picked for _, picked in own)
    if total_picked < MIN_SET_PICKS or total_seen == 0:
        return list(cards)
    average = total_picked / total_seen  # the set's average pick rate (its basics left out)

    def rate(card: Card) -> float:
        seen, picked = card_counts(card, counts)
        return (picked + PRIOR_SEEN * average) / (seen + PRIOR_SEEN)

    ranked.sort(key=rate, reverse=True)
    n = len(ranked)
    pick = {c.scryfall_id: round(1 - i / n, 4) for i, c in enumerate(ranked)}
    return [replace(c, pick=pick[c.scryfall_id]) if c.scryfall_id in pick else c for c in cards]


def rank_set(client: httpx.Client, cube: Cube) -> Cube:
    """A set (``Cube`` with ``booster``) with its cards stack-ranked from 17lands."""
    code = cube.key.removeprefix("set-")
    return replace(cube, cards=rank_cards(cube.cards, fetch_counts(client, code)))
