"""Runs the real Lua (rules engine + table adapter) under lupa with a mocked TTS API."""

from __future__ import annotations

import itertools
import json
from importlib import resources
from pathlib import Path
from typing import Any

import pytest

from lupa import LuaRuntime

from draft_duel import zones
from draft_duel.seats import DUEL, FOUR, Table
from draft_duel.tts_save import deck_headers, token_headers

LUA_DIR = resources.files("draft_duel") / "lua"
MOCK = Path(__file__).parent / "lua" / "tts_mock.lua"


def _to_py(value: Any) -> Any:
    if hasattr(value, "items") and type(value).__name__ == "_LuaTable":
        d = {k: _to_py(v) for k, v in value.items()}
        if d and all(isinstance(k, int) for k in d) and sorted(d) == list(range(1, len(d) + 1)):
            return [d[i] for i in range(1, len(d) + 1)]
        return d
    return value


DECODE_LIMIT = 20_000  # TTS's JSON.decode does ~12 KB/s (seen: 16 s for 198 KB, the game frozen)


def _small(text: str) -> str:
    """The script may only JSON.decode small strings (GMNotes, saved state, short headers)."""
    assert len(text) < DECODE_LIMIT, f"the script decoded {len(text)} bytes of JSON: it would freeze TTS"
    return text


def install_deck(lua: LuaRuntime, key: str, deck: dict) -> None:
    """Adds (or replaces) one cube's or set's deck in the script's headers, as the build writes it."""
    lua.execute(" ".join([
        "local D, C, I = CUBE_DECKS, CUBE_CARDS, CUBE_INFOS;",
        deck_headers({key: deck}).replace("\n", " "),
        "for k, v in pairs(CUBE_DECKS) do D[k] = v end",
        "for k, v in pairs(CUBE_CARDS) do C[k] = v end",
        "for k, v in pairs(CUBE_INFOS) do I[k] = v end",
        "CUBE_DECKS, CUBE_CARDS, CUBE_INFOS = D, C, I",
    ]))


def make_lua(with_table: bool = False, table: Table = DUEL) -> LuaRuntime:
    lua = LuaRuntime(unpack_returned_tuples=True)
    lua.execute((LUA_DIR / "draft_core.lua").read_text(encoding="utf-8"))
    lua.execute((LUA_DIR / "queue_draft.lua").read_text(encoding="utf-8"))
    lua.execute((LUA_DIR / "bot_drafter.lua").read_text(encoding="utf-8"))
    lua.execute((LUA_DIR / "booster.lua").read_text(encoding="utf-8"))
    if with_table:
        lua.execute(MOCK.read_text(encoding="utf-8"))
        g = lua.globals()
        g.JSON = lua.table(
            encode=lambda t: json.dumps(_to_py(t)),
            decode=lambda s: lua.table_from(json.loads(_small(s)), recursive=True),
        )
        g.MockJSON = lua.table(decode=lambda s: lua.table_from(json.loads(s), recursive=True))
        g.BASIC_LANDS_JSON = json.dumps([
            {"Name": "Card", "Nickname": n,
             "GMNotes": json.dumps({"id": n, "cmc": 0, "land": True, "basic": True})}
            for n in ("Plains", "Island", "Swamp", "Mountain", "Forest")
        ])
        lua.execute(token_headers(TOKENS))
        g.MATS_JSON = json.dumps([{"name": n, "url": f"https://h/{n}.jpg"} for n in ("Volcano", "Aurora")])
        g.ZONES_JSON = json.dumps({**zones.layout_for(table.mat_w), "url": "https://h/zones.jpg"})
        if table is not DUEL:
            g.SEATS_JSON = json.dumps(table.script_header())
        g.CUBES_JSON = json.dumps([{"key": k, "name": n, "count": c} for k, n, c in CUBES])
        lua.execute(deck_headers({k: {"Name": "Deck", "Nickname": n, "ContainedObjects": [{}] * c}
                                  for k, n, c in CUBES}))
        # One chunk, as in the save: unsets.lua uses table.lua's locals.
        lua.execute((LUA_DIR / "table.lua").read_text(encoding="utf-8") + "\n"
                    + (LUA_DIR / "unsets.lua").read_text(encoding="utf-8"))
    return lua


# The save's cubes: the first (515 cards, like Mock.setup(515)'s deck) is on the table at load.
CUBES = [("lsv", "LSV Cube", 515), ("vintage", "MTGO Vintage Cube", 540)]


# Two token-making cards: "maker1" makes Treasure and Goblin Shaman, "maker2" the Monarch.
TOKENS = {
    "tokens": {label: {"Name": "Card", "Nickname": label, "GMNotes": json.dumps({"token": label})}
               for label in ("Treasure", "Goblin Shaman 2/2 Red", "The Monarch")},
    "makers": {"maker1": ["Treasure", "Goblin Shaman 2/2 Red"], "maker2": ["The Monarch"]},
}


# ------------------------------------------------------------------ rules engine


def new_core(lua: LuaRuntime, first: str = "White"):
    return lua.eval('function(first) return DraftCore.new({colors={"White","Red"}, firstStarter=first}) end')(first)


def pick(core, color, card_id):
    """Call DraftCore:pick and normalise its return to (actions, error)."""
    res = core.pick(core, color, card_id)
    if isinstance(res, tuple):
        return res
    return res, None


class FakeTable:
    """Plays the adapter's role for the pure engine: deals ids into the pack."""

    def __init__(self, core) -> None:
        self.core = core
        self.next_id = 0
        self.dealt = 0
        self.deal_log: list[tuple[str, int]] = []

    def run(self, actions) -> None:
        for a in _to_py(actions):
            if a["type"] == "deal":
                self.deal_log.append((a["to"], a["count"]))
                for _ in range(a["count"]):
                    self.next_id += 1
                    self.dealt += 1
                    self.core.addToPack(self.core, f"c{self.next_id}")


def test_full_draft_follows_pick_order_and_counts() -> None:
    lua = make_lua()
    core = new_core(lua, "White")
    table = FakeTable(core)
    table.run(core.start(core))

    order: list[str] = []
    while not core.finished:
        picker = core.picker(core)
        pack = list(_to_py(core.pack))
        assert len(pack) == 5, "every pick is made from 5 cards"
        order.append(picker)
        actions, err = pick(core, picker, pack[0])
        assert err is None
        table.run(actions)

    assert core.pickCount(core, "White") == 48
    assert core.pickCount(core, "Red") == 48
    assert table.dealt == 24 * 8 == 192
    assert len(_to_py(core.discards)) == 24 * 4
    # Pack 1 starts with White (W R R W), pack 2 with Red (R W W R), and so on.
    assert order[:8] == ["White", "Red", "Red", "White", "Red", "White", "White", "Red"]
    assert len(order) == 96


def test_rejects_out_of_turn_and_foreign_cards() -> None:
    lua = make_lua()
    core = new_core(lua, "Red")
    table = FakeTable(core)
    table.run(core.start(core))
    card = _to_py(core.pack)[0]

    actions, err = pick(core, "White", card)
    assert actions is None and "Red's pick" in err
    actions, err = pick(core, "Red", "not-a-card")
    assert actions is None and "not in the current pack" in err


def test_refuses_pick_until_pack_is_refilled() -> None:
    lua = make_lua()
    core = new_core(lua)
    table = FakeTable(core)
    table.run(core.start(core))
    pick(core, "White", _to_py(core.pack)[0])  # deliberately skip the refill deal
    actions, err = pick(core, "Red", _to_py(core.pack)[0])
    assert actions is None and "fill back up" in err


def test_serialize_restore_round_trip() -> None:
    lua = make_lua()
    core = new_core(lua)
    table = FakeTable(core)
    table.run(core.start(core))
    for _ in range(5):
        table.run(pick(core, core.picker(core), _to_py(core.pack)[0])[0])
    restored = lua.globals().DraftCore.restore(core.serialize(core))
    assert restored.status(restored) == core.status(core)
    assert restored.picker(restored) == core.picker(core)


# ------------------------------------------------------------------ table adapter


def _play(lua: LuaRuntime, picks: int) -> None:
    g = lua.globals()
    for _ in range(picks):
        holder = g.Mock.packHolder()
        cards = _lua_list(g.Mock.packCards(holder))
        assert len(cards) == 5, f"{holder} should hold a 5-card pack"
        g.onDraftButton(cards[0], holder)  # the on-card Draft button
        g.Mock.flush()


def _lua_list(t) -> list:
    return [t[i] for i in range(1, len(t) + 1)]


def test_table_adapter_runs_a_whole_draft() -> None:
    lua = make_lua(with_table=True)
    g = lua.globals()
    g.Mock.setup(515)
    g.onLoad("")
    g.Mock.flush()
    assert g.Mock.ui["startButton.active"] == "true"

    g.onStartClicked(g.Player.White)
    g.Mock.flush()
    assert g.Mock.ui["startButton.active"] == "false"
    for color in ("White", "Red"):
        cam = g.Player[color].camera
        assert cam is not None and cam.distance > 0
    assert g.Player.White.camera.position.z < 0 < g.Player.Red.camera.position.z

    # Each camera looks down at its own pack row; hand zones sit past the pick grid.
    grid_far_edge = g.PICK_GRID_Z + 3 * 3.06 * g.PICK_SCALE * 1.05 + 3.06 * g.PICK_SCALE / 2
    for color, hand_guid in (("White", "a00001"), ("Red", "a00002")):
        assert abs(g.Mock.objects[hand_guid].pos.z) > grid_far_edge
        cam = g.Player[color].camera
        assert abs(abs(cam.position.z) - g.PACK_ROW_Z) < 2

    holder = g.Mock.packHolder()
    other = "Red" if holder == "White" else "White"
    pack = _lua_list(g.Mock.packCards(holder))
    assert all(c.rot.z == 0 for c in pack), "pack cards are face-up for their holder"
    card = pack[0]
    card.menu[1].fn(other)  # opponent tries to draft from someone else's pack
    assert any("not yours" in m for m in _lua_list(g.Mock.messages))

    _play(lua, 96)
    assert g.Mock.ui["statusText"].startswith("Deck building")
    assert len(g.Mock.objects["c00001"].cards) == 515 - 192

    # When the draft ends, all 48 picks go into the deck columns (deck editor).
    picks = _deck_cards(g)
    white = [o for o in picks if o.pos.z < 0]
    red = [o for o in picks if o.pos.z > 0]
    assert len(white) == 48 and len(red) == 48
    assert g.Mock.ui["deckText_White"].startswith("Deck 48 ")
    assert not any(o.locked for o in picks), "cards can be dragged while deck building"
    for color, mine in (("White", white), ("Red", red)):
        other = "Red" if color == "White" else "White"
        for o in mine:
            assert o.scale.x == g.DECK_SCALE
            hidden_from = set(_lua_list(o.invisibleTo))
            assert other in hidden_from and "Grey" in hidden_from and color not in hidden_from


def test_table_adapter_survives_save_and_reload_mid_draft() -> None:
    lua = make_lua(with_table=True)
    g = lua.globals()
    g.Mock.setup(515)
    g.onLoad("")
    g.Mock.flush()
    g.onStartClicked(g.Player.Red)
    g.Mock.flush()
    _play(lua, 7)

    saved = g.onSave()
    for o in g.Mock.objects.values():  # a reload drops context menus
        o.menu = lua.table()
    g.onLoad(saved)
    g.Mock.flush()
    _play(lua, 96 - 7)
    assert g.Mock.ui["statusText"].startswith("Deck building")


def test_pack_is_laid_out_on_the_table_for_its_holder_only() -> None:
    lua = make_lua(with_table=True)
    g = lua.globals()
    g.Mock.setup(515)
    g.onLoad("")
    g.Mock.flush()
    g.onStartClicked(g.Player.White)
    g.Mock.flush()
    holder = g.Mock.packHolder()
    other = "Red" if holder == "White" else "White"
    pack = _lua_list(g.Mock.packCards(holder))
    assert len(pack) == 5
    # Side by side on the holder's pack row, face-up, enlarged, not overlapping.
    xs = sorted(c.pos.x for c in pack)
    card_w = 2.2 * g.PACK_SCALE
    assert all(b - a > card_w for a, b in itertools.pairwise(xs)), "pack cards overlap"
    assert abs(sum(xs) / 5) < 0.01, "pack row is centred"
    assert all(abs(abs(c.pos.z) - g.PACK_ROW_Z) < 0.01 and c.rot.z == 0 and c.locked for c in pack)
    # The opponent sees only card backs; the holder sees the faces.
    for c in pack:
        hidden = set(_lua_list(c.hiddenFrom))
        assert other in hidden and holder not in hidden
    # Pack row sits between the middle strip (cube, discard pile) and the pick grid.
    pack_far_edge = g.PACK_ROW_Z + 3.06 * g.PACK_SCALE / 2
    grid_near_edge = g.PICK_GRID_Z - 3.06 * g.PICK_SCALE / 2
    assert g.PACK_ROW_Z - 3.06 * g.PACK_SCALE / 2 > 3.06 / 2 and pack_far_edge < grid_near_edge


def test_ui_xml_is_well_formed_and_unescaped() -> None:
    import xml.etree.ElementTree as ET

    xml = (LUA_DIR / "ui.xml").read_text(encoding="utf-8")
    root = ET.fromstring(f"<root>{xml}</root>")
    ids = {el.get("id") for el in root.iter()}
    assert {"statusText", "startButton", "resetViewButton"} <= ids
    assert "&gt;" not in xml and "&lt;" not in xml  # TTS shows entities literally


def _start_vs_bot(lua: LuaRuntime) -> None:
    g = lua.globals()
    g.Mock.setup(515)
    g.Player.Red.seated = False
    g.onLoad("")
    g.Mock.flush()
    g.onStartClicked(g.Player.White)
    g.Mock.flush()  # if Red starts, the bot has already picked by now


def _human_picks(lua: LuaRuntime, n: int) -> None:
    g = lua.globals()
    for _ in range(n):
        assert g.Mock.packHolder() == "White", "between human picks the pack is always back with White"
        cards = _lua_list(g.Mock.packCards("White"))
        assert len(cards) == 5
        cards[0].menu[1].fn("White")  # right-click > Draft this card
        g.Mock.flush()


def test_empty_seat_is_drafted_by_a_bot() -> None:
    lua = make_lua(with_table=True)
    g = lua.globals()
    _start_vs_bot(lua)
    assert any("bot will draft" in m for m in _lua_list(g.Mock.messages))
    _human_picks(lua, 48)
    status = g.Mock.ui["statusText"]
    assert status.startswith("Deck building")
    assert g.Mock.ui["deckText_White"].startswith("Deck 48 ")


def test_bot_keeps_drafting_after_reload() -> None:
    lua = make_lua(with_table=True)
    g = lua.globals()
    _start_vs_bot(lua)
    _human_picks(lua, 5)
    saved = g.onSave()
    g.onLoad(saved)
    g.Mock.flush()
    _human_picks(lua, 43)
    assert g.Mock.ui["statusText"].startswith("Deck building")


def test_debug_command_prints_geometry() -> None:
    lua = make_lua(with_table=True)
    g = lua.globals()
    g.Mock.setup(515)
    g.onLoad("")
    g.Mock.flush()
    assert g.onChat("!draftdebug", g.Player.White) is False
    out = " | ".join(_lua_list(g.Mock.messages))
    assert "White hand" in out and "Red hand" in out and "feltY" in out and "MISSING" not in out


def test_picks_stay_invisible_to_opponent_after_reload() -> None:
    lua = make_lua(with_table=True)
    g = lua.globals()
    _start_vs_bot(lua)
    _human_picks(lua, 3)
    saved = g.onSave()
    for o in g.Mock.objects.values():  # simulate TTS forgetting visibility on reload
        o.invisibleTo = None
    g.onLoad(saved)
    g.Mock.flush()
    picks = [o for o in g.Mock.objects.values() if o.kind == "Card" and o.scale.x == g.PICK_SCALE]
    assert len(picks) >= 6  # the bot may have picked again after the reload
    assert all(o.invisibleTo is not None for o in picks)


def test_draftauto_command_finishes_the_draft_against_a_bot() -> None:
    lua = make_lua(with_table=True)
    g = lua.globals()
    _start_vs_bot(lua)
    assert g.onChat("!draftauto", g.Player.White) is False
    g.Mock.flush()
    assert g.Mock.ui["statusText"].startswith("Deck building")


# ------------------------------------------------------------------ deck editor


def _deck_cards(g) -> list:
    return [o for o in g.Mock.objects.values() if o.kind == "Card" and '"id"' in o.notes and abs(o.pos.z) > 1]


def _finished_vs_bot(lua: LuaRuntime):
    g = lua.globals()
    _start_vs_bot(lua)
    _human_picks(lua, 48)
    return g


def _owner_u(o) -> float:
    """x relative to White (negative = White's left = deck side)."""
    return o.pos.x


def test_deck_editor_sorts_picks_into_mana_value_columns() -> None:
    lua = make_lua(with_table=True)
    g = _finished_vs_bot(lua)
    white = [o for o in _deck_cards(g) if o.pos.z < 0]
    assert all(_owner_u(o) < g.SIDE_SPLIT_U for o in white), "every pick starts in the deck"
    # Random bot picks can leave a mana value empty, so check the grid, not the cards' extent.
    grid = [g.AREAS.main.u0 + c * g.AREAS.main.step for c in range(g.DECK_COLS)]
    assert abs(grid[0] + grid[-1]) < 0.01, "the deck's columns are centred on the middle of the table"
    assert all(any(abs(o.pos.x - x) < 0.01 for x in grid) for o in white), "every card sits in a column"
    by_x: dict[float, list] = {}
    for o in white:
        by_x.setdefault(round(o.pos.x, 2), []).append(o)
    for column in by_x.values():
        infos = [json.loads(o.notes) for o in column]
        keys = {"land" if i["land"] else min(int(i["cmc"]), 7) for i in infos}
        assert len(keys) == 1, "a column holds one mana value (or lands)"
        zs = sorted(abs(o.pos.z) for o in column)
        steps = [round(b - a, 2) for a, b in itertools.pairwise(zs)]
        assert all(step == g.DECK_CASCADE for step in steps), "cards cascade so each name shows"
    land_col = next(c for c in by_x.values() if json.loads(c[0].notes)["land"])
    assert max(o.pos.x for o in white) == land_col[0].pos.x, "lands are the rightmost deck column"


