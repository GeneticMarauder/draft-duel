"""Plain data types shared by the builder stages."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Face:
    """One printed face of a card: what the player sees and hovers."""

    name: str
    text: str
    image_url: str


@dataclass(frozen=True)
class Card:
    """A cube card. ``back`` is set only for double-faced cards."""

    scryfall_id: str
    front: Face
    back: Face | None = None
    cmc: float = 0
    is_land: bool = False
    colors: str = ""   # color identity in WUBRG order ("" = colorless); CPU drafters read it
    rarity: str = ""   # Scryfall rarity (common, uncommon, rare, mythic); set boosters are built from it
    basic: bool = False  # a basic land
    token_ids: tuple[str, ...] = ()  # Scryfall ids of the tokens it makes (its "all_parts" tokens)
    pick: float | None = None  # a set card's 17lands stack rank, 1 = best (ratings.py); CPU drafters follow it
    slot: str = ""     # a set card with a booster slot of its own: "contraption", "attraction" or "sticker"
    group: int = 0     # variants of one booster card share a group (Unstable's lettered prints); 0 = none
    lights: tuple[int, ...] = ()  # an Attraction's lit-up numbers (Scryfall attraction_lights): a roll visits it


@dataclass(frozen=True)
class Cube:
    """A cube players can draft: ``key`` identifies it in the save, ``name`` is shown in game.

    ``booster`` marks a Magic set drafted from boosters: ``cards`` holds one copy of each card
    (and the set's basic lands), and the script opens packs of copies by rarity (``booster.lua``).
    ``pack`` is the booster kind: "play" (14 cards, today's sets), "classic" (15: 1 rare, 3 uncommons,
    11 commons; sets from before play boosters, such as Beta) or "slots", whose contents ``slots`` lists
    as (slot, count) pairs (the Un-sets: ``sets.UN_PACKS``).
    """

    key: str
    name: str
    cards: list[Card]
    booster: bool = False
    pack: str = "play"
    slots: tuple[tuple[str, int], ...] = ()


@dataclass(frozen=True)
class Token:
    """A token (or emblem / marker card) and the names of the cube cards that make it.

    ``label`` is unique per token ("Cat 1/1 White") and is what players see in
    the right-click menu. ``back_url`` is set only for double-faced tokens.
    """

    label: str
    text: str
    front_url: str
    back_url: str | None = None
    makers: tuple[str, ...] = ()


@dataclass(frozen=True)
class SheetSlot:
    """Where one face lives on a Tabletop Simulator deck sheet."""

    sheet_id: int
    index: int

    @property
    def card_id(self) -> int:
        """TTS CardID: sheet id * 100 + position on the sheet."""
        return self.sheet_id * 100 + self.index


@dataclass(frozen=True)
class Sheet:
    """A rendered deck sheet image and its public URL."""

    sheet_id: int
    filename: str
    url: str
