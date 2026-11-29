"""Assemble the Tabletop Simulator save file (JSON) for the duel draft table."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from datetime import datetime
from importlib import resources
from typing import Any

from draft_duel import zones
from draft_duel.models import Card, Cube, Sheet, SheetSlot, Token
from draft_duel.props import merge as merge_props
from draft_duel.seats import DUEL, Table
from draft_duel.sheets import COLS, PER_SHEET, ROWS
from draft_duel.tokens import token_faces

SAVE_NAME = DUEL.name
FRONT_SHEET_BASE = 1
TOKEN_SHEET_BASE = 301  # card fronts take 1..300 (cubes, basics, sets)
BACK_SHEET_BASE = 401
BOOSTER_SIZES = {"play": 14, "classic": 15}  # cards per pack by kind (booster.lua builds them)
CUBE_GUID = "c00001"
HAND_GUIDS = {"White": "a00001", "Red": "a00002", "Green": "a00003", "Blue": "a00004"}


def assign_slots(cards: list[Card]) -> tuple[list[SheetSlot], list[SheetSlot | None]]:
    """Place every front face, then every back face, onto numbered sheets."""
    fronts = [SheetSlot(FRONT_SHEET_BASE + i // PER_SHEET, i % PER_SHEET) for i in range(len(cards))]
    backs: list[SheetSlot | None] = []
    n = 0
    for card in cards:
        if card.back is None:
            backs.append(None)
        else:
            backs.append(SheetSlot(BACK_SHEET_BASE + n // PER_SHEET, n % PER_SHEET))
            n += 1
    return fronts, backs


CUBE_Y = 2.01  # the cube deck's centre resting on Table_RPG's felt (seen in TTS); lower starts it inside the table


def _transform(x: float = 0, y: float = 1, z: float = 0, ry: float = 0, rz: float = 0,
               sx: float = 1, sy: float = 1, sz: float = 1) -> dict[str, float]:
    return {"posX": x, "posY": y, "posZ": z, "rotX": 0, "rotY": ry, "rotZ": rz,
            "scaleX": sx, "scaleY": sy, "scaleZ": sz}


def deck_entry(sheet: Sheet, back_url: str) -> dict[str, Any]:
    """A ``CustomDeck`` entry for one of our sheets."""
    return {"FaceURL": sheet.url, "BackURL": back_url, "NumWidth": COLS, "NumHeight": ROWS,
            "BackIsHidden": True, "UniqueBack": False, "Type": 0}


def card_note(card: Card, basic: bool = False, booster: bool = False) -> str:
    """GMNotes payload the script reads: id, mana value, land and basic-land flags, and color identity
    (WUBRG letters; the eight-player save's CPU drafters follow it). A set's cards (``booster``) also
    carry their rarity, and its basic lands are flagged basic: the script builds play boosters from them;
    a ranked set card carries ``pick``, its 17lands stack rank (1 = the set's best), for the CPU drafters,
    and a card with a booster slot of its own (Contraption, Attraction) its ``slot``, a variant its ``group``.
    A sticker sheet is no drafted card: its note is ``{"slot": "sticker", "sheet": <name>}`` (no ``id``)."""
    if booster and card.slot == "sticker":
        return json.dumps({"slot": "sticker", "sheet": card.front.name})
    note = {"id": card.scryfall_id, "cmc": card.cmc, "land": card.is_land, "basic": basic or (booster and card.basic),
            "colors": card.colors}
    if booster:
        note["rarity"] = card.rarity
        if card.pick is not None:
            note["pick"] = card.pick
        if card.slot:
            note["slot"] = card.slot
        if card.group:
            note["group"] = card.group
        if card.lights:
            note["lights"] = list(card.lights)
    return json.dumps(note)


def _card_object(guid: str, name: str, text: str, note: str, slot: SheetSlot,
                 sheets: dict[int, Sheet], back_url: str) -> dict[str, Any]:
    return {
        "GUID": guid,
        "Name": "Card",
        "Transform": _transform(rz=180),
        "Nickname": name,
        "Description": text,
        "GMNotes": note,
        "CardID": slot.card_id,
        "CustomDeck": {str(slot.sheet_id): deck_entry(sheets[slot.sheet_id], back_url)},
        "HideWhenFaceDown": True,
        "Hands": True,
        "Tooltip": True,
        "Sticky": False,  # picking a card up never drags the cards resting on it
    }


def build_cube_deck(cards: list[Card], fronts: Sequence[SheetSlot], backs: Sequence[SheetSlot | None],
                    sheets: dict[int, Sheet], back_url: str, name: str = "Cube",
                    first_index: int = 0, x: float = -6, booster: bool = False) -> dict[str, Any]:
    """The face-down cube deck; double-faced cards carry their back as state 2.

    ``first_index`` offsets the card GUIDs so several cubes in one save never share one;
    ``x`` places it on the middle line (the four-player table keeps it in the very middle);
    ``booster``: a set's deck, whose GMNotes carry rarities (see :func:`card_note`).
    """
    contained = []
    for i, (card, front, back) in enumerate(zip(cards, fronts, backs, strict=True), first_index):
        note = card_note(card, booster=booster)
        obj = _card_object(f"{0xd00000 + i:06x}", card.front.name, card.front.text, note, front, sheets, back_url)
        if card.back is not None and back is not None:
            obj["States"] = {"2": _card_object(f"{0xe00000 + i:06x}", card.back.name, card.back.text,
                                               note, back, sheets, back_url)}
        contained.append(obj)
    return {
        "GUID": CUBE_GUID,
        "Name": "Deck",
        "Transform": _transform(x=x, y=CUBE_Y, ry=180, rz=180),
        "Nickname": name,
        "Description": f"{len(cards)} cards",
        "DeckIDs": [s.card_id for s in fronts],
        # Only this cube's sheets, so TTS doesn't fetch the other cubes' images.
        "CustomDeck": {str(i): deck_entry(sheets[i], back_url) for i in sorted({s.sheet_id for s in fronts})},
        "ContainedObjects": contained,
        "HideWhenFaceDown": True,
        "Hands": False,
    }


def basic_land_objects(basics: list[Card], slots: Sequence[SheetSlot], sheets: dict[int, Sheet],
                       back_url: str) -> list[dict[str, Any]]:
    """One card object per basic land, for the deck editor's bottomless land bags."""
    return [
        _card_object(f"{0xf00000 + i:06x}", b.front.name, b.front.text, card_note(b, basic=True),
                     slot, sheets, back_url)
        for i, (b, slot) in enumerate(zip(basics, slots, strict=True))
    ]


def assign_token_slots(tokens: list[Token]) -> list[tuple[SheetSlot, SheetSlot | None]]:
    """(front, back) slot per token on the token sheets, in :func:`token_faces` order."""
    slots = [SheetSlot(TOKEN_SHEET_BASE + i // PER_SHEET, i % PER_SHEET)
             for i in range(len(token_faces(tokens)))]
    out: list[tuple[SheetSlot, SheetSlot | None]] = []
    n_backs = 0
    for i, token in enumerate(tokens):
        back = None
        if token.back_url:
            back = slots[len(tokens) + n_backs]
            n_backs += 1
        out.append((slots[i], back))
    return out


def token_objects(tokens: list[Token], sheets: dict[int, Sheet], back_url: str) -> dict[str, dict[str, Any]]:
    """Spawnable card data per token label; double-faced tokens carry their back as state 2.

    GMNotes ``{"token": label}`` lets the script find a token it made (and
    keeps tokens out of the deck editor, which looks for ``id``).
    """
    out = {}
    for i, (token, (front, back)) in enumerate(zip(tokens, assign_token_slots(tokens), strict=True)):
        note = json.dumps({"token": token.label})
        obj = _card_object(f"{0xa10000 + i:06x}", token.label, token.text, note, front, sheets, back_url)
        if back is not None:
            obj["States"] = {"2": _card_object(f"{0xa20000 + i:06x}", token.label, token.text, note,
                                               back, sheets, back_url)}
        out[token.label] = obj
    return out


def _zones(table: Table = DUEL) -> list[dict[str, Any]]:
    """Hand zones for every seat, past its pick grid (the Lua script also puts them there on load).

    Picks are kept private per card with ``setInvisibleTo`` rather than with
    hidden zones, which TTS renders as solid colored blocks.
    """
    return [
        {"GUID": HAND_GUIDS[s.color], "Name": "HandTrigger", "FogColor": s.color,
         "Transform": _transform(x=s.x, z=s.side * table.hand_d, y=4, ry=0 if s.side < 0 else 180,
                                 sx=table.hand_w, sy=5, sz=4)}
        for s in table.seats
    ]


def lua_long_string(text: str) -> str:
    """``text`` as a Lua long string (``[==[...]==]``), with enough ``=`` that the text can't end it."""
    level = 2
    while f"]{'=' * level}]" in text:
        level += 1
    eq = "=" * level
    return f"[{eq}[{text}]{eq}]"


def _json(value: Any) -> str:
    """JSON for a script header, with non-ASCII text left as itself. TTS's Lua JSON.decode turns a
    backslash-u escape into the UTF-8 bytes as separate characters (seen in TTS: an em dash in a token's
    type line showed as three letters), but copies the character itself fine."""
    return json.dumps(value, ensure_ascii=False)


def _lua_str(text: str) -> str:
    """A short Lua string literal (a key, an id, a label): JSON's escapes are Lua's, bar \\u."""
    out = json.dumps(text, ensure_ascii=False)
    if "\\u" in out:
        raise ValueError(f"no Lua escape for a control character in {text!r}")
    return out


def _lua_value(value: Any) -> str:
    """Small JSON-like data as a Lua table constructor (MoonSharp compiles it; nothing is decoded)."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return "nil"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return _lua_str(value)
    if isinstance(value, dict):
        return "{ " + ", ".join(f"[{_lua_str(k)}] = {_lua_value(v)}" for k, v in value.items()) + " }"
    return "{ " + ", ".join(_lua_value(v) for v in value) + " }"


CARD_INFO_KEYS = ("id", "rarity", "land", "basic", "slot", "group", "sheet")  # what the script indexes a deck's cards by


def split_deck(deck: dict[str, Any]) -> tuple[str, list[str], list[dict[str, Any]]]:
    """A deck as the script holds it: the deck without its cards (JSON), each card's JSON, and each
    card's GMNotes fields in ``CARD_INFO_KEYS``.

    TTS's Lua ``JSON.decode`` is very slow (seen in TTS: 16 s for a 198 KB set, the game frozen), so
    the script never decodes a deck: it joins the strings back into one for ``spawnObjectJSON`` and
    spawns a card's copy from its own string, finding cards by the info tables."""
    shell = {k: v for k, v in deck.items() if k != "ContainedObjects"}
    cards = deck.get("ContainedObjects", [])
    infos = []
    for card in cards:
        try:
            note = json.loads(card.get("GMNotes") or "{}")
        except ValueError:
            note = {}
        infos.append({k: note[k] for k in CARD_INFO_KEYS if isinstance(note, dict) and k in note})
    return _json(shell), [_json(c) for c in cards], infos


def deck_headers(cube_decks: dict[str, dict[str, Any]]) -> str:
    """``CUBE_DECKS`` (key -> the deck without its cards, JSON), ``CUBE_CARDS`` (key -> each card's
    JSON, in deck order) and ``CUBE_INFOS`` (key -> each card's id / rarity / land / basic)."""
    parts = {key: split_deck(deck) for key, deck in cube_decks.items()}
    shells = ", ".join(f"[{_lua_str(k)}] = {lua_long_string(s)}" for k, (s, _, _) in parts.items())
    cards = ", ".join(f"[{_lua_str(k)}] = {{ {', '.join(lua_long_string(c) for c in cs)} }}"
                      for k, (_, cs, _) in parts.items())
    infos = ", ".join(f"[{_lua_str(k)}] = {_lua_value(i)}" for k, (_, _, i) in parts.items())
    return f"CUBE_DECKS = {{ {shells} }}\nCUBE_CARDS = {{ {cards} }}\nCUBE_INFOS = {{ {infos} }}\n"


def token_headers(tokens: dict[str, Any]) -> str:
    """``TOKEN_CARDS`` (label -> the token's card JSON, spawned with ``spawnObjectJSON``) and
    ``TOKEN_MAKERS`` (card id -> labels). Not one JSON header: decoding ~100 KB took ~4 s of every load."""
    cards = ", ".join(f"[{_lua_str(label)}] = {lua_long_string(_json(data))}"
                      for label, data in tokens.get("tokens", {}).items())
    return f"TOKEN_CARDS = {{ {cards} }}\nTOKEN_MAKERS = {_lua_value(tokens.get('makers', {}))}\n"


def global_lua(basic_lands: list[dict[str, Any]] | None = None,
               tokens: dict[str, Any] | None = None,
               mats: list[dict[str, str]] | None = None,
               cubes: list[dict[str, Any]] | None = None,
               cube_decks: dict[str, dict[str, Any]] | None = None,
               zones: dict[str, Any] | None = None,
               table: Table = DUEL,
               stickers: dict[str, Any] | None = None) -> str:
    """The Global script: data headers, rules engine, then the table adapter.

    ``tokens`` is ``{"tokens": {label: card data}, "makers": {card id: [label, ...]}}``;
    ``mats`` is ``[{"name": ..., "url": ...}, ...]``; ``cubes`` is
    ``[{"key", "name", "count"}, ...]`` and ``cube_decks`` maps each key to its
    deck's save data, which the script spawns (``spawnObjectJSON``) at Start Draft
    (:func:`deck_headers`). Nothing big is ever ``JSON.decode``d: it is far too slow in TTS.
    ``zones`` is the zone board (``zones.LAYOUT`` plus its image ``url``); without it
    the game has no board, only the default library spot. ``table`` gives the seats
    (``SEATS_JSON``, with the draft format for tables that have one); both rules engines and the CPU
    drafter are included and the seat count picks one. ``stickers`` (Unfinity's sticker sheets, see
    ``stickers.sticker_header``) becomes the ``STICKERS`` table; ``unsets.lua`` (Un-set play: stickers,
    Attractions, Contraptions) comes last.
    """
    pkg = resources.files("draft_duel") / "lua"
    header = (f"BASIC_LANDS_JSON = {lua_long_string(_json(basic_lands or []))}\n"
              + token_headers(tokens or {"tokens": {}, "makers": {}})
              + f"MATS_JSON = {lua_long_string(_json(mats or []))}\n"
              f"CUBES_JSON = {lua_long_string(_json(cubes or []))}\n"
              f"ZONES_JSON = {lua_long_string(_json(zones or {}))}\n"
              f"SEATS_JSON = {lua_long_string(_json(table.script_header()))}\n"
              + f"STICKERS = {_lua_value(stickers or {})}\n"
              + deck_headers(cube_decks or {}))
    return (header + (pkg / "draft_core.lua").read_text(encoding="utf-8") + "\n"
            + (pkg / "queue_draft.lua").read_text(encoding="utf-8") + "\n"
            + (pkg / "bot_drafter.lua").read_text(encoding="utf-8") + "\n"
            + (pkg / "booster.lua").read_text(encoding="utf-8") + "\n"
            + (pkg / "table.lua").read_text(encoding="utf-8") + "\n"
            + (pkg / "unsets.lua").read_text(encoding="utf-8"))


def cube_pickers(cubes: Sequence[dict[str, Any]], colors: Sequence[str] = DUEL.colors) -> str:
    """Per-seat cube pickers: a mid-screen list of the cubes, shown only to that seat."""
    if any(c in cube["name"] for cube in cubes for c in '<>&"'):
        raise ValueError("cube names must not need XML escaping (TTS shows entities literally)")
    if len(cubes) < 2:
        return ""
    row = 56 if len(cubes) <= 8 else 40  # a long list (the 8P save's sets) gets slimmer rows to fit the screen
    height = 100 + len(cubes) * (row + 10)
    title = "Choose the cube or set" if any(c.get("booster") for c in cubes) else "Choose the cube"

    def label(cube: dict[str, Any]) -> str:
        if cube.get("booster"):
            kind = "play boosters" if cube.get("kind", "play") == "play" else f'{cube.get("pack", 15)}-card boosters'
            return f'{cube["name"]}  (set: {kind})'
        return f'{cube["name"]}  ({cube["count"]} cards)'

    panels = []
    for color in colors:
        rows = "".join(
            f'<Button id="cubePick_{color}_{i}" onClick="onCubePick" preferredHeight="{row}" '
            f'fontSize="{20 if row == 56 else 17}" '
            f'textColor="#FFFFFF" colors="#283593|#3949AB|#1A237E|#555555">{label(cube)}</Button>'
            for i, cube in enumerate(cubes, 1))
        panels.append(
            f'<Panel id="cubePicker_{color}" visibility="{color}" active="false" rectAlignment="MiddleCenter" '
            f'width="560" height="{height}" color="#101018F2">'
            '<VerticalLayout padding="16 16 12 16" spacing="10" childForceExpandHeight="false">'
            '<HorizontalLayout preferredHeight="36" spacing="10" childForceExpandWidth="false">'
            '<Text fontSize="22" color="#FFFFFF" alignment="MiddleLeft" flexibleWidth="1">' + title + '</Text>'
            f'<Button id="cubeClose_{color}" preferredWidth="110" fontSize="16" onClick="onCubeButton" '
            'textColor="#FFFFFF" colors="#37474F|#455A64|#263238|#555555">Close</Button>'
            '</HorizontalLayout>' + rows + '</VerticalLayout></Panel>')
    return "\n".join(panels)


def _mat_cell(color: str, index: int, name: str, image: str | None) -> str:
    """One picker cell: a thumbnail button (index 0 = no playmat) and the mat's name."""
    if image:
        button = (f'<Button id="matPick_{color}_{index}" onClick="onMatPick" image="{image}" preferredHeight="84" '
                  'colors="#FFFFFF|#E0E0E0|#BDBDBD|#555555"></Button>')
    else:
        button = (f'<Button id="matPick_{color}_{index}" onClick="onMatPick" preferredHeight="84" fontSize="18" '
                  'textColor="#FFFFFF" colors="#37474F|#455A64|#263238|#555555">No playmat</Button>')
    return (f'<Panel><VerticalLayout spacing="2">{button}'
            f'<Text preferredHeight="24" fontSize="15" color="#FFFFFF">{name}</Text></VerticalLayout></Panel>')


def mat_pickers(mats: Sequence[dict[str, str]], colors: Sequence[str] = DUEL.colors) -> str:
    """Per-seat playmat pickers: a mid-screen grid of thumbnails, shown only to that seat.

    Thumbnail ``i`` (1-based, ``MATS_JSON`` order) is the custom UI asset ``matthumb<i>``.
    """
    if any(c in m["name"] for m in mats for c in '<>&"'):
        raise ValueError("playmat names must not need XML escaping (TTS shows entities literally)")
    rows = (len(mats) + 1 + 3) // 4  # four thumbnails per row, plus "None"
    height = 90 + rows * 122
    panels = []
    for color in colors:
        cells = [_mat_cell(color, 0, "None", None)]
        cells += [_mat_cell(color, i, m["name"], f"matthumb{i}") for i, m in enumerate(mats, 1)]
        panels.append(
            f'<Panel id="matPicker_{color}" visibility="{color}" active="false" rectAlignment="MiddleCenter" '
            f'width="1000" height="{height}" color="#101018F2">'
            '<VerticalLayout padding="16 16 12 16" spacing="10" childForceExpandHeight="false">'
            '<HorizontalLayout preferredHeight="36" spacing="10" childForceExpandWidth="false">'
            '<Text fontSize="22" color="#FFFFFF" alignment="MiddleLeft" flexibleWidth="1">Choose your playmat</Text>'
            f'<Button id="matClose_{color}" preferredWidth="110" fontSize="16" onClick="onMatButton" '
            'textColor="#FFFFFF" colors="#37474F|#455A64|#263238|#555555">Close</Button>'
            '</HorizontalLayout>'
            '<GridLayout cellSize="230 112" spacing="10 10" constraint="FixedColumnCount" constraintCount="4">'
            + "".join(cells) + '</GridLayout></VerticalLayout></Panel>')
    return "\n".join(panels)


def global_xml(mats: Sequence[dict[str, str]] = (), cubes: Sequence[dict[str, Any]] = (),
               colors: Sequence[str] = DUEL.colors) -> str:
    """The Global UI (status bar, buttons, per-seat prompts, playmat and cube pickers) for the ``colors`` seats.

    Each ``<!--SEAT-->`` ... ``<!--/SEAT-->`` block of ui.xml is repeated per seat with ``{seat}`` = its color.
    """
    xml = (resources.files("draft_duel") / "lua" / "ui.xml").read_text(encoding="utf-8")
    xml = re.sub(r"<!--SEAT-->\n(.*?)<!--/SEAT-->\n",
                 lambda m: "".join(m.group(1).replace("{seat}", c) for c in colors), xml, flags=re.DOTALL)
    return (xml.replace("<!--MAT_PICKERS-->", mat_pickers(mats, colors))
            .replace("<!--CUBE_PICKERS-->", cube_pickers(cubes, colors)))


def ui_assets(mats: Sequence[dict[str, str]]) -> list[dict[str, Any]]:
    """Playmat thumbnails as custom UI images (``matthumb<i>``) for the pickers."""
    return [{"Type": 0, "Name": f"matthumb{i}", "URL": m["thumb"]} for i, m in enumerate(mats, 1) if m.get("thumb")]


def build_save(cubes: list[Cube], sheets: dict[int, Sheet], back_url: str,
               basics: list[Card] | None = None, tokens: list[Token] | None = None,
               makers: dict[str, list[str]] | None = None,
               mats: list[dict[str, str]] | None = None,
               zones_url: str | None = None, table_url: str | None = None,
               props: list[dict[str, Any]] | None = None, table: Table = DUEL,
               sets: Sequence[Cube] = (), stickers: dict[str, Any] | None = None,
               sprockets_url: str | None = None) -> dict[str, Any]:
    """The complete save: table, zones, cube deck, scripts and UI.

    The first cube is on the table when the save loads; every cube's deck is also
    embedded in the script so players can switch before the draft starts. Cards
    take the front sheets cube by cube, then the basic lands. Tokens have their
    own sheets; ``makers`` maps card id -> token labels it makes. ``mats`` lists
    the playmats players can choose (``name``, image ``url`` and ``thumb``);
    ``zones_url`` is the zone board image (see ``zones.py``); ``table_url`` the
    table top (see ``tabletop.py``), on TTS's custom rectangle table (without it, ``Table_RPG``);
    ``props`` are extra objects for the table's ends (see ``props.py``). ``table`` is the
    seating (``seats.DUEL``, ``seats.FOUR`` for the four-player queue draft, or ``seats.EIGHT`` for the
    eight-player booster draft with CPU drafters); ``mats``
    and ``table_url`` must be drawn for it. ``sets`` (``Cube`` with ``booster``, the eight-player save
    only) are offered after the cubes, with their pack kind and size (``BOOSTER_SIZES``); their cards take the front sheets after the basics, so the saves
    without sets keep the same slots.
    """
    if not cubes:
        raise ValueError("a save needs at least one cube")
    basics = basics or []
    all_cards = [c for cube in cubes for c in cube.cards]
    set_cards = [c for s in sets for c in s.cards]
    fronts, backs = assign_slots(all_cards + basics + set_cards)
    if fronts and fronts[-1].sheet_id >= TOKEN_SHEET_BASE:
        raise ValueError("too many cards: front sheets would overlap the token sheets")
    decks: dict[str, dict[str, Any]] = {}
    start = 0
    for cube in cubes:
        end = start + len(cube.cards)
        decks[cube.key] = build_cube_deck(cube.cards, fronts[start:end], backs[start:end], sheets, back_url,
                                          cube.name, first_index=start, x=-6 if table is DUEL else 0)
        start = end
    start = len(all_cards) + len(basics)
    for s in sets:
        end = start + len(s.cards)
        decks[s.key] = build_cube_deck(s.cards, fronts[start:end], backs[start:end], sheets, back_url, s.name,
                                       first_index=start, x=-6 if table is DUEL else 0, booster=True)
        start = end
    cube_list = [{"key": c.key, "name": c.name, "count": len(c.cards)} for c in cubes]
    cube_list += [{"key": s.key, "name": s.name, "count": len(s.cards), "booster": True, "kind": s.pack,
                   "pack": sum(n for _, n in s.slots) if s.slots else BOOSTER_SIZES[s.pack],
                   **({"slots": [list(slot) for slot in s.slots]} if s.slots else {})} for s in sets]
    lands = basic_land_objects(basics, fronts[len(all_cards):len(all_cards) + len(basics)], sheets, back_url)
    token_data = {"tokens": token_objects(tokens or [], sheets, back_url), "makers": makers or {}}
    zone_layout = {**zones.layout_for(table.mat_w), "url": zones_url} if zones_url else None
    if zone_layout is not None and sprockets_url:
        zone_layout["sprockets"] = {**zones.SPROCKETS, "url": sprockets_url}  # Unstable's Contraption strip
    return {
        "SaveName": table.name,
        "GameMode": table.name,
        "Date": datetime.now().strftime("%m/%d/%Y %I:%M:%S %p"),
        "VersionNumber": "",
        "GameType": "Card Game",
        "GameComplexity": "",
        "Tags": [],
        "Gravity": 0.5,
        "PlayArea": 0.5,
        "Table": "Table_Custom" if table_url else "Table_RPG",
        **({"TableURL": table_url} if table_url else {}),
        "Sky": "Sky_Museum",
        "Note": "",  # no on-screen notes panel: the status bar and buttons say what to do
        "Rules": "",
        "TabStates": {},
        "Hands": {"Enable": True, "DisableUnused": False, "Hiding": 0},
        "LuaScript": global_lua(lands, token_data, mats, cube_list, decks, zone_layout, table, stickers),
        "LuaScriptState": "",
        "XmlUI": global_xml(mats or [], cube_list, table.colors),
        "CustomUIAssets": ui_assets(mats or []),
        # No cube deck on the table: the script spawns the chosen one at Start Draft (table.lua
        # spawnCube), so loading the save fetches no card sheets (a cube's 23 full-size sheets made
        # TTS hang for a long time on load). Props never take a GUID a cube deck will use.
        "ObjectStates": merge_props([*_zones(table)], props or [], reserved=list(decks.values())),
    }