def test_dragging_to_the_sideboard_and_back_updates_counts() -> None:
    lua = make_lua(with_table=True)
    g = _finished_vs_bot(lua)
    card = next(o for o in _deck_cards(g) if o.pos.z < 0)
    card.setPosition(lua.table(x=12, y=2, z=-6))  # White drops it on their right: sideboard
    g.onObjectDrop("White", card)
    g.Mock.flush()
    assert card.pos.x > g.SIDE_SPLIT_U and card.pos.z < 0 and card.scale.x == g.AREAS.side.scale
    assert g.Mock.ui["deckText_White"].startswith("Deck 47 ") and g.Mock.ui["deckText_White"].endswith("Sideboard 1")
    card.setPosition(lua.table(x=-10, y=2, z=-6))  # and back into the deck
    g.onObjectDrop("White", card)
    g.Mock.flush()
    assert g.Mock.ui["deckText_White"].startswith("Deck 48 ") and g.Mock.ui["deckText_White"].endswith("Sideboard 0")


def _lands(g, color: str = "White") -> int:
    return int(g.Mock.ui[f"deckText_{color}"].split("+ ")[1].split(" lands")[0])


def test_land_buttons_add_and_remove_basics() -> None:
    lua = make_lua(with_table=True)
    g = _finished_vs_bot(lua)
    assert not [o for o in g.Mock.objects.values() if o.kind == "Infinite_Bag"], "no land bags on the table"
    lands_before = _lands(g)
    assert g.Mock.ui["land_White_Plains"] == "Plains  0"

    for _ in range(3):
        g.onLandClicked(g.Player.White, "-1", "land_White_Plains")  # left click adds
    g.Mock.flush()
    assert g.Mock.ui["deckText_White"].startswith("Deck 51 ") and _lands(g) == lands_before + 3
    assert g.Mock.ui["land_White_Plains"] == "Plains  3"
    plains = [o for o in g.Mock.objects.values() if o.kind == "Card" and o.name == "Plains"]
    assert len(plains) == 3 and all(o.pos.z < 0 and "Red" in set(_lua_list(o.invisibleTo)) for o in plains)
    land_col_x = max(o.pos.x for o in _deck_cards(g) if o.pos.z < 0 and o.pos.x < g.SIDE_SPLIT_U)
    assert all(o.pos.x == land_col_x for o in plains), "added to the Lands column"

    g.onLandClicked(g.Player.White, "-2", "land_White_Plains")  # right click removes
    g.Mock.flush()
    assert g.Mock.ui["land_White_Plains"] == "Plains  2" and g.Mock.ui["deckText_White"].startswith("Deck 50 ")

    g.onLandClicked(g.Player.Red, "-1", "land_White_Plains")  # someone else's button does nothing
    g.Mock.flush()
    assert g.Mock.ui["land_White_Plains"] == "Plains  2"


def test_a_basic_dragged_to_the_sideboard_is_removed() -> None:
    lua = make_lua(with_table=True)
    g = _finished_vs_bot(lua)
    g.onLandClicked(g.Player.White, "-1", "land_White_Island")
    g.Mock.flush()
    island = next(o for o in g.Mock.objects.values() if o.kind == "Card" and o.name == "Island")
    island.setPosition(lua.table(x=15, y=2, z=-8))
    g.onObjectDrop("White", island)
    g.Mock.flush()
    assert g.Mock.objects[island.guid] is None
    assert g.Mock.ui["land_White_Island"] == "Island  0" and g.Mock.ui["deckText_White"].endswith("Sideboard 0")


def test_cards_do_not_merge_into_piles_while_deck_building() -> None:
    lua = make_lua(with_table=True)
    g = _finished_vs_bot(lua)
    a, b = [o for o in _deck_cards(g) if o.pos.z < 0][:2]
    assert g.tryObjectEnterContainer(b, a) is False


def test_deck_editor_resumes_after_reload() -> None:
    lua = make_lua(with_table=True)
    g = _finished_vs_bot(lua)
    saved = g.onSave()
    g.onLoad(saved)
    g.Mock.flush()
    assert g.Mock.ui["statusText"].startswith("Deck building")
    assert g.Mock.ui["deckText_White"].startswith("Deck 48 ")


def test_deck_editor_cards_float_flat_in_cascade_order() -> None:
    lua = make_lua(with_table=True)
    g = _finished_vs_bot(lua)
    white = [o for o in _deck_cards(g) if o.pos.z < 0]
    assert all(o.use_gravity is False and o.rot.x == 0 and o.rot.z == 0 for o in white)
    assert all(o.sticky is False for o in white), "lifting a card must not drag the rest of its column"
    by_x: dict[float, list] = {}
    for o in white:
        by_x.setdefault(round(o.pos.x, 2), []).append(o)
    for column in by_x.values():
        # Each card nearer the player (further down the cascade) sits higher, so it is drawn on top.
        ordered = sorted(column, key=lambda o: abs(o.pos.z))
        heights = [o.pos.y for o in ordered]
        assert heights == sorted(heights) and len(set(heights)) == len(heights)


# ------------------------------------------------------------------ ready & play


def _move_to_sideboard(lua: LuaRuntime, g, cards: list) -> None:
    for c in cards:
        c.setPosition(lua.table(x=12, y=2, z=-6))
        g.onObjectDrop("White", c)
    g.Mock.flush()


def test_ready_refuses_a_deck_under_40_cards() -> None:
    lua = make_lua(with_table=True)
    g = _finished_vs_bot(lua)
    white = [o for o in _deck_cards(g) if o.pos.z < 0]
    _move_to_sideboard(lua, g, white[:9])  # 48 -> 39
    g.onReadyClicked(g.Player.White)
    g.Mock.flush()
    assert any("needs at least 40" in m for m in _lua_list(g.Mock.messages))
    assert g.Mock.ui["ready_White.active"] == "true", "still building"


def test_ready_builds_library_and_sideboard_then_sets_up_the_game() -> None:
    lua = make_lua(with_table=True)
    g = _finished_vs_bot(lua)
    white = [o for o in _deck_cards(g) if o.pos.z < 0]
    _move_to_sideboard(lua, g, white[:3])  # deck 45, sideboard 3
    g.onReadyClicked(g.Player.White)
    g.Mock.flush()

    decks = {o.name: o for o in g.Mock.objects.values() if o.kind == "Deck" and o.name.endswith(("library", "sideboard"))}
    assert set(decks) == {"White library", "White sideboard", "Red library"}, "the bot readied up too"
    lib, side = decks["White library"], decks["White sideboard"]
    assert len(_lua_list(lib.cards)) == 45 - 7 and lib.shuffled == 1
    assert len(_lua_list(side.cards)) == 3 and "Red" in set(_lua_list(side.invisibleTo))
    assert lib.pos.z < 0 and side.pos.z < 0
    assert g.Mock.dealt.White == 7 and g.Mock.dealt.Red == 7

    counters = [o for o in g.Mock.objects.values() if o.kind == "Counter"]
    assert sorted(c.name for c in counters) == ["Red life", "White life"]
    assert all(c.counterValue == 20 for c in counters)
    assert not [o for o in g.Mock.objects.values() if o.kind == "Infinite_Bag"], "land bags cleared away"
    assert abs(g.Mock.objects["c00001"].pos.x) > 20, "cube moved off the play area"
    middle = [o for o in g.Mock.objects.values()
              if o.kind in ("Deck", "Card") and abs(o.pos.z) < 2.5 and abs(o.pos.x) < 12]
    assert middle == [], "nothing is left in the middle"
    assert g.Mock.ui["statusPanel.active"] == "false", "the status bar is gone once the game starts"
    assert g.Mock.ui["deck_White.active"] == "false" and g.Mock.ui["ready_White.active"] == "false"


def test_deck_building_choices_survive_a_reload() -> None:
    lua = make_lua(with_table=True)
    g = _finished_vs_bot(lua)
    white = [o for o in _deck_cards(g) if o.pos.z < 0]
    _move_to_sideboard(lua, g, white[:5])
    saved = g.onSave()
    g.onLoad(saved)
    g.Mock.flush()
    assert g.Mock.ui["deckText_White"].startswith("Deck 43 ") and g.Mock.ui["deckText_White"].endswith("Sideboard 5")


def test_game_state_survives_a_reload() -> None:
    lua = make_lua(with_table=True)
    g = _finished_vs_bot(lua)
    g.onReadyClicked(g.Player.White)
    g.Mock.flush()
    saved = g.onSave()
    g.onLoad(saved)
    g.Mock.flush()
    assert g.Mock.ui["statusPanel.active"] == "false"
    assert len([o for o in g.Mock.objects.values() if o.kind == "Counter"]) == 2, "no duplicate counters"


# ------------------------------------------------------------------ privacy after moves


def _picks_of(g, color: str) -> list:
    sign = -1 if color == "White" else 1
    return [o for o in g.Mock.objects.values()
            if o.kind == "Card" and o.scale.x == g.PICK_SCALE and o.pos.z * sign > 0]


def _hidden_from_red(o) -> bool:
    return o.invisibleTo is not None and "Red" in set(_lua_list(o.invisibleTo))


def test_picks_moved_mid_draft_stay_hidden() -> None:
    lua = make_lua(with_table=True)
    g = lua.globals()
    _start_vs_bot(lua)
    _human_picks(lua, 4)
    card = _picks_of(g, "White")[0]
    card.invisibleTo = None  # TTS dropped the invisibility while it was held
    g.onObjectPickUp("White", card)
    assert _hidden_from_red(card)
    card.invisibleTo = None
    g.onObjectDrop("White", card)
    g.Mock.flush()
    assert _hidden_from_red(card)


def test_deck_editor_cards_moved_stay_hidden() -> None:
    lua = make_lua(with_table=True)
    g = _finished_vs_bot(lua)
    card = next(o for o in _deck_cards(g) if o.pos.z < 0)
    card.invisibleTo = None
    g.onObjectPickUp("White", card)
    assert _hidden_from_red(card)


def test_flipped_double_faced_pick_stays_hidden_and_tracked() -> None:
    lua = make_lua(with_table=True)
    g = lua.globals()
    _start_vs_bot(lua)
    _human_picks(lua, 2)
    old = _picks_of(g, "White")[0]
    flipped = g.Mock.newObject("flip01", "Card")  # TTS replaces the object on a state change
    flipped.pos = old.pos
    g.Mock.objects[old.guid] = None
    g.onObjectStateChange(flipped, old.guid)
    g.Mock.flush()
    assert _hidden_from_red(flipped)
    assert '"flip01"' in g.onSave(), "the pick list follows the flipped card"


def test_hide_command_rehides_everything() -> None:
    lua = make_lua(with_table=True)
    g = _finished_vs_bot(lua)
    white = [o for o in _deck_cards(g) if o.pos.z < 0]
    for o in white:
        o.invisibleTo = None
    assert g.onChat("!hide", g.Player.White) is False
    assert all(_hidden_from_red(o) for o in white)


# ------------------------------------------------------------------ tokens


def _maker(lua: LuaRuntime, guid: str, card_id: str, x: float, z: float):
    """A card that makes tokens appearing on the table (drawn, dealt or played)."""
    g = lua.globals()
    card = g.Mock.newObject(guid, "Card")
    card.notes = json.dumps({"id": card_id, "cmc": 2, "land": False, "basic": False})
    card.pos = lua.table(x=x, y=1.2, z=z)
    g.onObjectSpawn(card)
    g.Mock.flush()
    return card


def _tokens(g, label: str) -> list:
    return [o for o in g.Mock.objects.values() if o.kind == "Card" and json.loads(o.notes or "{}").get("token") == label]


def _in_game(lua: LuaRuntime):
    g = _finished_vs_bot(lua)
    g.onReadyClicked(g.Player.White)
    g.Mock.flush()
    return g


def test_right_click_creates_the_cards_tokens_beside_it() -> None:
    lua = make_lua(with_table=True)
    g = _in_game(lua)
    card = _maker(lua, "m00001", "maker1", x=0, z=-6)
    labels = [item.label for item in _lua_list(card.menu)]
    assert labels == ["Create Treasure", "Create Goblin Shaman 2/2 Red", "Put on bottom of library"]

    card.menu[1].fn("White")
    g.Mock.flush()
    (first,) = _tokens(g, "Treasure")
    assert first.name == "Treasure" and first.rot.z == 0, "face-up"
    assert first.pos.x > card.pos.x and abs(first.pos.z - card.pos.z) < 0.01, "first one on White's right"

    for _ in range(2):
        card.menu[1].fn("White")
    g.Mock.flush()
    treasures = _tokens(g, "Treasure")
    assert len(treasures) == 3
    _assert_no_overlap(g, [card, *treasures])

    plain = _maker(lua, "m00002", "not-a-maker", x=12, z=-6)
    assert [item.label for item in _lua_list(plain.menu)] == ["Put on bottom of library"], "no token entries"


def _assert_no_overlap(g, objs: list) -> None:
    for a, b in itertools.combinations(objs, 2):
        apart = abs(a.pos.x - b.pos.x) >= 2.2 or abs(a.pos.z - b.pos.z) >= 3.06
        assert apart, f"{a.name} at {a.pos.x:.1f},{a.pos.z:.1f} overlaps {b.name} at {b.pos.x:.1f},{b.pos.z:.1f}"


def test_tokens_never_land_on_other_cards_and_stay_on_your_battlefield() -> None:
    lua = make_lua(with_table=True)
    g = _in_game(lua)
    # A row of cards one card-width apart, like a real battlefield (the bug found in TTS).
    row = [_maker(lua, f"r{i:05d}", "maker1", x=-10 + 3 * i, z=-7) for i in range(7)]
    for card in row:
        card.menu[1].fn("White")
        card.menu[2].fn("White")
    g.Mock.flush()
    tokens = _tokens(g, "Treasure") + _tokens(g, "Goblin Shaman 2/2 Red")
    assert len(tokens) == 14
    _assert_no_overlap(g, row + tokens)
    assert all(1.8 <= -t.pos.z <= 16 and abs(t.pos.x) <= 29 for t in tokens), "on White's battlefield"


def test_tokens_from_a_card_in_hand_land_on_your_side() -> None:
    lua = make_lua(with_table=True)
    g = _in_game(lua)
    card = _maker(lua, "m00003", "maker1", x=0, z=19)  # in Red's hand
    card.menu[2].fn("Red")
    g.Mock.flush()
    (shaman,) = _tokens(g, "Goblin Shaman 2/2 Red")
    assert 1 < shaman.pos.z < 15, "on Red's battlefield, not in the hand"


def test_the_monarch_moves_instead_of_duplicating() -> None:
    lua = make_lua(with_table=True)
    g = _in_game(lua)
    white_card = _maker(lua, "m00004", "maker2", x=0, z=-6)
    red_card = _maker(lua, "m00005", "maker2", x=0, z=6)
    white_card.menu[1].fn("White")
    red_card.menu[1].fn("Red")
    g.Mock.flush()
    (monarch,) = _tokens(g, "The Monarch")
    assert monarch.pos.z > 0, "the Monarch moved to Red"


def test_no_token_menus_before_the_game_and_they_return_after_reload() -> None:
    lua = make_lua(with_table=True)
    g = lua.globals()
    _start_vs_bot(lua)
    early = _maker(lua, "m00006", "maker1", x=0, z=-6)
    assert len(_lua_list(early.menu)) == 0, "draft and deck-building menus are left alone"

    g = _in_game(make_lua(with_table=True))
    card = g.Mock.newObject("m00007", "Card")  # a reload drops every context menu
    card.notes = json.dumps({"id": "maker2", "cmc": 3, "land": False, "basic": False})
    saved = g.onSave()
    g.onLoad(saved)
    g.Mock.flush()
    assert [item.label for item in _lua_list(card.menu)] == ["Create The Monarch", "Put on bottom of library"]


# ------------------------------------------------------------------ booster tutor


def _booster(g) -> list:
    return sorted((o for o in g.Mock.objects.values() if o.kind == "Card" and len(o.buttons) > 0),
                  key=lambda o: o.pos.x)


def test_booster_tutor_opens_15_cards_and_puts_the_choice_in_hand() -> None:
    lua = make_lua(with_table=True)
    g = _in_game(lua)
    cube = g.Mock.objects["c00001"]
    before = len(cube.cards)
    tutor = _maker(lua, "bt0001", "booster-tutor-id", x=0, z=-19)  # in White's hand
    tutor.name = "Booster Tutor"
    g.onObjectSpawn(tutor)
    g.Mock.flush()
    assert [item.label for item in _lua_list(tutor.menu)] == ["Open a booster", "Put on bottom of library"]

    tutor.menu[1].fn("White")
    g.Mock.flush()
    pack = _booster(g)
    assert len(pack) == 15 and len(cube.cards) == before - 15
    assert all(c.locked and c.rot.z == 0 and abs(c.pos.z) < 0.01 for c in pack), "face-up row across the middle"
    assert all(b.pos.x - a.pos.x > 2.2 * g.BOOSTER_SCALE for a, b in itertools.pairwise(pack)), "no overlap"
    assert all(not c.hiddenFrom or len(_lua_list(c.hiddenFrom)) == 0 for c in pack), "revealed to everyone"
    assert [item.label for item in _lua_list(pack[0].menu)] == ["Take this card"], "no token menu on pack cards"

    tutor.menu[1].fn("Red")  # only one booster at a time
    pack[3].menu[1].fn("Red")  # and only the opener takes from it
    g.Mock.flush()
    assert len(_booster(g)) == 15

    chosen = pack[3]
    g.onBoosterTake(chosen, "White")
    g.Mock.flush()
    hand = {o.guid for o in _lua_list(g.Player.White.getHandObjects())}
    assert chosen.guid in hand and not chosen.locked and chosen.scale.x == 1
    assert len(cube.cards) == before - 1, "the other 14 go back into the (locked) cube"
    assert cube.locked, "the cube is locked again afterwards"
    assert _booster(g) == [] and any("takes" in m for m in _lua_list(g.Mock.messages))

    tutor.menu[1].fn("Red")  # a new booster can be opened afterwards
    g.Mock.flush()
    assert len(_booster(g)) == 15


def test_open_booster_survives_a_reload() -> None:
    lua = make_lua(with_table=True)
    g = _in_game(lua)
    tutor = _maker(lua, "bt0002", "booster-tutor-id", x=0, z=-6)
    tutor.name = "Booster Tutor"
    g.onObjectSpawn(tutor)
    g.Mock.flush()
    tutor.menu[1].fn("Red")
    g.Mock.flush()
    saved = g.onSave()
    for o in g.Mock.objects.values():  # a reload drops buttons and menus
        o.buttons = lua.table()
        o.menu = lua.table()
    g.onLoad(saved)
    g.Mock.flush()
    pack = _booster(g)
    assert len(pack) == 15
    pack[0].menu[1].fn("Red")
    g.Mock.flush()
    assert pack[0].guid in {o.guid for o in _lua_list(g.Player.Red.getHandObjects())}


# ------------------------------------------------------------------ next game


def _click_next_game(g, color: str = "White") -> None:
    g.onNextGameClicked(g.Player[color])
    g.onNextGameClicked(g.Player[color])  # the second click confirms
    g.Mock.flush()


def test_next_game_returns_every_card_for_sideboarding_and_drops_booster_picks() -> None:
    lua = make_lua(with_table=True)
    g = _finished_vs_bot(lua)
    white = [o for o in _deck_cards(g) if o.pos.z < 0]
    _move_to_sideboard(lua, g, white[:3])  # deck 45, sideboard 3
    g.onReadyClicked(g.Player.White)
    g.Mock.flush()
    assert g.Mock.ui["nextGameButton.active"] == "true"
    cube = g.Mock.objects["c00001"]

    # Mid-game: a card on the battlefield, a token beside it, and a Booster Tutor pick in hand.
    lib = next(o for o in g.Mock.objects.values() if o.kind == "Deck" and o.name == "White library")
    played = lib.takeObject(lua.table(position=lua.table(x=0, y=1, z=-6)))
    g.createToken("White", "Treasure", played)
    g.openBooster("White")
    g.Mock.flush()
    pick = _booster(g)[0]
    g.onBoosterTake(pick, "White")
    g.Mock.flush()
    assert pick.guid in {o.guid for o in _lua_list(g.Player.White.getHandObjects())}
    cube_before = len(cube.cards)

    g.onNextGameClicked(g.Player.White)
    g.onNextGameClicked(g.Player.White)
    # While cards are on their way back they must not merge into piles (found in TTS).
    in_hand = _lua_list(g.Player.White.getHandObjects())
    assert g.tryObjectEnterContainer(in_hand[0], played) is False
    g.Mock.flush()
    assert g.Mock.ui["statusText"].startswith("Sideboarding for game 2")
    assert g.Mock.ui["deckText_White"].startswith("Deck 45 ") and g.Mock.ui["deckText_White"].endswith("Sideboard 3")
    assert g.Mock.ui["deckText_Red"].startswith("Deck 48 ")
    assert g.Mock.objects[pick.guid] is None and len(cube.cards) == cube_before + 1, "the pick went back to the cube"
    assert _tokens(g, "Treasure") == [], "tokens are removed"
    assert not [o for o in g.Mock.objects.values() if o.kind == "Counter"], "life counters are removed"
    assert not [o for o in g.Mock.objects.values() if o.kind == "Deck" and o.guid != "c00001"
                and o.name.endswith(("library", "sideboard"))], "libraries and sideboards are emptied"
    mine = [o for o in _deck_cards(g) if o.pos.z < 0]
    assert len(mine) == 48 and all(not o.locked and _hidden_from_red(o) for o in mine)
    assert g.Mock.ui["nextGameButton.active"] == "false" and g.Mock.ui["ready_White.active"] == "true"

    saved = g.onSave()  # a reload during sideboarding keeps the game number
    g.onLoad(saved)
    g.Mock.flush()
    assert g.Mock.ui["statusText"].startswith("Sideboarding for game 2")

    g.onReadyClicked(g.Player.White)  # game 2 starts as before
    g.Mock.flush()
    assert g.Mock.dealt.White == 14 and g.Mock.ui["statusPanel.active"] == "false"
    assert len([o for o in g.Mock.objects.values() if o.kind == "Counter"]) == 2


def test_next_game_needs_a_confirming_second_click() -> None:
    lua = make_lua(with_table=True)
    g = _in_game(lua)
    g.onNextGameClicked(g.Player.White)
    g.Mock.flush()  # the confirmation times out
    g.onNextGameClicked(g.Player.White)
    assert g.Mock.ui["nextGameButton.text"] == "Click again to confirm"
    assert g.Mock.ui["statusPanel.active"] == "false", "still playing after single clicks"


# ------------------------------------------------------------------ playmats


def _mats(g) -> list:
    return [o for o in g.Mock.objects.values() if o.kind == "Custom_Tile" and "playmat" in o.name]


def _pick(g, color: str, index: int, as_color: str | None = None) -> None:
    """Opens the seat's picker with its button, then clicks thumbnail ``index`` (0 = None)."""
    player = g.Player[as_color or color]
    g.onMatButton(player, "-1", f"matButton_{color}")
    g.onMatPick(player, "-1", f"matPick_{color}_{index}")
    g.Mock.flush()


def test_players_choose_replace_and_remove_their_playmat() -> None:
    lua = make_lua(with_table=True)
    g = lua.globals()
    g.Mock.setup(515)
    g.onLoad("")
    g.Mock.flush()
    assert g.Mock.ui["matButton_White.text"] == "Playmat: None"

    g.onMatButton(g.Player.White, "-1", "matButton_White")
    assert g.Mock.ui["matPicker_White.active"] == "true", "the button opens the picker"
    g.onMatPick(g.Player.White, "-1", "matPick_White_1")  # Volcano
    g.Mock.flush()
    assert g.Mock.ui["matPicker_White.active"] == "false", "picking closes it"
    assert g.Mock.ui["matButton_White.text"] == "Playmat: Volcano"
    (mat,) = _mats(g)
    assert mat.custom.image == "https://h/Volcano.jpg" and mat.name == "White playmat: Volcano"
    assert mat.pos.z < 0 and mat.locked and mat.interactable is False, "locked under White's half"
    assert mat.pos.y < 1.1, "flat on the felt, under the cards"
    assert mat.scale.x == mat.scale.z == 8, "2-unit-deep tile scaled to 16 deep (44 wide)"

    _pick(g, "White", 2)  # Aurora replaces Volcano, never stacks
    _pick(g, "Red", 1)
    assert sorted((m.name, m.pos.z > 0) for m in _mats(g)) == [
        ("Red playmat: Volcano", True), ("White playmat: Aurora", False)]

    _pick(g, "White", 1, as_color="Red")  # someone else's picker does nothing
    assert any(m.name == "White playmat: Aurora" for m in _mats(g))

    g.onMatButton(g.Player.White, "-1", "matButton_White")
    g.onMatButton(g.Player.White, "-1", "matClose_White")
    assert g.Mock.ui["matPicker_White.active"] == "false", "Close closes it"

    _pick(g, "White", 0)
    assert [m.name for m in _mats(g)] == ["Red playmat: Volcano"]
    assert g.Mock.ui["matButton_White.text"] == "Playmat: None"


def test_playmat_survives_a_reload_and_ignores_the_game() -> None:
    lua = make_lua(with_table=True)
    g = _in_game(lua)
    _pick(g, "White", 1)
    (mat,) = _mats(g)
    saved = g.onSave()
    mat.interactable = True  # TTS does not save this
    g.Mock.ui["matButton_White.text"] = "Playmat: None"  # nor the UI's labels
    g.onLoad(saved)
    g.Mock.flush()
    assert mat.interactable is False
    assert g.Mock.ui["matButton_White.text"] == "Playmat: Volcano", "the button shows the mat after a reload"
    _pick(g, "White", 2)  # the reloaded mat is still tracked
    assert [m.name for m in _mats(g)] == ["White playmat: Aurora"]

    g.onNextGameClicked(g.Player.White)
    g.onNextGameClicked(g.Player.White)
    g.Mock.flush()
    assert len(_mats(g)) == 1, "Next game leaves the playmat alone"


# ------------------------------------------------------------------ zones, draw, untap, dice


def _boards(g) -> dict:
    return {o.name: o for o in g.Mock.objects.values() if o.kind == "Custom_Tile" and o.name.endswith(" zones")}


def _library(g, color: str = "White"):
    return next(o for o in g.Mock.objects.values() if o.kind == "Deck" and o.name == f"{color} library")


def _button(board, label: str):
    return next(b for b in _lua_list(board.buttons) if b.label == label)


def _dice(g) -> list:
    return [o for o in g.Mock.objects.values() if o.kind.startswith("Die_")]


def test_each_seat_gets_a_zone_board_with_its_library_in_the_slot() -> None:
    lua = make_lua(with_table=True)
    g = _in_game(lua)
    boards = _boards(g)
    assert set(boards) == {"White zones", "Red zones"}
    white, red = boards["White zones"], boards["Red zones"]
    assert white.locked and white.custom.image == "https://h/zones.jpg"
    assert white.scale.z == zones.BOARD["h"] / 2, "a tile is 2 units deep at scale 1"
    # On each owner's right: +x for White (at -z), -x for Red.
    assert abs(white.pos.x - zones.BOARD["u"]) < 1e-6 and abs(white.pos.z + zones.BOARD["d"]) < 1e-6
    assert abs(red.pos.x + zones.BOARD["u"]) < 1e-6 and abs(red.pos.z - zones.BOARD["d"]) < 1e-6
    assert white.pos.y > 0.96 + g.MAT_THICKNESS, "on top of a playmat"
    assert [b.label for b in _lua_list(white.buttons)] == ["Untap", "Draw", "Mulligan", "Scry", "Surveil"]
    assert _button(white, "Draw").click_function == "onZoneDraw"
    for color, sign in (("White", 1), ("Red", -1)):
        lib = _library(g, color)
        assert abs(lib.pos.x - sign * zones.BOARD["u"]) < 1e-6
        assert abs(lib.pos.z + sign * zones.SLOTS["library"]["d"]) < 1e-6


def test_draw_button_draws_for_its_owner_until_the_library_is_empty() -> None:
    lua = make_lua(with_table=True)
    g = _in_game(lua)
    white = _boards(g)["White zones"]
    g.onZoneDraw(white, "Red")
    assert g.Mock.dealt.White == 7 and any("White's board" in m for m in _lua_list(g.Mock.messages))
    g.onZoneDraw(white, "White")
    assert g.Mock.dealt.White == 8 and len(_library(g).cards) == 48 - 8
    for _ in range(40):  # the last card is no longer a deck: it is found in the library slot
        g.onZoneDraw(white, "White")
    assert len(_lua_list(g.Player.White.getHandObjects())) == 48
    g.onZoneDraw(white, "White")
    assert any("library is empty" in m for m in _lua_list(g.Mock.messages))


def test_untap_button_straightens_only_your_tapped_cards() -> None:
    lua = make_lua(with_table=True)
    g = _in_game(lua)
    lib = _library(g)

    def played(x: float, z: float, yaw: float, flip: float = 0, locked: bool = False):
        card = lib.takeObject(lua.table(position=lua.table(x=x, y=1.2, z=z)))
        card.rot = lua.table(x=0, y=yaw, z=flip)
        card.locked = locked
        return card

    tapped = played(0, -6, 90)
    tapped_down = played(-4, -6, 270, flip=180)  # a face-down card (a morph) tapped the other way
    upright = played(4, -6, 180)
    theirs = played(0, 6, 90)  # tapped on Red's side
    booster = played(8, -1, 90, locked=True)
    g.onZoneUntap(_boards(g)["Red zones"], "White")  # not White's board: nothing happens
    assert tapped.rot.y == 90
    g.onZoneUntap(_boards(g)["White zones"], "White")
    assert (tapped.rot.y, tapped.rot.z) == (180, 0)
    assert (tapped_down.rot.y, tapped_down.rot.z) == (180, 180), "face-down stays face-down"
    assert upright.rot.y == 180 and theirs.rot.y == 90 and booster.rot.y == 90


def test_zone_boards_survive_a_reload_and_leave_for_sideboarding() -> None:
    lua = make_lua(with_table=True)
    g = _in_game(lua)
    saved = g.onSave()
    for board in _boards(g).values():
        board.buttons = lua.table()  # TTS does not save buttons
    g.onLoad(saved)
    g.Mock.flush()
    boards = _boards(g)
    assert len(boards) == 2 and all(len(_lua_list(b.buttons)) == 5 for b in boards.values())
    g.onZoneDraw(boards["White zones"], "White")
    assert g.Mock.dealt.White == 8, "the reloaded board still draws"

    _click_next_game(g)
    assert _boards(g) == {}, "the sideboard columns need that edge of the table"
    g.onReadyClicked(g.Player.White)
    g.Mock.flush()
    assert set(_boards(g)) == {"White zones", "Red zones"}


def test_tokens_are_not_created_on_a_zone_board() -> None:
    lua = make_lua(with_table=True)
    g = _in_game(lua)
    card = _maker(lua, "m00001", "maker1", x=16.6, z=-10)
    for _ in range(4):
        card.menu[1].fn("White")
    g.Mock.flush()
    b = zones.BOARD
    for t in _tokens(g, "Treasure"):
        clear = abs(t.pos.x - b["u"]) >= (b["w"] + 2.2) / 2 or abs(t.pos.z + b["d"]) >= (b["h"] + 3.06) / 2
        assert clear, f"token at {t.pos.x:.1f},{t.pos.z:.1f} is on the board"


def test_each_seat_has_its_dice_from_the_start_and_never_twice() -> None:
    lua = make_lua(with_table=True)
    g = lua.globals()
    g.Mock.setup(515)
    g.onLoad("")
    g.Mock.flush()
    dice = _dice(g)
    assert sorted(d.name for d in dice) == ["Red d20", "Red d6", "Red d6", "White d20", "White d6", "White d6"]
    white = [d for d in dice if d.name.startswith("White")]
    assert all(d.pos.z < -10 and d.pos.x < -22 for d in white), "White's left corner, off the playmat"
    assert all(d.tint.name == "White" for d in white)
    g.onLoad(g.onSave())
    g.Mock.flush()
    assert len(_dice(g)) == 6, "a reload keeps the same dice"


# ------------------------------------------------------------------ cubes


def _cube_decks(g) -> list:
    return [o for o in g.Mock.objects.values() if o.kind == "Deck" and o.cards is not None and len(o.cards) >= 300]


def _choose_cube(g, color: str, index: int, as_color: str | None = None) -> None:
    """Opens the seat's cube picker with its button, then clicks cube ``index`` (1-based)."""
    player = g.Player[as_color or color]
    g.onCubeButton(player, "-1", f"cubeButton_{color}")
    g.onCubePick(player, "-1", f"cubePick_{color}_{index}")
    g.Mock.flush()


def test_players_switch_the_cube_before_the_draft() -> None:
    lua = make_lua(with_table=True)
    g = lua.globals()
    g.Mock.setup(515)
    g.onLoad("")
    g.Mock.flush()
    assert g.Mock.ui["cubeButton_White.text"] == "Cube: LSV Cube"
    assert g.Mock.ui["cubeButton_Red.active"] == "true"
    assert "Cube: LSV Cube" in g.Mock.ui["statusText"]

    _choose_cube(g, "White", 2, as_color="Red")  # someone else's picker does nothing
    assert g.Mock.spawnedJSON is None and g.Mock.objects["c00001"] is not None

    assert g.Mock.objects["c00001"] is not None  # a save from before the cube was left out of saves
    g.onCubeButton(g.Player.White, "-1", "cubeButton_White")
    assert g.Mock.ui["cubePicker_White.active"] == "true", "the button opens the picker"
    g.onCubePick(g.Player.White, "-1", "cubePick_White_2")
    g.Mock.flush()
    assert g.Mock.ui["cubePicker_White.active"] == "false", "picking closes it"
    assert g.Mock.objects["c00001"] is None, "the old cube is gone"
    assert _cube_decks(g) == [] and g.Mock.spawnedJSON is None, "no deck yet: it comes at Start Draft"
    assert g.Mock.ui["cubeButton_Red.text"] == "Cube: MTGO Vintage Cube", "both seats see the new cube"
    assert any("White chose the MTGO Vintage Cube (540 cards)" in m for m in _lua_list(g.Mock.messages))

    _choose_cube(g, "Red", 2)  # already chosen: nothing to do
    assert g.Mock.spawnedJSON is None

    g.onStartClicked(g.Player.White)
    g.Mock.flush()
    assert g.Mock.spawnedJSON == 1
    (deck,) = _cube_decks(g)
    assert deck.interactable is False
    assert (deck.pos.x, deck.pos.y, deck.pos.z, deck.rot.y, deck.rot.z) == (-6, 2.01, 0, 180, 180),         "the cube's usual spot, face down"
    assert any("Bringing out MTGO Vintage Cube" in m for m in _lua_list(g.Mock.messages))
    assert g.Mock.ui["cubeButton_White.active"] == "false", "no switching once the draft starts"
    assert any("Drafting the MTGO Vintage Cube" in m for m in _lua_list(g.Mock.messages))
    g.switchCube("lsv", "Red")
    assert any("can't change once the draft has started" in m for m in _lua_list(g.Mock.messages))
    assert [d.guid for d in _cube_decks(g)] == [deck.guid]

    _play(lua, 96)
    assert g.Mock.ui["statusText"].startswith("Deck building")
    assert len(deck.cards) == 540 - 192, "the draft dealt from the chosen cube"


def test_chosen_cube_survives_a_reload_and_the_draft_continues_from_it() -> None:
    lua = make_lua(with_table=True)
    g = lua.globals()
    g.Mock.setup(515)
    g.onLoad("")
    g.Mock.flush()
    _choose_cube(g, "Red", 2)

    saved = g.onSave()
    g.Mock.ui["cubeButton_White.text"] = "Cube: ?"  # TTS does not save UI labels
    g.onLoad(saved)
    g.Mock.flush()
    assert g.Mock.ui["cubeButton_White.text"] == "Cube: MTGO Vintage Cube"

    g.onStartClicked(g.Player.Red)
    g.Mock.flush()
    (deck,) = _cube_decks(g)
    assert len(deck.cards) == 540 - 5, "the chosen cube came out at Start Draft (first pack dealt)"
    _play(lua, 7)
    saved = g.onSave()
    deck.interactable = True  # TTS does not save this
    for o in g.Mock.objects.values():
        o.menu = lua.table()
    g.onLoad(saved)
    g.Mock.flush()
    assert deck.interactable is False and [d.guid for d in _cube_decks(g)] == [deck.guid], "a reload finds the cube"
    _play(lua, 96 - 7)
    assert len(deck.cards) == 540 - 192


def test_switching_back_restores_the_first_cube() -> None:
    lua = make_lua(with_table=True)
    g = lua.globals()
    g.Mock.setup(515)
    g.onLoad("")
    g.Mock.flush()
    _choose_cube(g, "White", 2)
    _choose_cube(g, "White", 1)
    assert g.Mock.ui["cubeButton_White.text"] == "Cube: LSV Cube"
    g.onStartClicked(g.Player.White)
    g.Mock.flush()
    (deck,) = _cube_decks(g)
    assert len(deck.cards) == 515 - 5 and deck.name == "LSV Cube"


# ------------------------------------------------------------------ layout timing (seen in TTS)


def test_start_draft_works_before_the_delayed_layout_has_run() -> None:
    # In TTS, Start Draft was pressed while onLoad's delayed layout had not run: dealTo hit a nil layout.
    lua = make_lua(with_table=True)
    g = lua.globals()
    g.Mock.setup(515)
    g.onLoad("")
    g.onStartClicked(g.Player.White)  # before Mock.flush(): the 10-frame wait is still pending
    g.Mock.flush()
    holder = g.Mock.packHolder()
    assert len(_lua_list(g.Mock.packCards(holder))) == 5


def test_layout_ignores_a_cube_that_has_not_settled_onto_the_table() -> None:
    # A fresh save's cube was measured at y=1.2 (half inside the table), giving felt y=0.15.
    lua = make_lua(with_table=True)
    g = lua.globals()
    g.Mock.setup(515)
    g.Mock.objects["c00001"].pos.y = 1.2
    g.onLoad("")
    g.Mock.flush()
    g.onStartClicked(g.Player.White)
    g.Mock.flush()
    cards = _lua_list(g.Mock.packCards(g.Mock.packHolder()))
    assert all(c.pos.y > 0.96 for c in cards), "pack cards sit above the felt"
    dice = _dice(g)
    assert dice and all(d.pos.y > 0.96 for d in dice), "dice spawn above the felt"


def test_game_starts_when_cards_merge_into_piles_by_themselves() -> None:
    # Seen in TTS: the gathered cards merged into a deck as they landed, before the script
    # grouped them, so the piles were never named or recorded and nobody was dealt a hand.
    lua = make_lua(with_table=True)
    g = _finished_vs_bot(lua)
    white = [o for o in _deck_cards(g) if o.pos.z < 0]
    _move_to_sideboard(lua, g, white[:3])
    g.onReadyClicked(g.Player.White)
    for color, sign in (("White", 1), ("Red", -1)):  # TTS merges each library on landing
        spot = [o for o in g.Mock.objects.values() if o.kind == "Card"
                and abs(o.pos.x - sign * zones.BOARD["u"]) < 0.01 and abs(o.pos.z + sign * zones.SLOTS["library"]["d"]) < 0.01]
        assert len(spot) >= 40
        g.group(lua.table_from(spot))
    ready_at = g.Mock.now
    lua.execute("local start = startGame; startGame = function() Mock.startedAt = Mock.now; start() end")
    g.Mock.flush()
    names = {o.name for o in g.Mock.objects.values() if o.kind == "Deck"}
    assert {"White library", "White sideboard", "Red library"} <= names
    assert g.Mock.dealt.White == 7 and g.Mock.dealt.Red == 7
    assert len(_library(g).cards) == 45 - 7
    assert g.Mock.startedAt - ready_at < 2, "the game starts as soon as the piles have formed (TTS waited 10 s)"


def test_game_waits_for_slow_piles_before_dealing() -> None:
    # Seen in TTS (game 2): Red's 48 cards were still merging when the game started, so the
    # deal hit a partial pile (Red drew 2) and the library was never named.
    lua = make_lua(with_table=True)
    g = _finished_vs_bot(lua)
    g.Mock.groupLate = 30  # the cards stay loose for 3 seconds, then merge
    g.onReadyClicked(g.Player.White)
    g.Mock.flush()
    names = {o.name for o in g.Mock.objects.values() if o.kind == "Deck"}
    assert {"White library", "Red library"} <= names
    assert g.Mock.dealt.White == 7 and g.Mock.dealt.Red == 7
    assert len(_lua_list(g.Player.Red.getHandObjects())) == 7


def test_playmat_lies_on_the_felt_even_if_the_layout_was_measured_from_a_falling_cube() -> None:
    # Seen in TTS: after switching to the Vintage Cube the layout was measured while the new deck
    # was still dropping (felt read as 1.72), and the playmat picked next covered the pack and picks.
    lua = make_lua(with_table=True)
    g = lua.globals()
    g.Mock.setup(515)
    g.onLoad("")
    g.Mock.flush()
    g.Mock.objects["c00001"].pos.y = 2.77  # the switched-in deck spawns here and is still falling
    _choose_cube(g, "White", 2)
    _pick(g, "White", 1)
    (mat,) = _mats(g)
    assert abs(mat.pos.y - (0.96 + g.MAT_THICKNESS / 2)) < 0.02, f"mat at y={mat.pos.y:.2f}, above the cards"
    g.onStartClicked(g.Player.White)
    g.Mock.flush()
    cards = _lua_list(g.Mock.packCards(g.Mock.packHolder()))
    assert all(c.pos.y > mat.pos.y + g.MAT_THICKNESS / 2 for c in cards), "pack cards lie on top of the mat"


def test_a_new_or_switched_playmat_lifts_the_cards_it_would_cover() -> None:
    # Seen in TTS: a mat spawned where cards already lay (picked before the mat, or dropped to the
    # felt while a switched-out mat was destroyed) covered every one of them.
    lua = make_lua(with_table=True)
    g = lua.globals()
    g.Mock.setup(515)
    g.onLoad("")
    g.Mock.flush()

    def card(guid: str, z: float):
        c = g.Mock.newObject(guid, "Card")
        c.setPosition(lua.table_from({"x": 3, "y": 0.96 + 0.1, "z": z}))  # resting on the felt
        return c

    def bottom(c) -> float:
        return c.pos.y - c.getBounds().size.y / 2

    mine, theirs, in_hand = card("k00001", -9.8), card("k00002", 9.8), card("k00003", -20)
    _pick(g, "White", 1)
    (mat,) = _mats(g)
    top = mat.pos.y + g.MAT_THICKNESS
    assert bottom(mine) >= top, "the picked mat lifts White's card onto it"
    assert abs(theirs.pos.y - 1.06) < 1e-9 and abs(in_hand.pos.y - 1.06) < 1e-9, "only what the mat covers"

    g.onMatPick(g.Player.White, "-1", "matPick_White_2")  # switch to Aurora
    assert len(_mats(g)) == 2, "the old mat stays until the new one has loaded"
    g.Mock.flush()
    (mat,) = _mats(g)
    assert mat.name == "White playmat: Aurora" and bottom(mine) >= top

    mine.pos.y = 1.06  # a save made by the old script, with the card under the mat
    saved = g.onSave()
    g.onLoad(saved)
    g.Mock.flush()
    assert bottom(mine) >= top, "a reload puts buried cards back on the mat"


def test_switching_playmats_quickly_leaves_only_the_last_one() -> None:
    lua = make_lua(with_table=True)
    g = lua.globals()
    g.Mock.setup(515)
    g.onLoad("")
    g.Mock.flush()
    _pick(g, "White", 1)
    for index in (2, 1, 2):
        g.onMatPick(g.Player.White, "-1", f"matPick_White_{index}")  # each before the last one loaded
    g.Mock.flush()
    assert [m.name for m in _mats(g)] == ["White playmat: Aurora"]
    g.onMatPick(g.Player.White, "-1", "matPick_White_1")
    g.onMatPick(g.Player.White, "-1", "matPick_White_0")  # None while Volcano is still loading
    g.Mock.flush()
    assert _mats(g) == []


def test_leftover_pack_cards_vanish() -> None:
    lua = make_lua(with_table=True)
    g = lua.globals()
    _start_vs_bot(lua)
    first_pack = {c.guid for c in _lua_list(g.Mock.packCards(g.Mock.packHolder()))}
    _human_picks(lua, 2)  # pack 1 is done once both players have picked twice
    cards = [o for o in g.Mock.objects.values() if o.kind == "Card"]
    picks = [o for o in cards if o.scale.x == g.PICK_SCALE]
    pack = _lua_list(g.Mock.packCards(g.Mock.packHolder()))
    assert len(cards) == len(picks) + len(pack), "only picks and the current pack are on the table"
    leftovers = first_pack - {o.guid for o in picks}
    assert leftovers and all(g.Mock.objects[guid] is None for guid in leftovers), "undrafted cards are gone"
    middle = [o for o in g.Mock.objects.values() if o.kind in ("Card", "Deck") and abs(o.pos.z) < 2.5 and o.guid != "c00001"]
    assert middle == [], f"no discard pile in the middle: {[(o.kind, o.guid, o.pos.x, o.pos.z) for o in middle]}"
    assert '"discard"' not in g.onSave()

    g.autoPick(200)
    g.Mock.flush()
    cards = [o for o in g.Mock.objects.values() if o.kind == "Card"]
    assert len(cards) == 96, "after the draft only the 96 drafted cards are on the table"


# ------------------------------------------------------------------ scry, surveil, mulligan


def _hand(g, color: str = "White") -> list:
    return _lua_list(g.Player[color].getHandObjects())


def _labels(obj) -> list:
    return [b.label for b in _lua_list(obj.buttons)]


def _said(g, text: str) -> bool:
    return any(text in m for m in _lua_list(g.Mock.messages))


def test_scry_surveil_and_mulligan_sit_right_of_untap_and_draw() -> None:
    g = _in_game(make_lua(with_table=True))
    btn = {b.label: b for b in _lua_list(_boards(g)["White zones"].buttons)}
    for side, beside in (("Scry", "Untap"), ("Surveil", "Draw")):
        assert btn[side].position.z == btn[beside].position.z, f"{side} on the {beside} row"
        assert btn[side].position.x > 0 and btn[beside].position.x == 0, "on the owner's right of the board"
    assert btn["Mulligan"].position.z < btn["Scry"].position.z, "above Scry, away from the sideboard pile"
    half_w = zones.BUTTONS["scry"]["w"] / 2
    assert zones.SIDE_U - half_w > zones.BOARD["u"] + zones.BOARD["w"] / 2, "clear of the board"
    assert zones.SIDE_U + half_w < zones.SIDEBOARD["u"] - 2.2 / 2, "clear of the sideboard pile"


def test_scry_shows_the_top_cards_to_their_owner_and_puts_them_on_top_or_bottom() -> None:
    lua = make_lua(with_table=True)
    g = _in_game(lua)
    white, lib = _boards(g)["White zones"], _library(g)
    top = _lua_list(lib.cards)[:2]
    g.onZoneScry(white, "Red")  # not Red's board
    assert len(lib.cards) == 41
    g.onZoneScry(white, "White")
    g.onZoneScry(white, "White")  # each click looks at one more
    looked = [g.Mock.objects[guid] for guid in top]
    assert len(lib.cards) == 39 and _said(g, "White scries 2.")
    for card in looked:
        assert card.locked and card.rot.z == 0, "face-up for White..."
        assert "Red" in set(_lua_list(card.hiddenFrom)) and "White" not in set(_lua_list(card.hiddenFrom)), \
            "...and a card back for Red"
        assert _labels(card) == ["Top", "Bottom"]
    assert looked[0].pos.x > looked[1].pos.x, "the row runs toward White's left"
    assert looked[0].pos.z < 0 and abs(looked[0].pos.z) < zones.BOARD["d"] + zones.BOARD["h"] / 2

    g.onZoneDraw(white, "White")
    assert g.Mock.dealt.White == 7 and _said(g, "back first"), "no drawing past the cards being looked at"
    g.onLookTop(looked[0], "Red")
    assert g.Mock.objects[top[0]] is not None and _said(g, "White's cards")

    g.onLookBottom(looked[0], "White")
    assert _lua_list(lib.cards)[-1] == top[0] and lib.stored[top[0]].rot.z == 180, "face-down at the bottom"
    assert abs(looked[1].pos.x - zones.LOOK["u"]) < 1e-6, "the row closes up"
    g.onLookTop(looked[1], "White")
    assert _lua_list(lib.cards)[0] == top[1] and len(lib.cards) == 41
    back = lib.stored[top[1]]
    assert not back.locked and _labels(back) == [] and _lua_list(back.hiddenFrom) == []
    g.onZoneDraw(white, "White")
    assert top[1] in {o.guid for o in _hand(g)}, "the card kept on top is drawn next"


def test_surveil_puts_cards_in_the_graveyard_or_back_on_top() -> None:
    lua = make_lua(with_table=True)
    g = _in_game(lua)
    white, lib = _boards(g)["White zones"], _library(g)
    first, second = _lua_list(lib.cards)[:2]
    g.onZoneSurveil(white, "White")
    g.onZoneSurveil(white, "White")
    a, b = g.Mock.objects[first], g.Mock.objects[second]
    assert _labels(a) == ["Top", "Graveyard"] and _said(g, "White surveils 2.")
    g.onZoneScry(white, "White")
    assert len(lib.cards) == 39 and _said(g, "Finish your surveil first")

    g.onLookGraveyard(a, "White")
    assert abs(a.pos.x - zones.BOARD["u"]) < 1e-6 and abs(a.pos.z + zones.SLOTS["graveyard"]["d"]) < 1e-6
    assert a.rot.z == 0 and not a.locked and _labels(a) == [] and _lua_list(a.hiddenFrom) == []
    g.onLookGraveyard(b, "White")
    assert b.pos.y > a.pos.y, "on top of the graveyard"
    g.onZoneScry(white, "White")  # done surveilling: scrying works again
    assert len(lib.cards) == 38


def test_mulligan_takes_a_second_click_and_only_the_second_costs_a_card() -> None:
    lua = make_lua(with_table=True)
    g = _in_game(lua)
    white, lib = _boards(g)["White zones"], _library(g)
    opening = {o.guid for o in _hand(g)}
    g.onZoneMulligan(white, "White")
    assert "Confirm?" in _labels(white) and {o.guid for o in _hand(g)} == opening
    g.Mock.flush()  # the click is forgotten after a few seconds
    assert "Mulligan" in _labels(white) and lib.shuffled == 1

    g.onZoneMulligan(white, "Red")
    g.onZoneMulligan(white, "Red")  # not Red's board
    assert lib.shuffled == 1
    g.onZoneMulligan(white, "White")
    g.onZoneMulligan(white, "White")
    assert lib.shuffled == 2 and g.Mock.dealt.White == 14
    assert len(_hand(g)) == 7 and len(lib.cards) == 41 and "Mulligan" in _labels(white)
    assert _said(g, "White takes a free mulligan and draws a new 7.") and not _said(g, "on the bottom")

    g.onZoneMulligan(white, "White")
    g.onZoneMulligan(white, "White")  # the second costs a card
    hand = _hand(g)
    assert len(hand) == 7 and _said(g, "(2 times)") and _said(g, "puts 1 card on the bottom")
    g.putOnBottom("Red", hand[0])
    assert _said(g, "That is White's card.") and len(_hand(g)) == 7
    g.addPlayMenu(hand[0])
    bottom = next(item for item in _lua_list(hand[0].menu) if item.label == "Put on bottom of library")
    bottom.fn("White")
    assert _lua_list(lib.cards)[-1] == hand[0].guid and len(_hand(g)) == 6 and _said(g, "White keeps 6.")

    g.onZoneMulligan(white, "White")
    g.onZoneMulligan(white, "White")
    assert len(_hand(g)) == 7 and _said(g, "(3 times)") and _said(g, "puts 2 cards on the bottom")


def test_cards_being_scried_survive_a_reload_and_come_back_for_sideboarding() -> None:
    lua = make_lua(with_table=True)
    g = _in_game(lua)
    white = _boards(g)["White zones"]
    g.onZoneScry(white, "White")
    g.onZoneScry(white, "White")
    looked = [o for o in g.Mock.objects.values() if o.kind == "Card" and _labels(o) == ["Top", "Bottom"]]
    assert len(looked) == 2
    saved = g.onSave()
    for o in looked:  # TTS keeps neither buttons nor visibility
        o.buttons, o.hiddenFrom, o.menu = lua.table(), lua.table(), lua.table()
    g.onLoad(saved)
    g.Mock.flush()
    for o in looked:
        assert _labels(o) == ["Top", "Bottom"] and "Red" in set(_lua_list(o.hiddenFrom))
        assert [item.label for item in _lua_list(o.menu)] == ["Put on top of library", "Put on bottom of library"]

    _click_next_game(g)
    mine = [o for o in _deck_cards(g) if o.pos.z < 0]
    assert len(mine) == 48 and all(not o.locked and _labels(o) == [] for o in mine)
    g.onReadyClicked(g.Player.White)
    g.Mock.flush()
    g.onZoneScry(_boards(g)["White zones"], "White")
    assert _said(g, "White scries 1."), "a new game starts with nothing being looked at"


# ------------------------------------------------------------------ four players: the queue draft

SEATS4 = list(FOUR.colors)  # passing order: White -> Red -> Green -> Blue -> White


def new_queue(lua: LuaRuntime, **opts):
    extra = "".join(f", {k}={v}" for k, v in opts.items())
    return lua.eval(f'function() return QueueDraft.new({{colors={{"White","Red","Green","Blue"}}{extra}}}) end')()


class QueueTable:
    """Plays the adapter's role for the queue engine: deals ids into packs."""

    def __init__(self, core) -> None:
        self.core = core
        self.next_id = 0
        self.passes: list[tuple[str, str]] = []
        self.opened: list[str] = []

    def run(self, actions) -> list[dict]:
        out = _to_py(actions)
        for a in out:
            if a["type"] == "deal":
                self.opened.append(a["to"])
                for _ in range(a["count"]):
                    self.next_id += 1
                    self.core.addToPack(self.core, f"c{self.next_id}", a["pack"])
            elif a["type"] == "pass":
                self.passes.append((a["from"], a["to"]))
        return out


def _current(core, color) -> list:
    return list(_to_py(core.currentPack(core, color)) or [])


def test_queue_draft_everyone_opens_16_takes_2_and_passes_left() -> None:
    lua = make_lua()
    core = new_queue(lua)
    table = QueueTable(core)
    table.run(core.start(core))
    assert table.opened == SEATS4 and table.next_id == 64
    assert "Sit at White, Red, Green or Blue," in new_queue(lua).status(new_queue(lua))
    assert sorted(_to_py(core.pickers(core))) == sorted(SEATS4), "everyone picks at once"

    first = _current(core, "White")
    assert len(first) == 16
    actions = table.run(pick(core, "White", first[0])[0])
    assert actions == [{"type": "pick", "color": "White", "card": first[0], "slot": 1, "turnOver": False}]
    assert _current(core, "White") == first[1:], "the same pack stays for the second pick"
    table.run(pick(core, "White", first[1])[0])
    assert table.passes == [("White", "Red")], "round 1 passes left"
    queued = _to_py(core.queuedPacks(core, "Red"))
    assert len(queued) == 1 and queued[0]["cards"] == first[2:], "the pack waits in Red's queue"
    assert core.currentPack(core, "White") is None, "White has nothing until a pack comes back"
    actions, err = pick(core, "White", first[2])
    assert actions is None and "wait" in err


def test_queue_draft_lets_fast_players_queue_packs_for_a_slow_one() -> None:
    lua = make_lua()
    core = new_queue(lua)
    table = QueueTable(core)
    table.run(core.start(core))
    # Everyone but Red picks whenever they have a pack; Red never does.
    for _ in range(200):
        moved = False
        for color in ("White", "Green", "Blue"):
            cards = _current(core, color)
            if cards and core.canPick(core, color):
                table.run(pick(core, color, cards[0])[0])
                moved = True
        if not moved:
            break
    # Every pack ends up in front of Red: its own, then White's, Blue's and Green's as they come round.
    assert len(_to_py(core.queues)["Red"]) == 4
    assert core.pickCount(core, "White") == 3 * 2 and core.pickCount(core, "Red") == 0, "2 from each pack it saw"
    assert "Round 1/3" in core.status(core) and "Red 0/48 (4 packs)" in core.status(core)


def test_queue_draft_full_run_gives_everyone_48_and_alternates_direction() -> None:
    lua = make_lua()
    core = new_queue(lua)
    table = QueueTable(core)
    table.run(core.start(core))
    turns = 0
    while not core.finished:
        for color in SEATS4:
            while core.canPick(core, color):
                table.run(pick(core, color, _current(core, color)[-1])[0])
                turns += 1
        assert turns < 10000
    for color in SEATS4:
        assert core.pickCount(core, color) == 48
    assert table.next_id == 4 * 3 * 16 == 192, "three 16-card packs each, nothing discarded"
    assert table.opened.count("White") == 3
    lefts = set(zip(SEATS4, SEATS4[1:] + SEATS4[:1], strict=True))
    rights = {(b, a) for a, b in lefts}
    assert set(table.passes) == lefts | rights, "rounds 1 and 3 pass left, round 2 right"
    assert core.status(core).startswith("Draft complete!")


def test_queue_draft_round_two_opens_as_soon_as_a_player_finishes_round_one() -> None:
    lua = make_lua()
    core = new_queue(lua)
    table = QueueTable(core)
    table.run(core.start(core))
    # Seats take turns picking one card; the moment White has taken its 8 turns of round 1 it opens
    # its round 2 pack, while others are still finishing round 1.
    opened = _to_py(core.opened)
    while opened["White"] == 1:
        for color in SEATS4:
            if core.canPick(core, color) and opened["White"] == 1:
                table.run(pick(core, color, _current(core, color)[0])[0])
                opened = _to_py(core.opened)
    assert table.opened[4:] == ["White"], "White opened its round 2 pack first"
    assert any(opened[c] == 1 for c in SEATS4[1:]), "without waiting for the rest of the table"
    assert len(_current(core, "White")) in (16, 14) or _to_py(core.queuedPacks(core, "White"))


def test_queue_draft_serialize_restore_mid_turn() -> None:
    lua = make_lua()
    core = new_queue(lua)
    table = QueueTable(core)
    table.run(core.start(core))
    table.run(pick(core, "Blue", _current(core, "Blue")[0])[0])  # first of Blue's two picks
    data = json.loads(json.dumps(_to_py(core.serialize(core))))
    restored = lua.globals().QueueDraft.restore(lua.table_from(data, recursive=True))
    assert restored.status(restored) == core.status(core)
    assert _current(restored, "Blue") == _current(core, "Blue")
    actions = table.run(pick(restored, "Blue", _current(restored, "Blue")[0])[0])
    assert any(a["type"] == "pass" and a["to"] == "White" for a in actions), "the turn ends after the 2nd pick"


def _four_table(humans: tuple[str, ...] = tuple(SEATS4)) -> tuple[LuaRuntime, Any]:
    lua = make_lua(with_table=True, table=FOUR)
    g = lua.globals()
    g.Mock.setupFour(515)
    for color in SEATS4:
        g.Player[color].seated = color in humans
    g.onLoad("")
    g.Mock.flush()
    return lua, g


def _pack_cards(g, color: str) -> list:
    """Cards with a Draft button on the seat's part of the table, in pack order."""
    out = [o for o in g.Mock.objects.values() if o.kind == "Card" and len(o.buttons) > 0
           and g.seatAt(o.pos) == color]
    return sorted(out, key=lambda o: (round(abs(o.pos.z), 1), g.ownerU(color, o.pos.x)))


def test_four_player_table_seats_and_lays_out_every_pack() -> None:
    _, g = _four_table()
    assert g.PLAYERS == 4 and g.SEAT_NAMES == "White, Red, Green or Blue"
    g.onStartClicked(g.Player.Green)
    g.Mock.flush()
    for color in SEATS4:
        hand = g.Player[color].getHandTransform().position
        assert g.seatAt(hand) == color, "each hand zone is in its own quarter"
        cam = g.Player[color].camera
        assert g.seatAt(cam.position) == color
        pack = _pack_cards(g, color)
        assert len(pack) == 16, f"{color} sees its 16-card pack"
        assert all(c.rot.z == 0 and c.locked for c in pack)
        hidden = set(_lua_list(pack[0].hiddenFrom))
        assert color not in hidden and set(SEATS4) - {color} <= hidden
        # Two rows of 8, inside the quarter, never overlapping.
        xs = sorted({round(c.pos.x, 2) for c in pack})
        zs = sorted({round(c.pos.z, 2) for c in pack})
        assert len(xs) == 8 and len(zs) == 2
        assert all(b - a > 2.2 * g.PACK_SCALE for a, b in itertools.pairwise(xs))
        assert all(abs(g.ownerU(color, c.pos.x)) + 2.2 * g.PACK_SCALE / 2 < g.SEAT_HALF_W for c in pack)
        assert abs(zs[1] - zs[0]) > 3.06 * g.PACK_SCALE + 0.5, "room for the Draft buttons between rows"
    assert "Round 1/3" in g.Mock.ui["statusText"] and g.Mock.ui["statusPanel.width"] == "1180"


def test_four_player_picks_queue_the_pack_for_the_next_player() -> None:
    _, g = _four_table()
    g.onStartClicked(g.Player.White)
    g.Mock.flush()
    white = _pack_cards(g, "White")
    spots = {c.guid: (c.pos.x, c.pos.z) for c in white}
    g.onDraftButton(white[0], "White")
    g.Mock.flush()
    left = _pack_cards(g, "White")
    assert len(left) == 15 and all((c.pos.x, c.pos.z) == spots[c.guid] for c in left), \
        "after the first pick the other cards stay put"
    white[2].menu[1].fn("Red")  # Red can't draft from White's pack
    assert any("not yours" in m for m in _lua_list(g.Mock.messages))
    g.onDraftButton(white[1], "White")
    g.Mock.flush()
    assert _pack_cards(g, "White") == [], "White waits for a pack"
    queued = [g.Mock.objects[c.guid] for c in white[2:]]
    assert all(g.seatAt(o.pos) == "Red" and o.rot.z == 180 and o.locked and len(o.buttons) == 0 for o in queued), \
        "the 14 cards wait face-down in Red's queue"
    assert all(abs(o.pos.x - queued[0].pos.x) < 0.01 and abs(o.pos.z - queued[0].pos.z) < 0.01 for o in queued)
    assert g.ownerU("Red", queued[0].pos.x) > 11, "the queue stacks sit to the right of Red's pack"
    picks = [o for o in g.Mock.objects.values() if o.kind == "Card" and o.scale.x == g.PICK_SCALE]
    assert len(picks) == 2 and all(g.seatAt(o.pos) == "White" for o in picks)

    # Red takes 2 from its own pack: White's pack comes up for Red, Red's goes to Green.
    red = _pack_cards(g, "Red")
    g.onDraftButton(red[0], "Red")
    g.onDraftButton(red[1], "Red")
    g.Mock.flush()
    now = _pack_cards(g, "Red")
    assert sorted(c.guid for c in now) == sorted(o.guid for o in queued), "White's pack is Red's current pack"
    assert all(c.rot.z == 0 and c.scale.x == g.PACK_SCALE for c in now)


def test_four_player_draft_against_bots_reaches_the_game() -> None:
    _, g = _four_table(humans=("Blue",))
    g.onStartClicked(g.Player.Blue)
    g.Mock.flush()
    assert sum("seat is empty" in m for m in _lua_list(g.Mock.messages)) == 3
    assert g.onChat("!draftauto 48", g.Player.Blue) is False
    g.Mock.flush()
    assert g.Mock.ui["statusText"].startswith("Deck building")
    assert len(g.Mock.objects["c00001"].cards) == 515 - 192

    for color in SEATS4:
        mine = [o for o in _deck_cards(g) if g.seatAt(o.pos) == color]
        assert len(mine) == 48, f"{color}'s picks are in its deck columns"
        us = [g.ownerU(color, o.pos.x) for o in mine]
        assert all(u < g.SIDE_SPLIT_U for u in us) and min(us) > -g.SEAT_HALF_W
        assert all(set(SEATS4) - {color} <= set(_lua_list(o.invisibleTo)) for o in mine)

    g.onReadyClicked(g.Player.Blue)
    g.Mock.flush()
    assert g.Mock.ui["statusPanel.active"] == "false", "the game is on"
    libs = {o.name: o for o in g.Mock.objects.values() if o.kind == "Deck" and o.name.endswith("library")}
    assert set(libs) == {f"{c} library" for c in SEATS4}
    for color in SEATS4:
        assert g.seatAt(libs[f"{color} library"].pos) == color
        assert g.Mock.dealt[color] == 7
        board = next(o for o in g.Mock.objects.values() if o.name == f"{color} zones")
        assert g.seatAt(board.pos) == color and abs(g.ownerU(color, board.pos.x) - 17.2) < 0.01
    lives = sorted(o.name for o in g.Mock.objects.values() if o.kind == "Counter")
    assert lives == sorted(f"{c} life" for c in SEATS4)
    assert abs(g.Mock.objects["c00001"].pos.x) > 40, "the cube waits at the end of the middle line"

    # Draw and the next game work per seat.
    g.drawCard("Green")
    assert g.Mock.dealt.Green == 8
    g.nextGame()
    g.Mock.flush()
    for color in SEATS4:
        assert len([o for o in _deck_cards(g) if g.seatAt(o.pos) == color]) == 48


def test_four_player_queue_draft_survives_a_reload() -> None:
    lua, g = _four_table()
    g.onStartClicked(g.Player.White)
    g.Mock.flush()
    g.onDraftButton(_pack_cards(g, "White")[0], "White")  # White is mid-turn
    g.Mock.flush()
    saved = g.onSave()
    for o in g.Mock.objects.values():  # a reload drops buttons and menus
        o.buttons = lua.table()
        o.menu = lua.table()
    g.onLoad(saved)
    g.Mock.flush()
    assert len(_pack_cards(g, "White")) == 15 and len(_pack_cards(g, "Red")) == 16
    g.onDraftButton(_pack_cards(g, "White")[0], "White")
    g.Mock.flush()
    assert _pack_cards(g, "White") == [], "the second pick ends White's turn"
    red_queue = [o for o in g.Mock.objects.values() if o.kind == "Card" and g.seatAt(o.pos) == "Red" and o.rot.z == 180]
    assert len(red_queue) == 14


# ------------------------------------------------------------------ eight players: booster draft with CPUs

POD8 = ["White", "CPU 1", "Red", "CPU 2", "Green", "CPU 3", "Blue", "CPU 4"]


def new_booster(lua: LuaRuntime):
    colors = ",".join(f'"{c}"' for c in POD8)
    return lua.eval(f'function() return QueueDraft.new({{colors={{{colors}}}, packSize=15, picksPerTurn=1, '
                    f'syncRounds=true, cpus={{"CPU 1","CPU 2","CPU 3","CPU 4"}}}}) end')()


def test_booster_draft_gives_eight_seats_45_picks_passing_left_right_left() -> None:
    lua = make_lua()
    core = new_booster(lua)
    table = QueueTable(core)
    table.run(core.start(core))
    assert table.opened == POD8 and all(len(_current(core, c)) == 15 for c in POD8)
    assert "Sit at White, Red, Green or Blue," in new_booster(lua).status(new_booster(lua))

    picks_at_open = []
    first_pass = {}
    while not core.finished:
        for color in _to_py(core.pickers(core)):
            before = len(table.opened)
            actions = table.run(pick(core, color, _current(core, color)[0])[0])
            assert len([a for a in actions if a["type"] == "pick"]) == 1, "one card per turn"
            for a in actions:
                if a["type"] == "pass":
                    first_pass.setdefault((_to_py(core.opened)[a["from"]], a["from"]), a["to"])
            if len(table.opened) > before:
                picks_at_open.append({c: int(core.pickCount(core, c)) for c in POD8})
    assert all(int(core.pickCount(core, c)) == 45 for c in POD8)
    assert table.next_id == 8 * 3 * 15, "nothing is discarded"
    assert picks_at_open == [{c: 15 for c in POD8}, {c: 30 for c in POD8}], \
        "the next pack opens for everyone at once, when every seat has finished the round"
    assert first_pass[(1, "White")] == "CPU 1" and first_pass[(2, "White")] == "CPU 4" \
        and first_pass[(3, "White")] == "CPU 1", "left, right, left"
    assert first_pass[(1, "CPU 4")] == "White"
    assert "Draft complete!" in core.status(core) and "4 CPUs 45/45" in core.status(core)


def test_booster_draft_makes_a_fast_seat_wait_for_the_round_to_end() -> None:
    lua = make_lua()
    core = new_booster(lua)
    table = QueueTable(core)
    table.run(core.start(core))
    # Everyone but Green drafts as far as they can: Green's packs pile up and nobody opens pack 2.
    for _ in range(200):
        for color in _to_py(core.pickers(core)):
            if color != "Green":
                table.run(pick(core, color, _current(core, color)[0])[0])
    assert len(table.opened) == 8, "pack 2 waits for Green"
    assert int(core.pickCount(core, "Green")) == 0 and len(_to_py(core.queues)["Green"]) > 1
    status = core.status(core)
    assert status.startswith("Round 1/3") and "Green 0/45" in status and "CPU 1" not in status
    data = _to_py(core.serialize(core))
    restored = lua.globals().QueueDraft.restore(lua.table_from(data, recursive=True))
    assert restored.syncRounds and _to_py(restored.cpus) == ["CPU 1", "CPU 2", "CPU 3", "CPU 4"]


def test_cpu_drafter_takes_two_random_picks_then_follows_their_colors() -> None:
    lua = make_lua()
    bd = lua.globals().BotDrafter
    after = bd.colorsAfter
    assert after("", 1, "R") == "R" and after("R", 2, "U") == "UR", "the first two picks set the colors"
    assert after("R", 2, "WG") == "WRG", "a gold pick among the first two adds all its colors"
    assert after("UR", 5, "G") == "UR", "two colors: settled"
    assert after("", 3, "B") == "B" and after("B", 4, "WU") == "B", "colorless start fills up to two colors"
    assert after("B", 4, "G") == "BG"

    w = bd.weight
    assert w("UR", 1, "W") == w("UR", 2, "G") == 1, "picks 1-2 ignore colors"
    assert w("UR", 3, "U") == w("UR", 3, "UR") == 3 and w("UR", 3, "") == 2 and w("UR", 3, "W") == 0
    assert w("R", 3, "G") == 1 and w("R", 3, "WG") == 0, "an open color still fits within two"

    seq = iter([7, 1, 1])
    nxt = lambda n: next(seq)
    pack = lua.table_from(["W", "B", "U", "G", "R"])
    assert bd.choose("UR", 3, pack, nxt) == 5, "roll 7 of 6: weights 0,0,3,0,3 -> the red card"
    assert bd.choose("UR", 3, lua.table_from(["W", "G"]), nxt) == 1, "nothing on color: any card"
    assert bd.choose("UR", 1, pack, nxt) == 1, "first pick: uniform"


def _eight_table(humans: tuple[str, ...] = tuple(SEATS4), cube: int = 515) -> tuple[LuaRuntime, Any]:
    from draft_duel.seats import EIGHT

    lua = make_lua(with_table=True, table=EIGHT)
    g = lua.globals()
    g.Mock.setupFour(cube)
    for color in SEATS4:
        g.Player[color].seated = color in humans
    g.onLoad("")
    g.Mock.flush()
    return lua, g


def _cpu_cards(g) -> list:
    """Cards held by CPU seats: in their invisible pile above the table."""
    return [o for o in g.Mock.objects.values() if o.kind == "Card" and o.pos.y > 20]


POD2 = ["White", "CPU 1", "CPU 2", "CPU 3", "Green", "CPU 4", "CPU 5", "CPU 6"]


def test_pod_spreads_the_seated_players_evenly_and_fills_the_rest_with_cpus() -> None:
    lua = make_lua()
    pod = lua.globals().QueueDraft.pod

    def order(*humans: str) -> list[str]:
        lua_order, _ = pod(lua.table_from(list(humans)), 8)
        return list(_lua_list(lua_order))

    assert order(*SEATS4) == POD8
    assert order("White", "Green") == POD2, "two players sit opposite: three CPUs between them each way"
    assert order("Red", "Blue") == ["Red", "CPU 1", "CPU 2", "CPU 3", "Blue", "CPU 4", "CPU 5", "CPU 6"]
    assert order("White", "Red", "Blue") == ["White", "CPU 1", "Red", "CPU 2", "CPU 3", "Blue", "CPU 4", "CPU 5"]
    assert order("Green") == ["Green"] + [f"CPU {i}" for i in range(1, 8)]


def test_eight_player_pod_fills_with_cpus_and_hides_their_packs() -> None:
    _, g = _eight_table(humans=("White", "Green"))
    assert g.PLAYERS == 4 and list(_lua_list(g.DRAFT_ORDER)) == POD8, "before the draft: every seat"
    g.onStartClicked(g.Player.White)
    assert list(_lua_list(g.DRAFT_ORDER)) == POD2 and list(_lua_list(g.PLAY)) == ["White", "Green"]
    messages = list(_lua_list(g.Mock.messages))
    assert any("Red, Blue are empty and sitting out" in m for m in messages)
    assert not any("will draft for it" in m for m in messages), "no bot drafts a deck for an empty seat"
    assert any("8 drafters" in m and "right for pack 2" in m for m in messages)
    for color in ("White", "Green"):
        assert len(_pack_cards(g, color)) == 15, f"{color} sees a 15-card pack"
    for color in ("Red", "Blue"):
        assert _pack_cards(g, color) == [], f"{color} sits out"
    stash = _cpu_cards(g)
    assert len(stash) == 6 * 15
    assert all(o.locked and set(_lua_list(g.ALL_COLORS)) <= set(_lua_list(o.invisibleTo)) and len(o.buttons) == 0
               for o in stash), "CPU packs are invisible to everyone"
    status = g.Mock.ui["statusText"]
    assert "6 CPUs" in status and "Red" not in status and "Blue" not in status

    g.onDraftButton(_pack_cards(g, "White")[0], "White")
    g.Mock.flush()
    # The CPUs (and the empty seats) draft on until every pack waits for White or Green.
    assert _cpu_cards(g) == []
    queued = [o for o in g.Mock.objects.values() if o.kind == "Card" and o.rot.z == 180 and o.locked]
    assert queued and all(g.seatAt(o.pos) in ("White", "Green") for o in queued)
    assert all(len(o.buttons) == 0 for o in queued), "queued packs carry no Draft buttons"


def test_eight_player_draft_against_cpus_reaches_deck_building_and_the_game() -> None:
    lua, g = _eight_table(humans=("White", "Green"))
    schedule = g.scheduleBotPick
    g.scheduleBotPick = lambda color: None  # CPUs hold their packs while we reload
    g.onStartClicked(g.Player.Green)
    g.onDraftButton(_pack_cards(g, "White")[0], "White")
    g.Mock.flush()
    saved = g.onSave()  # a reload mid-draft: TTS forgets buttons, menus and visibility
    for o in g.Mock.objects.values():
        o.buttons = lua.table()
        o.menu = lua.table()
        o.invisibleTo = lua.table()
    g.onLoad(saved)
    g.Mock.flush()
    stash = _cpu_cards(g)
    assert len(stash) == 6 * 15 + 14, "CPU 1 holds White's pack too"
    assert all(set(_lua_list(g.ALL_COLORS)) <= set(_lua_list(o.invisibleTo)) for o in stash), "re-hidden after reload"
    assert len(_pack_cards(g, "Green")) == 15 and _pack_cards(g, "White") == []
    g.scheduleBotPick = schedule
    g.promptPicker()  # and they carry on drafting
    g.Mock.flush()

    assert g.onChat("!draftauto 89", g.Player.Green) is False
    g.Mock.flush()
    assert g.Mock.ui["statusText"].startswith("Deck building")
    assert len(g.Mock.objects["c00001"].cards) == 515 - 8 * 45, "8 seats x 3 packs x 15 cards dealt"
    assert _cpu_cards(g) == [], "CPU picks leave the game"
    for color in SEATS4:
        mine = [o for o in _deck_cards(g) if g.seatAt(o.pos) == color]
        assert len(mine) == (45 if color in ("White", "Green") else 0), f"{color}'s deck"
    colors = _to_py(g.onSave() and json.loads(g.onSave())["botColors"])
    assert set(colors) == {f"CPU {i}" for i in range(1, 7)}
    assert all(1 <= len(c) <= 5 for c in colors.values()), "each CPU follows the colors of its first picks"
    assert list(_lua_list(g.PLAY)) == ["White", "Green"], "the reload kept who sat out"

    g.onReadyClicked(g.Player.White)
    g.Mock.flush()
    assert g.Mock.ui["statusPanel.active"] != "false", "Green isn't ready yet"
    g.onReadyClicked(g.Player.Red)  # nobody's seat: does nothing
    g.onReadyClicked(g.Player.Green)
    g.Mock.flush()
    assert g.Mock.ui["statusPanel.active"] == "false", "the game is on: nobody waits for Red or Blue"
    assert sorted(o.name for o in g.Mock.objects.values() if o.kind == "Counter") == ["Green life", "White life"]
    assert _to_py(g.Mock.dealt) == {"White": 7, "Green": 7}, "only the players are dealt a hand"


def test_empty_seat_before_a_player_does_not_break_their_cards() -> None:
    """Red and Green sit out: Blue's picks and deck cards still re-hide and re-sort.

    Seen in TTS (White + Blue, 8P): every pickup or drop of a Blue card raised a Lua
    error (privateOwner read the picks of Red, who has none), so Blue's deck never re-sorted.
    """
    lua, g = _eight_table(humans=("White", "Blue"))
    g.onStartClicked(g.Player.White)
    g.Mock.flush()
    pick = _pack_cards(g, "Blue")[0]
    g.onDraftButton(pick, "Blue")
    g.Mock.flush()
    g.onObjectPickUp("Blue", pick)
    g.onObjectDrop("Blue", pick)
    g.onObjectStateChange(pick, "gone")
    g.Mock.flush()
    for color in ("White", "Blue"):
        g.onChat("!draftauto 89", g.Player[color])
        g.Mock.flush()
    card = next(o for o in _deck_cards(g) if g.seatAt(o.pos) == "Blue")
    card.setPosition(lua.table(x=g.worldX("Blue", 8), y=2, z=6))  # into Blue's sideboard
    g.onObjectDrop("Blue", card)
    g.Mock.flush()
    assert g.Mock.ui["deckText_Blue"].startswith("Deck 44 ") and g.Mock.ui["deckText_Blue"].endswith("Sideboard 1")


def test_eight_player_draft_refuses_a_cube_too_small_for_eight() -> None:
    _, g = _eight_table(cube=300)
    g.onStartClicked(g.Player.White)
    assert any("this draft deals 360" in m for m in _lua_list(g.Mock.messages))
    assert g.Mock.ui["startButton.active"] != "false", "the draft has not started"
    assert len(g.Mock.objects["c00001"].cards) == 300


def test_bots_never_pass_power_sol_ring_or_mana_crypt_unless_the_pack_has_two() -> None:
    lua = make_lua()
    must = lua.globals().BotDrafter.mustTake
    names = lambda *n: lua.table_from(list(n))
    assert must(names("Lightning Bolt", "Sol Ring", "Counterspell")) == 2
    assert must(names("Sol Ring", "Mox Ruby", "Black Lotus")) == 3, "the best of several: Black Lotus"
    assert must(names("Mana Crypt", "Sol Ring")) == 1
    assert must(names("Timetwister", "Mox Emerald")) == 2
    assert must(names("Lightning Bolt", "Mox Diamond")) is None, "only the Power Nine, Sol Ring and Mana Crypt"
    assert len(list(_lua_list(lua.globals().BotDrafter.MUST_TAKE))) == 11


def test_cpu_takes_black_lotus_from_its_first_pack_and_passes_the_sol_ring_it_must() -> None:
    _, g = _eight_table(humans=("White", "Green"))
    g.onStartClicked(g.Player.White)
    # CPU 3 passes to Green in pack 1. Its pile is the third of six above the table.
    cpu3 = sorted((o for o in _cpu_cards(g) if abs(o.pos.x - g.stashPosition("CPU 3", 1).x) < 0.1),
                  key=lambda o: o.pos.y)
    assert len(cpu3) == 15
    cpu3[4].name, cpu3[9].name = "Sol Ring", "Black Lotus"
    lotus, ring = cpu3[9].guid, cpu3[4].guid
    g.Mock.flush()  # the CPUs pick until every pack waits for White or Green
    assert lotus not in g.Mock.objects, "CPU 3 took Black Lotus (a CPU's picks leave the game)"
    assert ring in g.Mock.objects and g.seatAt(g.Mock.objects[ring].pos) == "Green", \
        "it had to pass Sol Ring, so Green gets it"


# ---------------------------------------------------------------- Magic sets: play boosters (8P)

def _set_infos(lua: LuaRuntime, commons: int = 40, uncommons: int = 30, rares: int = 20, mythics: int = 6,
               lands: int = 3):
    """Booster.pools of a made-up set: rarities in blocks, then common lands, then five basics."""
    infos = ([{"rarity": "common"}] * commons + [{"rarity": "uncommon"}] * uncommons
             + [{"rarity": "rare"}] * rares + [{"rarity": "mythic"}] * mythics
             + [{"rarity": "common", "land": True}] * lands + [{"rarity": "common", "land": True, "basic": True}] * 5)
    return infos, lua.globals().Booster.pools(lua.table_from([lua.table_from(i) for i in infos]))


def test_play_booster_has_a_rare_two_wildcards_three_uncommons_seven_commons_and_a_land() -> None:
    import random

    lua = make_lua()
    infos, pools = _set_infos(lua)
    rng = random.Random(7)
    mythics = 0
    for _ in range(800):
        pack = [i - 1 for i in _lua_list(lua.globals().Booster.open(pools, lambda m: rng.randint(1, m)))]
        assert len(pack) == 14 and len(set(pack)) == 14, "14 different cards"
        rarities = [infos[i]["rarity"] for i in pack]
        assert rarities[0] in ("rare", "mythic"), "the rare comes first"
        mythics += rarities[0] == "mythic"
        assert infos[pack[-1]].get("land"), "the land comes last"
        assert rarities[3:6] == ["uncommon"] * 3 and rarities[6:13] == ["common"] * 7
        assert not any(infos[i].get("land") for i in pack[:-1]), "basics and common lands only in the land slot"
    assert 60 <= mythics <= 140, f"about 1 rare slot in 8 is a mythic ({mythics}/800)"


def test_a_set_short_of_a_rarity_still_fills_every_pack() -> None:
    lua = make_lua()
    infos, pools = _set_infos(lua, commons=8, uncommons=1, rares=0, mythics=1, lands=0)  # 15 cards in all
    pack = list(_lua_list(lua.globals().Booster.open(pools, lambda m: 1)))
    assert len(pack) == 14 and len(set(pack)) == 14


SET_CARDS = 120  # the made-up set below: 50 commons, 40 uncommons, 20 rares, 5 mythics, 5 basics


def _set_deck() -> dict:
    cards = []
    for i in range(SET_CARDS):
        rarity = "common" if i < 50 else "uncommon" if i < 90 else "rare" if i < 110 else "mythic" if i < 115 else "common"
        basic = i >= 115
        cards.append({"GUID": f"e{i:05x}", "Name": "Card", "Nickname": f"Set card {i}",
                      "GMNotes": json.dumps({"id": f"s{i}", "cmc": i % 6, "land": basic, "basic": basic,
                                             "colors": "WUBRG"[i % 5], "rarity": rarity}),
                      "States": {"2": {"GUID": f"f{i:05x}", "Name": "Card", "Nickname": "Back"}} if i == 3 else None})
        if cards[-1]["States"] is None:
            del cards[-1]["States"]
    return {"Name": "Deck", "Nickname": "Test Set", "ContainedObjects": cards}


def test_eight_player_set_draft_opens_play_boosters_of_copies_and_reaches_the_game() -> None:
    from draft_duel.seats import EIGHT

    lua = make_lua(with_table=True, table=EIGHT)
    g = lua.globals()
    g.CUBES_JSON = json.dumps([{"key": k, "name": n, "count": c} for k, n, c in CUBES]
                              + [{"key": "set-tst", "name": "Test Set", "count": SET_CARDS, "booster": True, "pack": 14}])
    install_deck(lua, "set-tst", _set_deck())
    g.Mock.setupFour(515)
    for color in SEATS4:
        g.Player[color].seated = color in ("White", "Blue")
    g.onLoad("")
    g.Mock.flush()
    g.onCubePick(g.Player.Blue, None, "cubePick_Blue_3")
    g.Mock.flush()
    assert g.Mock.ui["cubeButton_White.text"] == "Set: Test Set"
    assert any("Blue chose Test Set" in m for m in _lua_list(g.Mock.messages))
    assert not [o for o in g.Mock.objects.values() if o.kind == "Deck"], "the set's deck comes at Start Draft"

    g.onStartClicked(g.Player.White)
    (set_deck,) = [o for o in g.Mock.objects.values() if o.kind == "Deck" and o.name == "Test Set"]
    assert (set_deck.pos.x, set_deck.pos.z) == (0, 0), "the middle of the four-player table"
    assert len(_cpu_cards(g)) == 6 * 14, "each CPU holds a 14-card pack (before they start picking)"
    g.Mock.flush()
    messages = list(_lua_list(g.Mock.messages))
    assert any("Drafting Test Set play boosters" in m and "a pack of 14" in m for m in messages)
    for color in ("White", "Blue"):
        pack = _pack_cards(g, color)
        assert len(pack) == 14, f"{color} opens a 14-card play booster"
        notes = [json.loads(o.notes) for o in pack]
        assert len({n["id"] for n in notes}) == 14, "no card twice in a pack"
        assert notes[0]["rarity"] in ("rare", "mythic") and notes[-1]["land"]
        assert all(o.guid not in (f"e{i:05x}" for i in range(SET_CARDS)) for o in pack), "copies get new GUIDs"
    assert len(set_deck.cards) == SET_CARDS, "the set's deck stays whole: packs are copies"

    for color in ("White", "Blue"):
        g.onChat("!draftauto 99", g.Player[color])
        g.Mock.flush()
    assert g.Mock.ui["statusText"].startswith("Deck building")
    for color in ("White", "Blue"):
        mine = [o for o in _deck_cards(g) if g.seatAt(o.pos) == color]
        assert len(mine) == 42, f"{color} drafted 3 x 14"
    g.onReadyClicked(g.Player.White)
    g.onReadyClicked(g.Player.Blue)
    g.Mock.flush()
    assert g.Mock.ui["statusPanel.active"] == "false"
    assert _to_py(g.Mock.dealt) == {"White": 7, "Blue": 7}

    saved = g.onSave()
    assert json.loads(saved)["draft"]["packSize"] == 14 and json.loads(saved)["cubeKey"] == "set-tst"


# ---------------------------------------------------------------- game test bot (!gametest)

def _game_vs_bot(lua: LuaRuntime, sideboard: int = 3):
    g = _finished_vs_bot(lua)
    white = [o for o in _deck_cards(g) if o.pos.z < 0]
    _move_to_sideboard(lua, g, white[:sideboard])
    g.onReadyClicked(g.Player.White)
    g.Mock.flush()
    return g


def _report(g) -> list[str]:
    return list(_lua_list(g.gameTestReport))


def test_game_test_bot_checks_each_deck_and_drags_cards_into_play() -> None:
    lua = make_lua(with_table=True)
    g = _game_vs_bot(lua)
    assert g.onChat("!gametest", g.Player.White) is False
    g.Mock.flush()
    report = _report(g)
    assert report[0] == "Game test (game 1): every seat PASS, 0 Lua errors", report
    white = next(line for line in report if " White:" in line)
    assert white.startswith("PASS White: deck 45 = library 38 + hand 7 + table 0, sideboard 3; dragged 3")
    assert any(line.startswith("PASS Red:") for line in report), "the bot seat's deck is checked too"
    on_table = [o for o in _deck_cards(g) if o.pos.z < 0 and abs(o.pos.z) < 10 and o.rot.z == 0
                and not o.locked]
    assert len(on_table) >= 3, "three cards lie face up on White's battlefield"
    assert not any("White" in m and "Lua" in m for m in _lua_list(g.Mock.messages) if "LUA ERROR" in m)

    g.onChat("!gametest 2", g.Player.White)  # again, mid-game: no opening-hand check, still clean
    g.Mock.flush()
    assert _report(g)[0].endswith("every seat PASS, 0 Lua errors"), _report(g)
    spots = [(round(o.pos.x, 1), round(o.pos.z, 1)) for o in _deck_cards(g)
             if o.pos.z < 0 and abs(o.pos.z) < 18 and o.rot.z == 0 and not o.locked]
    assert len(spots) >= 5 and len(set(spots)) == len(spots), "each card dropped on a free spot (TTS merges overlaps)"


def test_game_test_bot_finds_a_lost_card_and_a_lua_error_in_a_drop_handler() -> None:
    lua = make_lua(with_table=True)
    g = _game_vs_bot(lua)
    library = next(o for o in g.Mock.objects.values() if o.kind == "Deck" and o.name == "White library")
    lost = library.takeObject(lua.table(position=lua.table(x=60, y=2, z=60)))  # off the table: not on White's side
    g.rehide = lambda *args: lua.eval('error("boom")')
    original_drop = g.onObjectDrop
    g.gameTest(3)
    g.Mock.flush()
    report = _report(g)
    assert report[0].startswith("Game test (game 1): FAILED"), report
    white = next(line for line in report if " White:" in line)
    assert white.startswith("FAIL White:") and "1 deck cards missing" in white
    assert any(line.startswith("LUA ERROR drop") or line.startswith("LUA ERROR onObjectDrop") for line in report)
    assert "boom" in " ".join(report)
    same = lua.eval("function(a, b) return rawequal(a, b) end")
    assert same(g.onObjectDrop, original_drop), "the handlers are put back afterwards"
    assert lost is not None


def test_game_test_bot_waits_for_the_game() -> None:
    lua = make_lua(with_table=True)
    g = _finished_vs_bot(lua)  # still deck building
    g.gameTest(3)
    assert _report(g) == ["Game test: start a game first (Ready to play)."]


def test_game_test_bot_after_next_game_and_in_the_eight_player_set_save() -> None:
    from draft_duel.seats import EIGHT

    lua = make_lua(with_table=True, table=EIGHT)
    g = lua.globals()
    g.CUBES_JSON = json.dumps([{"key": k, "name": n, "count": c} for k, n, c in CUBES]
                              + [{"key": "set-tst", "name": "Test Set", "count": SET_CARDS, "booster": True, "pack": 14}])
    install_deck(lua, "set-tst", _set_deck())
    g.Mock.setupFour(515)
    for color in SEATS4:
        g.Player[color].seated = color in ("White", "Blue")
    g.onLoad("")
    g.Mock.flush()
    g.switchCube("set-tst", "White")
    g.Mock.flush()
    g.onStartClicked(g.Player.White)
    for color in ("White", "Blue"):
        g.onChat("!draftauto 99", g.Player[color])
        g.Mock.flush()
    g.onReadyClicked(g.Player.White)
    g.onReadyClicked(g.Player.Blue)
    g.Mock.flush()
    g.gameTest(3)
    g.Mock.flush()
    report = _report(g)
    assert report[0] == "Game test (game 1): every seat PASS, 0 Lua errors", report
    assert [line.split(":")[0] for line in report[1:]] == ["PASS White", "PASS Blue"], "only the seats in the game"

    g.nextGame()  # cards come back to the deck editor; both ready again
    g.Mock.flush()
    g.onReadyClicked(g.Player.White)
    g.onReadyClicked(g.Player.Blue)
    g.Mock.flush()
    g.gameTest(3)
    g.Mock.flush()
    report = _report(g)
    assert report[0] == "Game test (game 2): every seat PASS, 0 Lua errors", report
    assert all("deck 42 = library 35 + hand 7" in line for line in report[1:]), report


def test_classic_booster_is_a_rare_three_uncommons_and_eleven_commons() -> None:
    lua = make_lua()
    infos, pools = _set_infos(lua, commons=60, uncommons=40, rares=30, mythics=0, lands=0)
    rng = itertools.count()
    for _ in range(200):
        pack = [i - 1 for i in _lua_list(lua.globals().Booster.open(pools, lambda m: next(rng) % m + 1, "classic"))]
        rarities = [infos[i]["rarity"] for i in pack]
        assert rarities == ["rare"] + ["uncommon"] * 3 + ["common"] * 11, rarities
        assert len(set(pack)) == 15 and not any(infos[i].get("land") for i in pack), "no basics, no repeats"


def test_cpu_drafter_follows_the_17lands_stack_rank_weighed_by_its_colors() -> None:
    lua = make_lua()
    bd = lua.globals().BotDrafter
    assert bd.value("UR", 1, "W", 0.9) == 0.9, "picks 1-2: the stack rank alone"
    assert bd.value("UR", 5, "U", 0.5) == 0.5 and bd.value("UR", 5, "W", 0.5) == pytest.approx(0.1)
    assert bd.value("R", 5, "G", 0.5) == pytest.approx(0.3) and bd.value("UR", 5, "", 0.5) == pytest.approx(0.4)
    assert bd.value("UR", 5, "U", None) == 0, "unranked cards are worth nothing"

    never = lambda n: pytest.fail("no roll without a tie")
    colors = lua.table_from(["W", "U", "R", "", "G"])
    picks = lua.table_from([0.95, 0.4, 0.6, 0.7, 0.3])
    assert bd.choose("", 1, colors, never, picks) == 1, "first pick: the best card in the pack"
    assert bd.choose("UR", 5, colors, never, picks) == 3, "then the best on-color card (0.6) over colorless (0.56)"
    assert bd.choose("UB", 5, colors, never, picks) == 4, "colorless 0.7 x 0.8 beats on-color 0.4"
    bomb = lua.table_from([0.98, 0.1, 0.05, False, False])
    assert bd.choose("UR", 9, colors, never, bomb) == 1, "an off-color bomb (0.2) over on-color filler (0.1)"
    seq = iter([2])
    assert bd.choose("UR", 5, lua.table_from(["U", "R"]), lambda n: next(seq), lua.table_from([0.5, 0.5])) == 2, \
        "ties go at random"
    seq = iter([7, 1])
    assert bd.choose("UR", 3, lua.table_from(["W", "B", "U", "G", "R"]), lambda n: next(seq),
                     lua.table_from([False] * 5)) == 5, "no scored card: the color weights, as before"


def test_eight_player_set_draft_cpus_open_on_the_best_ranked_card() -> None:
    from draft_duel.seats import EIGHT

    lua = make_lua(with_table=True, table=EIGHT)
    g = lua.globals()
    g.CUBES_JSON = json.dumps([{"key": k, "name": n, "count": c} for k, n, c in CUBES]
                              + [{"key": "set-tst", "name": "Test Set", "count": SET_CARDS, "booster": True,
                                  "kind": "play", "pack": 14}])
    deck = _set_deck()
    for i, card in enumerate(deck["ContainedObjects"]):
        note = json.loads(card["GMNotes"])
        if not note["basic"]:
            note["pick"] = round(1 - ((i * 37) % 115) / 115, 4)  # a shuffled stack, every score different
        card["GMNotes"] = json.dumps(note)
    install_deck(lua, "set-tst", deck)
    g.Mock.setupFour(515)
    for color in SEATS4:
        g.Player[color].seated = color in ("White", "Blue")
    g.onLoad("")
    g.Mock.flush()
    g.onCubePick(g.Player.Blue, None, "cubePick_Blue_3")
    g.Mock.flush()
    picked = []
    original = g.botPick

    def spy(color, cards):
        scores = [json.loads(g.getObjectFromGUID(c).getGMNotes()).get("pick", 0) for c in _lua_list(cards)]
        chosen = original(color, cards)
        picked.append((color, scores, list(_lua_list(cards)).index(chosen)))
        return chosen

    g.botPick = spy
    g.onStartClicked(g.Player.White)
    g.Mock.flush()
    firsts = {}
    for color, scores, i in picked:
        firsts.setdefault(color, (scores, i))
    assert len(firsts) == 6, "every CPU picked"
    for color, (scores, i) in firsts.items():
        assert scores[i] == max(scores), f"{color} opened on its pack's best-ranked card"
    assert all(scores[i] > 0 for _, scores, i in picked if max(scores) > 0), "never a basic over a ranked card"


def test_a_fresh_save_has_no_cube_on_the_table_until_start_draft() -> None:
    # Loading a save with the cube's deck on the table made TTS load all its full-size sheets at once
    # (23 for the LSV Cube) and hang; the builder now leaves it out and Start Draft spawns it.
    lua = make_lua(with_table=True)
    g = lua.globals()
    g.Mock.setup(515)
    g.Mock.objects.c00001 = None  # as the builder writes the save now
    g.onLoad("")
    g.Mock.flush()
    assert g.Mock.ui["cubeButton_White.text"] == "Cube: LSV Cube" and "LSV Cube" in g.Mock.ui["statusText"]
    assert _cube_decks(g) == []

    g.onStartClicked(g.Player.White)
    g.Mock.flush()
    (deck,) = _cube_decks(g)
    assert deck.name == "LSV Cube" and deck.interactable is False and g.Mock.spawnedJSON == 1
    assert (deck.pos.x, deck.pos.y, deck.pos.z, deck.rot.y, deck.rot.z) == (-6, 2.01, 0, 180, 180)
    assert len(_lua_list(g.Mock.packCards(g.Mock.packHolder()))) == 5, "and the draft starts"
    g.onStartClicked(g.Player.White)
    assert g.Mock.spawnedJSON == 1, "one cube only"
    _play(lua, 96)
    assert g.Mock.ui["statusText"].startswith("Deck building")


# ---------------------------------------------------------------- Next game safeguards (a card went missing)


def _owned(g) -> dict:
    return json.loads(g.onSave())["owned"]


def test_next_game_finds_a_card_with_a_new_guid_or_in_a_bag_and_restores_a_destroyed_one() -> None:
    lua = make_lua(with_table=True)
    g = _in_game(lua)
    before = _owned(g)["White"]
    assert len(before["mainIds"]) == len(before["main"]) == 48 and before["mainNames"][0].startswith("Card ")
    hand = list(_lua_list(g.Player.White.getHandObjects()))

    # 1. TTS gave a card a new GUID (seen: the last card left of a pile).
    renamed = hand[0]
    old_guid = renamed.guid
    g.Mock.objects[old_guid] = None
    renamed.guid = "zz0001"
    g.Mock.objects["zz0001"] = renamed
    # 2. A card destroyed during the game (an infinite bag or an open black hole deletes what enters).
    lost = hand[1]
    lost_id, lost_name = json.loads(lost.notes)["id"], lost.name
    install_deck(lua, "lsv", {"Name": "Deck", "ContainedObjects": [
        {"GUID": "d00001", "Name": "Card", "Nickname": lost_name, "GMNotes": lost.notes}]})
    lost.destruct()
    # 3. A card that ended up inside a bag (a dungeon bag; an older save let it in).
    bagged = hand[2]
    (bag,) = _lua_list(g.group(lua.table_from([bagged])))
    bag.type = "Bag"
    bag.pos = lua.table(x=-40, y=1, z=-20)

    g.onNextGameClicked(g.Player.White)
    g.onNextGameClicked(g.Player.White)
    g.Mock.flush()
    assert g.Mock.ui["deckText_White"].startswith("Deck 48 "), "every card is back"
    mine = {o.guid: o for o in _deck_cards(g) if o.pos.z < 0}
    assert "zz0001" in mine and bagged.guid in mine
    after = _owned(g)["White"]
    assert "zz0001" in after["main"] and old_guid not in after["main"], "owned follows the card's new GUID"
    restored = [o for o in mine.values() if json.loads(o.notes)["id"] == lost_id]
    assert len(restored) == 1 and restored[0].guid in after["main"], "a fresh copy of the lost card"
    messages = list(_lua_list(g.Mock.messages))
    assert f"White: 1 card from your deck went missing during the game and was put back: {lost_name}." in messages
    assert not any(m.startswith("Red: ") and "missing" in m for m in messages), "nothing to tell Red"

    g.onReadyClicked(g.Player.White)  # game 2 starts with the whole deck
    g.Mock.flush()
    assert len(_owned(g)["White"]["main"]) == 48 and g.Mock.dealt.White == 14


def test_a_card_that_cannot_be_restored_is_reported() -> None:
    lua = make_lua(with_table=True)
    g = _in_game(lua)
    list(_lua_list(g.Player.White.getHandObjects()))[0].destruct()  # the stub cube data has no such card
    g.onNextGameClicked(g.Player.White)
    g.onNextGameClicked(g.Player.White)
    g.Mock.flush()
    assert "White: 1 card from your deck could not be found." in list(_lua_list(g.Mock.messages))
    assert g.Mock.ui["deckText_White"].startswith("Deck 47 ")


def test_drafted_cards_never_go_into_bags_or_back_into_the_cube_during_a_game() -> None:
    lua = make_lua(with_table=True)
    g = _in_game(lua)
    card, other = list(_lua_list(g.Player.White.getHandObjects()))[:2]
    infinite = g.Mock.newObject("bag001", "Infinite")
    black_hole = g.Mock.newObject("bag002", "Bag")
    enter = g.tryObjectEnterContainer
    assert enter(infinite, card) is False and enter(black_hole, card) is False, "TTS would delete it"
    assert enter(other, card) is True, "cards still stack into piles on the battlefield"
    cube = g.Mock.objects["c00001"]
    assert enter(cube, card) is False, "a player's card never merges into the parked cube"
    g.openBooster("White")
    g.Mock.flush()
    assert enter(cube, _booster(g)[0]) is True, "Booster Tutor's leftovers still go back into it"
    token = g.Mock.newObject("tok001", "Card")
    token.notes = json.dumps({"token": "Treasure"})
    assert enter(infinite, token) is True, "tokens and other objects are not drafted cards"


def test_only_a_basic_land_goes_back_into_a_land_bag_while_deck_building() -> None:
    lua = make_lua(with_table=True)
    g = _finished_vs_bot(lua)
    land_bag = g.Mock.newObject("bag003", "Infinite")
    land_bag.notes = "basic-bag:Plains"
    basic = g.Mock.newObject("pl0001", "Card")
    basic.notes = json.dumps({"id": "plains", "cmc": 0, "land": True, "basic": True})
    pick = next(o for o in _deck_cards(g) if o.pos.z < 0)
    assert g.tryObjectEnterContainer(land_bag, basic) is True
    assert g.tryObjectEnterContainer(land_bag, pick) is False


# ---------------------------------------------------------------- Un-sets: slot boosters, Attractions, stickers

def test_slot_booster_draws_variants_once_and_contraptions_only_in_their_slots() -> None:
    import random

    lua = make_lua()
    infos = ([{"rarity": "common"}] * 30
             + [{"rarity": "common", "group": 1}] * 4          # one common in four variants
             + [{"rarity": "uncommon"}] * 20 + [{"rarity": "rare"}] * 10 + [{"rarity": "mythic"}] * 3
             + [{"rarity": "common", "slot": "contraption"}] * 8 + [{"rarity": "rare", "slot": "contraption"}] * 2
             + [{"rarity": "common", "land": True}] * 2       # common lands (Secret Base): common slots
             + [{"rarity": "common", "land": True, "basic": True}] * 5
             + [{"slot": "sticker", "sheet": "A B C"}] * 3)
    pools = lua.globals().Booster.pools(lua.table_from([lua.table_from(i) for i in infos]))
    slots = lua.table_from([lua.table_from(s) for s in (["rare", 1], ["uncommon", 3], ["common", 8],
                                                        ["contraption", 2], ["land", 1])])
    rng = random.Random(3)
    variants: set[int] = set()
    for _ in range(400):
        pack = [i - 1 for i in _lua_list(lua.globals().Booster.open(pools, lambda m: rng.randint(1, m), "slots", slots))]
        assert len(pack) == 15
        assert infos[pack[0]]["rarity"] in ("rare", "mythic") and "slot" not in infos[pack[0]]
        assert all(infos[i].get("slot") == "contraption" for i in pack[12:14]), "two Contraptions"
        assert not any(infos[i].get("slot") for i in pack[:12]), "Contraptions and stickers only in their slots"
        assert infos[pack[14]].get("basic"), "an Un-set's land slot is a basic"
        grouped = [i for i in pack if infos[i].get("group")]
        assert len(grouped) <= 1, "a variant card comes once"
        variants.update(grouped)
    assert variants == {30, 31, 32, 33}, "each variant turns up"
    assert lua.globals().Booster.sticker(pools, lambda m: m) == len(infos), "a sticker sheet from the sticker pool"


UNF_STICKERS = {f"Sheet {k}": [{"kind": "name", "text": f"N{k}", "cost": 0, "url": "u/n"},
                               {"kind": "art", "text": "", "cost": 0, "url": "u/a"},
                               {"kind": "ability", "text": "Haste", "cost": 2, "url": "u/h"},
                               {"kind": "pt", "text": "5/3", "cost": 3, "url": "u/p"}] for k in range(1, 4)}


def _unf_deck() -> dict:
    """A tiny Unfinity: 60 cards (12 of them Attractions, lit 1-6 in turn), five basics, three sticker sheets."""
    cards = []
    for i in range(60):
        rarity = "common" if i < 30 else "uncommon" if i < 44 else "rare" if i < 52 else "mythic"
        note = {"id": f"u{i}", "cmc": i % 5, "land": False, "basic": False, "colors": "WUBRG"[i % 5], "rarity": rarity}
        if i % 5 == 0:
            note.update(slot="attraction", lights=[i % 6 + 1], rarity="common")
        cards.append({"GUID": f"e{i:05x}", "Name": "Card", "Nickname": f"Unf {i}", "GMNotes": json.dumps(note)})
    for i in range(60, 65):
        cards.append({"GUID": f"e{i:05x}", "Name": "Card", "Nickname": "Plains", "GMNotes": json.dumps(
            {"id": f"u{i}", "cmc": 0, "land": True, "basic": True, "colors": "", "rarity": "common"})})
    for k in range(1, 4):
        cards.append({"GUID": f"e{64 + k:05x}", "Name": "Card", "Nickname": f"Sheet {k}",
                      "GMNotes": json.dumps({"slot": "sticker", "sheet": f"Sheet {k}"})})
    return {"Name": "Deck", "Nickname": "Unfinity", "ContainedObjects": cards}


def _unf_game(lua: LuaRuntime):
    from draft_duel.tts_save import _lua_value

    g = lua.globals()
    g.CUBES_JSON = json.dumps([{"key": k, "name": n, "count": c} for k, n, c in CUBES]
                              + [{"key": "set-unf", "name": "Unfinity", "count": 68, "booster": True, "kind": "slots",
                                  "pack": 14, "slots": [["rare", 1], ["uncommon", 3], ["common", 7],
                                                        ["attraction", 2], ["land", 1]]}])
    install_deck(lua, "set-unf", _unf_deck())
    lua.execute("STICKERS = " + _lua_value(UNF_STICKERS))
    g.Mock.setupFour(515)
    for color in SEATS4:
        g.Player[color].seated = color in ("White", "Blue")
    g.onLoad("")
    g.Mock.flush()
    lua.execute("math.randomseed(5)")  # the same draft every run
    g.switchCube("set-unf", "White")
    g.Mock.flush()
    g.onStartClicked(g.Player.White)
    g.Mock.flush()
    for color in ("White", "Blue"):
        g.onChat("!draftauto 99", g.Player[color])
        g.Mock.flush()
    return g


def _all_sheets(lua: LuaRuntime, g) -> None:
    """Both seats' sticker decks: all three test sheets (each game then uses them all)."""
    for color in ("White", "Blue"):
        g.stickerDeck[color] = lua.table_from(["Sheet 1", "Sheet 2", "Sheet 3"])
    g.startStickerBuilding()
    g.Mock.flush()


def _notes(o) -> dict:
    try:
        return json.loads(o.notes or "{}")
    except ValueError:
        return {}


def test_unfinity_draft_keeps_sticker_sheets_and_splits_off_the_attraction_deck() -> None:
    from draft_duel.seats import EIGHT

    lua = make_lua(with_table=True, table=EIGHT)
    g = _unf_game(lua)
    assert len(_lua_list(g.stickerSheets.White)) == 3, "one sticker sheet per pack White opened"
    assert len(_lua_list(g.stickerSheets.Blue)) == 3
    mine = [o for o in _deck_cards(g) if g.seatAt(o.pos) == "White"]
    attractions = [o for o in mine if _notes(o).get("slot") == "attraction"]
    assert len(mine) == 42 and len(attractions) >= 3, "two Attractions a pack"
    assert not any(_notes(o).get("slot") == "sticker" for o in _deck_cards(g)), "sticker sheets are never drafted"
    # Deck building: the sheets White opened lie in its sticker deck row; the others in the pile beside it.
    opened = {g.stickerSheetName(i) for i in _lua_list(g.stickerSheets.White)}
    pile, row = g.stickerBuildObjects("White")
    assert sorted(o.name for o in _lua_list(row)) == sorted(opened) == sorted(_lua_list(g.stickerDeck.White))
    assert all(o.rot.z == 0 for o in _lua_list(row)), "face up"
    if len(opened) < 3:
        assert pile is not None and pile.name == "White sticker sheets" and len(pile.cards) == 3 - len(opened)
    _all_sheets(lua, g)

    g.onReadyClicked(g.Player.White)
    g.Mock.flush()
    assert any("not counting Attractions" in m for m in _lua_list(g.Mock.messages)), "42 - Attractions < 40"
    g.MIN_DECK = 30
    g.onReadyClicked(g.Player.White)
    g.onReadyClicked(g.Player.Blue)
    g.Mock.flush()
    piles = {o.name: o for o in g.Mock.objects.values() if o.kind == "Deck"}
    assert len(piles["White attractions"].cards) == len(attractions), "the Attraction deck"
    assert len(piles["White library"].cards) + 7 == 42 - len(attractions)
    board = next(o for o in g.Mock.objects.values() if o.name == "White zones")
    labels = [b["label"] for b in _lua_list(board.buttons)]
    assert "Open" in labels and "Visit" in labels and "Assemble" not in labels

    sheets = [o for o in g.Mock.objects.values() if o.kind == "Card" and _notes(o).get("slot") == "sticker"]
    assert len(sheets) == 6 and all(o.rot.z == 0 for o in sheets), "three sheets each, face up"
    assert g.ticketsCounter("White") is not None

    g.openTop("White", "attractions")
    g.Mock.flush()
    opened = [o for o in g.Mock.objects.values() if o.kind == "Card" and _notes(o).get("slot") == "attraction"
              and o.rot.z == 0 and g.seatAt(o.pos) == "White"]
    assert len(opened) == 1 and len(piles["White attractions"].cards) == len(attractions) - 1
    light = _notes(opened[0])["lights"][0]
    real_random = g.math.random
    g.math.random = lambda a, b=None: light
    g.visitAttractions("White")
    g.math.random = real_random
    assert opened[0].highlight is not None, "the visited Attraction glows"
    assert any(f"rolls a {light} to visit Attractions: visit {opened[0].name}" in m for m in _lua_list(g.Mock.messages))


def test_stickers_cost_tickets_go_on_as_decals_and_come_back_on_next_game() -> None:
    from draft_duel.seats import EIGHT

    lua = make_lua(with_table=True, table=EIGHT)
    g = _unf_game(lua)
    _all_sheets(lua, g)
    g.MIN_DECK = 30
    g.onReadyClicked(g.Player.White)
    g.onReadyClicked(g.Player.Blue)
    g.Mock.flush()
    pile, row = g.stickerBuildObjects("White")
    assert pile is None, "Ready clears the sheets pile away"
    assert sorted(o.guid for o in _lua_list(row)) == sorted(_lua_list(g.stickerObjs.White)),         "the row now holds only this game's three sheets"
    card = next(o for o in _lua_list(g.Player.White.getHandObjects()) if _notes(o).get("id"))
    card.setPosition(lua.table(x=card.pos.x, y=1, z=-8))  # onto White's battlefield
    g.addPlayMenu(card)
    assert "Put a sticker on this..." in [m["label"] for m in _lua_list(card.menu)]
    g.openStickerPicker("White", card)
    assert g.Mock.ui["stickerPicker_White.active"] == "true"
    assert g.Mock.ui["stk_White_1.text"].startswith("Name: N") and g.Mock.ui["stk_White_3.text"] == "[2] Haste"
    assert g.Mock.ui["stk_White_13.active"] == "false", "12 stickers on three sheets of four"
    g.ticketsCounter("White").Counter.setValue(1)
    g.onStickerPick(g.Player.White, None, "stk_White_3")
    assert len(_lua_list(card.decals)) == 1, "short of tickets: a warning, but it sticks"
    assert any("costs 2 tickets; you have 1" in m for m in _lua_list(g.Mock.messages))
    g.ticketsCounter("White").Counter.setValue(5)
    g.openStickerPicker("White", card)
    g.onStickerPick(g.Player.White, None, "stk_White_1")
    assert g.ticketCount("White") == 5, "a name sticker is free"
    decals = [_to_py(d) for d in _lua_list(card.decals)]
    assert [d["url"] for d in decals] == ["u/h", "u/n"] and "Ability sticker: Haste" in card.description
    g.openStickerPicker("White", card)
    assert g.Mock.ui["stk_White_1.text"].startswith("Art sticker"), "used stickers leave the picker"
    g.onStickerClose(g.Player.White)
    assert "Remove stickers" in [m["label"] for m in _lua_list(card.menu)]

    g.nextGame()
    g.Mock.flush()
    assert len(_lua_list(card.decals)) == 0 and "sticker" not in card.description
    assert g.ticketsCounter("White") is None
    assert g.stickerObjs.White is None, "the game's sheets leave with the game"
    pile, row = g.stickerBuildObjects("White")
    assert sorted(o.name for o in _lua_list(row)) == ["Sheet 1", "Sheet 2", "Sheet 3"], "the sticker deck is back"
    saved = json.loads(g.onSave())
    assert saved["un"]["deck"]["White"] == ["Sheet 1", "Sheet 2", "Sheet 3"]


def test_sticker_deck_row_follows_the_sheets_dragged_out_and_a_game_uses_three_at_random() -> None:
    from draft_duel.seats import EIGHT

    lua = make_lua(with_table=True, table=EIGHT)
    g = _unf_game(lua)
    _all_sheets(lua, g)
    _, row = g.stickerBuildObjects("White")
    leaving = _lua_list(row)[0]
    pu, pd = g.unSpot("White", 1)
    leaving.setPosition(g.seatPoint("White", pu, pd, 2))  # dragged back onto the pile
    g.onObjectDrop("White", leaving)
    g.Mock.flush()
    assert len(_lua_list(g.stickerDeck.White)) == 2 and leaving.name not in _lua_list(g.stickerDeck.White)
    _, row = g.stickerBuildObjects("White")
    spots = sorted(round(o.pos.x, 1) for o in _lua_list(row))
    assert len(spots) == 2 and spots[1] - spots[0] > 2, "the row closes up, a sheet apart"
    assert g.stickerMayEnter(lua.table(getName=lambda: "White sticker sheets"), leaving) is True
    assert g.stickerMayEnter(lua.table(getName=lambda: "Sheet 2"), leaving) is False, "sheets don't merge in the row"

    # Out of the pile's Search window (no onObjectDrop in TTS): held, then let go in the row.
    leaving.setPosition(g.seatPoint("White", 0, pd, 2))
    leaving.held_by_color = "White"
    g.onObjectLeaveContainer(lua.table(getName=lambda: "White sticker sheets"), leaving)
    assert len(_lua_list(g.stickerDeck.White)) == 2, "not while it is still held"
    leaving.held_by_color = None
    g.Mock.flush()
    assert len(_lua_list(g.stickerDeck.White)) == 3 and leaving.name in _lua_list(g.stickerDeck.White)

    g.stickerDeck.White = lua.table_from(["Sheet 1", "Sheet 2", "Sheet 3", "Sheet 1"])  # four: three at random
    g.chooseGameSheets("White")
    assert len(_lua_list(g.stickerSheets.White)) == 3
    assert any("3 at random from 4" in m for m in _lua_list(g.Mock.messages))


def test_peeling_a_sticker_off_its_sheet_and_dropping_it_on_a_card() -> None:
    from draft_duel.seats import EIGHT

    lua = make_lua(with_table=True, table=EIGHT)
    g = _unf_game(lua)
    _all_sheets(lua, g)
    g.MIN_DECK = 30
    g.onReadyClicked(g.Player.White)
    g.onReadyClicked(g.Player.Blue)
    g.Mock.flush()
    sheet = g.getObjectFromGUID(g.stickerObjs.White[1])
    g.addPlayMenu(sheet)
    labels = [m["label"] for m in _lua_list(sheet.menu)]
    assert labels == ["Peel: Name: N" + labels[0][-1], "Peel: Art sticker 1", "Peel: [2] Haste", "Peel: [3] P/T 5/3"]
    g.peelSticker("Blue", "White", 1, 3)
    assert any("Those are White's stickers" in m for m in _lua_list(g.Mock.messages))
    g.ticketsCounter("White").Counter.setValue(2)
    g.peelSticker("White", "White", 1, 3)
    g.Mock.flush()
    assert g.ticketCount("White") == 0, "peeling it off is when it is paid for"
    (token,) = [o for o in g.Mock.objects.values() if _notes(o).get("peel") == "White"]
    assert token.custom["image"] == "u/h" and token.name == "Sticker: Haste"
    assert "Peel: [2] Haste" not in [m["label"] for m in _lua_list(sheet.menu)], "a peeled sticker is off the sheet"
    assert [m["label"] for m in _lua_list(token.menu)] == ["Put back on the sheet"]

    card = next(o for o in _lua_list(g.Player.White.getHandObjects()) if _notes(o).get("id"))
    card.setPosition(lua.table(x=card.pos.x, y=1, z=-8))
    warnings = sum("tickets; you have" in m for m in _lua_list(g.Mock.messages))
    token.setPosition(lua.table(x=card.pos.x + 30, y=1.5, z=-8.4))  # moved about, on no card
    g.onObjectDrop("White", token)
    token.setPosition(lua.table(x=card.pos.x + 0.3, y=1.5, z=-8.4))
    g.onObjectDrop("White", token)
    assert [_to_py(d)["url"] for d in _lua_list(card.decals)] == ["u/h"] and token.guid not in g.Mock.objects
    assert g.ticketCount("White") == 0, "nothing more to pay"
    assert sum("tickets; you have" in m for m in _lua_list(g.Mock.messages)) == warnings, "no ticket warning on the way"

    g.peelSticker("White", "White", 1, 1)
    g.Mock.flush()
    (token,) = [o for o in g.Mock.objects.values() if _notes(o).get("peel") == "White"]
    g.ticketsCounter("White").Counter.setValue(4)
    g.peelSticker("White", "White", 1, 4)  # P/T 5/3, 3 tickets
    g.Mock.flush()
    (pt,) = [o for o in g.Mock.objects.values() if _notes(o).get("peel") == "White" and o.guid != token.guid]
    assert g.ticketCount("White") == 1
    pt.menu[1]["fn"]("White")  # Put back on the sheet
    assert g.ticketCount("White") == 4, "its tickets come back"
    g.peelSticker("White", "White", 2, 4)  # 3 tickets... with 4: paid
    g.Mock.flush()
    g.peelSticker("White", "White", 3, 4)  # 3 more with 1 left: only a warning, it still comes off
    g.Mock.flush()
    assert any("costs 3 tickets; you have 1" in m for m in _lua_list(g.Mock.messages))
    short = [o for o in g.Mock.objects.values() if _notes(o).get("peel") == "White" and _notes(o).get("k") == 3]
    assert len(short) == 1 and _notes(short[0])["paid"] == 0 and g.ticketCount("White") == 1
    short[0].menu[1]["fn"]("White")
    assert g.ticketCount("White") == 1, "nothing was paid, nothing comes back"
    token.menu[1]["fn"]("White")  # Put back on the sheet
    assert token.guid not in g.Mock.objects
    assert any(m["label"].startswith("Peel: Name:") for m in _lua_list(sheet.menu)), "it is back on the sheet"


def _ust_deck() -> dict:
    """A tiny Unstable: 60 cards, every fifth a Contraption, and five basics."""
    cards = []
    for i in range(60):
        rarity = "common" if i < 30 else "uncommon" if i < 44 else "rare" if i < 52 else "mythic"
        note = {"id": f"c{i}", "cmc": i % 5, "land": False, "basic": False, "colors": "WUBRG"[i % 5], "rarity": rarity}
        if i % 5 == 0:
            note.update(slot="contraption", rarity="common")
        cards.append({"GUID": f"e{i:05x}", "Name": "Card", "Nickname": f"Ust {i}", "GMNotes": json.dumps(note)})
    for i in range(60, 65):
        cards.append({"GUID": f"e{i:05x}", "Name": "Card", "Nickname": "Island", "GMNotes": json.dumps(
            {"id": f"c{i}", "cmc": 0, "land": True, "basic": True, "colors": "", "rarity": "common"})})
    return {"Name": "Deck", "Nickname": "Unstable", "ContainedObjects": cards}


def _ust_game(lua: LuaRuntime):
    from draft_duel import zones
    from draft_duel.seats import FOUR

    g = lua.globals()
    g.ZONES_JSON = json.dumps({**zones.layout_for(FOUR.mat_w), "url": "https://h/zones.jpg",
                               "sprockets": {**zones.SPROCKETS, "url": "https://h/sprockets.jpg"}})
    g.CUBES_JSON = json.dumps([{"key": k, "name": n, "count": c} for k, n, c in CUBES]
                              + [{"key": "set-ust", "name": "Unstable", "count": 65, "booster": True, "kind": "slots",
                                  "pack": 15, "slots": [["rare", 1], ["uncommon", 3], ["common", 8],
                                                        ["contraption", 2], ["land", 1]]}])
    install_deck(lua, "set-ust", _ust_deck())
    g.Mock.setupFour(515)
    for color in SEATS4:
        g.Player[color].seated = color in ("White", "Blue")
    g.onLoad("")
    g.Mock.flush()
    lua.execute("math.randomseed(11)")  # the same draft every run: White gets several Contraptions
    g.switchCube("set-ust", "White")
    g.Mock.flush()
    g.onStartClicked(g.Player.White)
    g.Mock.flush()
    for color in ("White", "Blue"):
        g.onChat("!draftauto 99", g.Player[color])
        g.Mock.flush()
    g.MIN_DECK = 30
    g.onReadyClicked(g.Player.White)
    g.onReadyClicked(g.Player.Blue)
    g.Mock.flush()
    return g


def test_contraptions_assemble_on_sprockets_crank_reassemble_and_go_to_the_scrapyard() -> None:
    from draft_duel.seats import EIGHT

    lua = make_lua(with_table=True, table=EIGHT)
    g = _ust_game(lua)
    piles = {o.name: o for o in g.Mock.objects.values() if o.kind == "Deck"}
    deck = piles["White contraptions"]
    assert len(deck.cards) >= 3 and "White attractions" not in piles
    strip = next(o for o in g.Mock.objects.values() if o.name == "White sprockets")
    assert strip.custom["image"] == "https://h/sprockets.jpg" and strip.locked
    assert [b["label"] for b in _lua_list(strip.buttons)] == ["CRANK!"]
    board = next(o for o in g.Mock.objects.values() if o.name == "White zones")
    labels = [b["label"] for b in _lua_list(board.buttons)]
    assert "Assemble" in labels and "Crank: 3" in labels and "Open" not in labels
    assert not any(o.kind == "Card" and _notes(o).get("slot") == "sticker" for o in g.Mock.objects.values())

    g.crankContraptions("White")
    assert g.crank.White == 3 and any("control no Contraptions" in m for m in _lua_list(g.Mock.messages))

    for _ in range(4):
        g.assembleContraption("White")
        g.Mock.flush()
    on = [len(_lua_list(g.contraptionsOn("White", lane))) for lane in (1, 2, 3)]
    assert on == [2, 1, 1], "the emptiest sprocket each time, ties to the lowest"
    first = _lua_list(g.contraptionsOn("White", 1))
    assert first[0].pos.z != first[1].pos.z, "a second Contraption on a sprocket cascades"
    assert any("assembles Ust" in m and "on sprocket 1" in m for m in _lua_list(g.Mock.messages))

    g.crankContraptions("White")
    assert g.crank.White == 1
    assert all(o.highlight is not None for o in first), "the Contraptions on sprocket 1 glow"
    assert "Crank: 1" in [b["label"] for b in _lua_list(board.buttons)]
    g.onSprocketCrank(strip, "Blue")
    assert any("That is White's CRANK! counter" in m for m in _lua_list(g.Mock.messages))
    g.onSprocketCrank(strip, "White")
    assert g.crank.White == 2

    moved = first[0]
    menu = [m["label"] for m in _lua_list(moved.menu)]
    assert "Reassemble on sprocket 2" in menu and "Reassemble on sprocket 1" not in menu and "Put in scrapyard" in menu
    assert "Put on bottom of library" not in menu, "a Contraption never goes in the library"
    g.reassemble("White", moved, 3)
    assert g.laneOf("White", moved) == 3
    gy = lua.table(x=g.worldX("White", g.ZONES.board.u), y=2, z=g.sideSign("White") * g.ZONES.slots.graveyard.d)
    moved.setPosition(gy)
    moved.setVelocity(lua.table(x=0, y=0, z=-9))  # released mid-drag
    g.onObjectDrop("White", moved)
    g.Mock.flush()
    assert moved.velocity.z == 0, "stopped, so it doesn't slide on into the hand zone"
    assert g.laneOf("White", moved) == 0, "a Contraption dropped on the graveyard goes to the scrapyard"
    assert any("goes to White's scrapyard" in m for m in _lua_list(g.Mock.messages))

    g.gameTest(1)
    g.Mock.flush()
    assert _lua_list(g.gameTestReport)[0].endswith("every seat PASS, 0 Lua errors"), _lua_list(g.gameTestReport)

    saved = json.loads(g.onSave())
    assert saved["un"]["crank"]["White"] == 2 and saved["un"]["strips"]["White"] == strip.guid
    g.nextGame()
    g.Mock.flush()
    assert not [o for o in g.Mock.objects.values() if o.name == "White sprockets"], "the strip leaves with the game"
    assert g.crank.White is None
