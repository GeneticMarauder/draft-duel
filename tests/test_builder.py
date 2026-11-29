"""Builder: Scryfall parsing, sheet layout and save-file structure (no network)."""

from __future__ import annotations

from pathlib import Path

from PIL import Image

from draft_duel import sheets as sh
from draft_duel.cubes import CUBES, parse_mtgo_cardlist, resolve
from draft_duel.models import Card, Cube, Face, Sheet
from draft_duel.sources import card_from_scryfall
from draft_duel.tts_save import (
    BACK_SHEET_BASE,
    assign_slots,
    build_save,
    lua_long_string,
)

def _script_globals(save: dict, *names: str):
    """Runs the script's header lines that set ``names`` and returns the Lua globals."""
    from lupa import LuaRuntime

    lua = LuaRuntime()
    for line in save["LuaScript"].split("\n"):
        if line.split(" = ", 1)[0] in names:
            lua.execute(line)
    return lua.globals()


def _cube_decks(save: dict) -> dict[str, dict]:
    """Every cube's deck as the script spawns it: CUBE_DECKS (the deck without its cards) joined with
    CUBE_CARDS (the save puts no deck on the table), checked against CUBE_INFOS."""
    import json

    g = _script_globals(save, "CUBE_DECKS", "CUBE_CARDS", "CUBE_INFOS")
    decks = {}
    for key, shell in g.CUBE_DECKS.items():
        deck = json.loads(shell)
        deck["ContainedObjects"] = [json.loads(c) for c in g.CUBE_CARDS[key].values()]
        infos = list(g.CUBE_INFOS[key].values())
        assert len(infos) == len(deck["ContainedObjects"])
        for card, info in zip(deck["ContainedObjects"], infos):
            assert info["id"] == json.loads(card["GMNotes"]).get("id"), "CUBE_INFOS follows the cards"
            assert next(iter(card)) == "GUID", "the script drops a copy's GUID by its place"
        decks[key] = deck
    return decks


NORMAL = {"id": "n1", "name": "Lightning Bolt", "type_line": "Instant", "mana_cost": "{R}",
          "oracle_text": "Deal 3.", "image_uris": {"large": "https://x/large/front/a/b/n1.jpg"}}
DFC = {"id": "d1", "name": "Delver // Aberration", "card_faces": [
    {"name": "Delver", "type_line": "Creature", "mana_cost": "{U}", "oracle_text": "Flip.",
     "power": "1", "toughness": "1", "image_uris": {"large": "https://x/large/front/c/d/d1.jpg"}},
    {"name": "Aberration", "type_line": "Creature", "mana_cost": "", "oracle_text": "Flying",
     "power": "3", "toughness": "2", "image_uris": {"large": "https://x/large/back/c/d/d1.jpg"}}]}
SPLIT = {"id": "s1", "name": "Fire // Ice", "image_uris": {"large": "https://x/large/front/e/f/s1.jpg"},
         "card_faces": [{"name": "Fire", "type_line": "Instant", "mana_cost": "{1}{R}", "oracle_text": "2 dmg."},
                        {"name": "Ice", "type_line": "Instant", "mana_cost": "{1}{U}", "oracle_text": "Tap."}]}


def test_parses_normal_dfc_and_split_cards() -> None:
    bolt = card_from_scryfall(NORMAL)
    assert bolt.back is None and "Deal 3." in bolt.front.text

    delver = card_from_scryfall(DFC)
    assert delver.front.name == "Delver" and delver.back is not None
    assert delver.back.image_url.endswith("/back/c/d/d1.jpg")
    assert "[b]3/2[/b]" in delver.back.text

    fire_ice = card_from_scryfall(SPLIT)
    assert fire_ice.back is None
    assert "Fire" in fire_ice.front.text and "Ice" in fire_ice.front.text


def test_color_identity_is_kept_in_wubrg_order() -> None:
    assert card_from_scryfall({**SPLIT, "color_identity": ["R", "U"]}).colors == "UR"
    assert card_from_scryfall({**NORMAL, "color_identity": ["R"]}).colors == "R"
    assert card_from_scryfall({**NORMAL, "color_identity": []}).colors == ""
    assert card_from_scryfall(DFC).colors == "", "no identity listed: colorless"


def _cards(n: int, dfc_every: int = 0) -> list[Card]:
    out = []
    for i in range(n):
        back = Face(f"B{i}", "", f"u/back/{i}") if dfc_every and i % dfc_every == 0 else None
        out.append(Card(f"id{i}", Face(f"C{i}", "", f"u/front/{i}"), back))
    return out


def test_slots_fill_sheets_in_order() -> None:
    fronts, backs = assign_slots(_cards(200, dfc_every=10))
    assert fronts[0].card_id == 100 and fronts[22].card_id == 122
    assert fronts[23].card_id == 200  # sheet 2 starts after 23 cards
    assert backs[0] is not None and backs[0].sheet_id == BACK_SHEET_BASE
    assert backs[1] is None
    assert len({f.card_id for f in fronts}) == 200


def test_render_sheet_size(tmp_path: Path) -> None:
    img_path = tmp_path / "c.jpg"
    Image.new("RGB", (488, 680), "red").save(img_path)
    sheet = sh.render_sheet([img_path] * 3)
    assert sheet.size == (sh.CARD_W * 6, sh.CARD_H * 4) == (4032, 3744)
    assert max(sheet.size) <= 4096


def test_save_structure() -> None:
    cards = _cards(140, dfc_every=7)
    fronts, backs = assign_slots(cards)
    ids = {s.sheet_id for s in fronts} | {b.sheet_id for b in backs if b}
    sheets = {i: Sheet(i, f"s{i}.jpg", f"https://h/s{i}.jpg") for i in ids}
    save = build_save([Cube("lsv", "LSV Cube", cards)], sheets, "https://h/back.jpg")

    assert not [o for o in save["ObjectStates"] if o["Name"] == "Deck"], "no cube on the table: the script spawns it"
    deck = _cube_decks(save)["lsv"]
    assert deck["GUID"] == "c00001" and len(deck["ContainedObjects"]) == 140
    assert deck["DeckIDs"] == [c["CardID"] for c in deck["ContainedObjects"]]
    guids = [c["GUID"] for c in deck["ContainedObjects"]]
    guids += [c["States"]["2"]["GUID"] for c in deck["ContainedObjects"] if "States" in c]
    assert len(guids) == len(set(guids))
    assert sum(1 for c in deck["ContainedObjects"] if "States" in c) == 20
    assert all(int(k) < BACK_SHEET_BASE for k in deck["CustomDeck"])

    names = [(o["Name"], o.get("FogColor")) for o in save["ObjectStates"] if o["Name"] != "Deck"]
    assert names == [("HandTrigger", "White"), ("HandTrigger", "Red")], "no hidden-zone blocks on the table"
    assert "DraftCore" in save["LuaScript"] and "onStartClicked" in save["XmlUI"]


def test_cards_carry_deck_editor_data_and_basics_reach_the_script() -> None:
    import json

    cards = [Card("a", Face("Bolt", "", "u/a"), cmc=1, is_land=False, colors="R"),
             Card("b", Face("Wasteland", "", "u/b"), cmc=0, is_land=True)]
    basics = [Card("p", Face("Plains", "", "u/p"), is_land=True)]
    fronts, _ = assign_slots(cards + basics)
    sheets = {s.sheet_id: Sheet(s.sheet_id, "s.jpg", "https://h/s.jpg") for s in fronts}
    save = build_save([Cube("lsv", "LSV Cube", cards)], sheets, "https://h/back.jpg", basics)

    deck = _cube_decks(save)["lsv"]
    notes = [json.loads(c["GMNotes"]) for c in deck["ContainedObjects"]]
    assert notes == [{"id": "a", "cmc": 1, "land": False, "basic": False, "colors": "R"},
                     {"id": "b", "cmc": 0, "land": True, "basic": False, "colors": ""}]
    header = save["LuaScript"].split("\n", 1)[0]
    lands = json.loads(header.removeprefix("BASIC_LANDS_JSON = [==[").removesuffix("]==]"))
    assert [b["Nickname"] for b in lands] == ["Plains"]
    assert json.loads(lands[0]["GMNotes"])["basic"] is True
    assert lands[0]["CardID"] == fronts[2].card_id, "basics sit on the sheets after the cube's cards"


# ------------------------------------------------------------------ tokens


def test_bundled_token_list_parses() -> None:
    from draft_duel.tokens import load_tokens

    tokens = load_tokens()
    by_label = {t.label: t for t in tokens}
    assert len(by_label) == len(tokens) >= 50, "labels are unique"
    treasure = by_label["Treasure"]
    assert treasure.text.startswith("Token Artifact") and "Ragavan, Nimble Pilferer" in treasure.makers
    assert "Minsc & Boo, Timeless Heroes" in by_label["Boo 1/1"].makers, "commas inside names survive"
    assert by_label["Day // Night"].back_url and not treasure.back_url


def test_makers_match_cube_cards_by_any_face_name() -> None:
    from draft_duel.models import Token
    from draft_duel.tokens import match_makers

    tokens = [Token("Treasure", "", "u/t", makers=("Fable // Reflection", "Ragavan")),
              Token("Clue", "", "u/c", makers=("Not In Cube",))]
    cards = [Card("f", Face("Fable", "", "u/f"), Face("Reflection", "", "u/r")), Card("r", Face("Ragavan", "", "u/g"))]
    used, makers, missing = match_makers(tokens, cards)
    assert [t.label for t in used] == ["Treasure"]
    assert makers == {"f": ["Treasure"], "r": ["Treasure"]}
    assert missing == ["Not In Cube"]


def test_tokens_reach_the_script_with_their_own_sheet() -> None:
    import json

    from draft_duel.models import Token
    from draft_duel.tts_save import TOKEN_SHEET_BASE, assign_token_slots

    cards = [Card("a", Face("Ragavan", "", "u/a"))]
    tokens = [Token("Treasure", "Token Artifact", "u/t"), Token("Day // Night", "Card", "u/d", "u/n")]
    slots = assign_token_slots(tokens)
    assert [s.card_id for s, _ in slots] == [TOKEN_SHEET_BASE * 100, TOKEN_SHEET_BASE * 100 + 1]
    assert slots[0][1] is None and slots[1][1] is not None and slots[1][1].index == 2, "backs follow the fronts"

    fronts, _ = assign_slots(cards)
    ids = {s.sheet_id for s in fronts} | {TOKEN_SHEET_BASE}
    sheets = {i: Sheet(i, f"s{i}.jpg", f"https://h/s{i}.jpg") for i in ids}
    save = build_save([Cube("lsv", "LSV Cube", cards)], sheets, "https://h/back.jpg", tokens=tokens, makers={"a": ["Treasure"]})
    g = _script_globals(save, "TOKEN_CARDS", "TOKEN_MAKERS")
    assert {k: list(v.values()) for k, v in g.TOKEN_MAKERS.items()} == {"a": ["Treasure"]}
    data = {"tokens": {label: json.loads(card) for label, card in g.TOKEN_CARDS.items()}}
    treasure = data["tokens"]["Treasure"]
    assert treasure["Nickname"] == "Treasure" and json.loads(treasure["GMNotes"]) == {"token": "Treasure"}
    assert list(treasure["CustomDeck"]) == [str(TOKEN_SHEET_BASE)]
    assert "States" in data["tokens"]["Day // Night"], "double-faced tokens can be flipped"


def test_swap_cards_replaces_by_name_in_place() -> None:
    from draft_duel.sources import swap_cards

    cards = [Card("a", Face("Bolt", "", "u/a")), Card("c", Face("Cogwork Librarian", "", "u/c"))]
    tutor = Card("t", Face("Booster Tutor", "", "u/t"))
    swapped, absent = swap_cards(cards, {"Cogwork Librarian": tutor, "Not Here": tutor})
    assert [c.front.name for c in swapped] == ["Bolt", "Booster Tutor"]
    assert absent == ["Not Here"]


# ------------------------------------------------------------------ playmats


def test_playmats_render_distinct_images_of_the_mat_shape(tmp_path: Path) -> None:
    from draft_duel import playmats

    written = playmats.render_all(tmp_path)
    assert len(written) == len(playmats.THEMES) >= 10
    names = [n for n, _, _ in written]
    files = [f for _, f, _ in written]
    assert len(set(files)) == len(files), "every mat looks different (content-hashed names)"
    with Image.open(tmp_path / files[0]) as img:
        assert img.size == playmats.MAT_SIZE
    with Image.open(tmp_path / written[0][2]) as thumb:
        assert thumb.size == playmats.THUMB_SIZE
    assert playmats.render_all(tmp_path) == written, "drawing is deterministic"
    assert all(n.isprintable() and not any(c in n for c in '<>&"') for n in names)


def test_playmats_show_the_zone_board_where_it_lies(tmp_path: Path) -> None:
    # Seen in TTS: a mat covered the Library / Graveyard / Exile column painted on the table under it.
    import re

    import pytest

    from draft_duel import playmats, zones

    lua = (Path(__file__).parents[1] / "src/draft_duel/lua/table.lua").read_text()
    assert float(re.search(r"^MAT_D = ([\d.]+)", lua, re.M).group(1)) == playmats.MAT_UNITS[1]
    assert float(re.search(r"^MAT_Z = ([\d.]+)", lua, re.M).group(1)) == playmats.MAT_MID
    assert playmats.MAT_UNITS[0] / playmats.MAT_UNITS[1] == pytest.approx(playmats.W / playmats.H, rel=0.01)

    plain = Image.new("RGB", playmats.MAT_SIZE, (200, 0, 0))
    mat = playmats.with_zones(plain)
    px = playmats.W / playmats.MAT_UNITS[0]
    b = zones.BOARD

    def at(u: float, d: float) -> tuple[int, int]:
        return round((u + playmats.MAT_UNITS[0] / 2) * px), round((d - playmats.MAT_MID + playmats.MAT_UNITS[1] / 2) * px)

    for slot in zones.SLOTS.values():  # each slot's centre is painted (not the red art)
        assert mat.getpixel(at(b["u"], slot["d"])) != (200, 0, 0)
    assert mat.getpixel(at(b["u"] - b["w"] / 2 - 0.3, b["d"])) == (200, 0, 0), "the art left of the board is kept"
    assert mat.getpixel(at(0, 9.5)) == (200, 0, 0)

    written = playmats.render_all(tmp_path)
    with Image.open(tmp_path / written[0][1]) as img, Image.open(tmp_path / written[0][2]) as thumb:
        board_px = img.convert("RGB").getpixel(at(b["u"], zones.SLOTS["exile"]["d"]))
        assert board_px == pytest.approx(mat.getpixel(at(b["u"], zones.SLOTS["exile"]["d"])), abs=12), "saved mats carry it"
        assert thumb.size == playmats.THUMB_SIZE


def test_playmats_reach_the_script_and_the_dropdowns() -> None:
    import json

    cards = [Card("a", Face("Bolt", "", "u/a"))]
    fronts, _ = assign_slots(cards)
    sheets = {s.sheet_id: Sheet(s.sheet_id, "s.jpg", "https://h/s.jpg") for s in fronts}
    mats = [{"name": "Volcano", "url": "https://h/v.jpg", "thumb": "https://h/vt.jpg"},
            {"name": "Dragon's Hoard", "url": "https://h/d.jpg", "thumb": "https://h/dt.jpg"}]
    save = build_save([Cube("lsv", "LSV Cube", cards)], sheets, "https://h/back.jpg", mats=mats)
    line = next(l for l in save["LuaScript"].splitlines() if l.startswith("MATS_JSON = "))
    assert json.loads(line.removeprefix("MATS_JSON = [==[").removesuffix("]==]")) == mats
    xml = save["XmlUI"]
    assert "<!--MAT_PICKERS-->" not in xml
    for color in ("White", "Red"):
        assert f'id="matPicker_{color}" visibility="{color}"' in xml and f'id="matPick_{color}_0"' in xml
        assert f'id="matPick_{color}_2" onClick="onMatPick" image="matthumb2"' in xml
    assert xml.count(">Dragon's Hoard</Text>") == 2, "one picker per seat"
    assert save["CustomUIAssets"] == [{"Type": 0, "Name": "matthumb1", "URL": "https://h/vt.jpg"},
                                      {"Type": 0, "Name": "matthumb2", "URL": "https://h/dt.jpg"}]
    import xml.etree.ElementTree as ET
    ET.fromstring(f"<root>{xml}</root>")  # well-formed


def test_pictures_in_the_playmats_folder_become_mats(tmp_path: Path) -> None:
    from draft_duel import playmats

    folder = tmp_path / "playmats"
    folder.mkdir()
    picture = Image.new("RGB", (1600, 900), (180, 25, 26))  # a 16:9 red wallpaper...
    picture.paste((0, 0, 0), (600, 300, 1000, 900))         # ...with a black figure
    picture.save(folder / "Black_Clover.png")
    (folder / "notes.txt").write_text("not a picture")

    assert playmats.custom_mats(folder) == [("Black Clover", folder / "Black_Clover.png")]
    mat = playmats.fit_image(folder / "Black_Clover.png")
    assert mat.size == playmats.MAT_SIZE
    r, g, b = mat.getpixel((5, 5))
    assert abs(r - 180) < 6 and g < 40 and b < 40, "the sides are filled with the picture's edge colour"
    assert mat.getpixel((playmats.W // 2, playmats.H - 5)) == (0, 0, 0), "the whole picture is shown, centred"

    written = playmats.render_all(tmp_path / "out", folder)
    assert [n for n, _, _ in written][-1] == "Black Clover" and len(written) == len(playmats.THEMES) + 1


# ------------------------------------------------------------------ cubes

MTGO_PAGE = """<html><body>
<h1 class="accordion">Starting October 7 - Vintage Cube Full Card List</h1>
<table><tr><td><strong>Color</strong></td><td><strong>Card</strong></td></tr>
{current}</table>
<h1 class="accordion">Changelist October 7</h1>
<table><tr><td>Color</td><td>In</td><td>Color</td><td>Out</td></tr>
<tr><td>White</td><td>Balance</td><td>White</td><td>Wrath of God</td></tr></table>
<h1 class="accordion">Through October 6 - Vintage Cube Full Card List</h1>
<table><tr><td>Color</td><td>Card</td></tr><tr><td>White</td><td>Wrath of God</td></tr></table>
</body></html>"""


def test_mtgo_page_gives_the_latest_full_list() -> None:
    rows = "".join(f"<tr><td>Blue</td><td>Card {i}</td></tr>" for i in range(150))
    rows += "<tr><td>Black</td><td>Bitterblossom &amp; Friends</td></tr><tr><td>Gold</td><td>Life // Death</td></tr>"
    names = parse_mtgo_cardlist(MTGO_PAGE.format(current=rows))
    assert len(names) == 152 and names[0] == "Card 0"
    assert names[-2:] == ["Bitterblossom & Friends", "Life // Death"], "entities decoded, split names kept"
    assert "Wrath of God" not in names, "the previous iteration's list is ignored"


def test_mtgo_page_without_a_full_list_is_an_error() -> None:
    import pytest

    with pytest.raises(ValueError):
        parse_mtgo_cardlist("<html>maintenance</html>")
    with pytest.raises(ValueError, match="truncated"):
        parse_mtgo_cardlist(MTGO_PAGE.format(current="<tr><td>Blue</td><td>Ancestral Recall</td></tr>"))


def test_cubes_resolve_by_key_or_cubecobra_id() -> None:
    import pytest

    assert resolve("lsv") == CUBES["lsv"] and resolve("vintage").kind == "mtgo"
    custom = resolve("cubecobra:My Pauper Cube")
    assert (custom.key, custom.kind, custom.ref) == ("my-pauper-cube", "cubecobra", "My Pauper Cube")
    with pytest.raises(ValueError):
        resolve("legacy")


def test_lua_long_string_never_ends_early() -> None:
    assert lua_long_string("abc") == "[==[abc]==]"
    assert lua_long_string("x]==]y") == "[===[x]==]y]===]"


def test_save_offers_every_cube_with_the_first_on_the_table() -> None:
    import json
    import re

    lsv, vintage = _cards(70), _cards(80, dfc_every=8)
    fronts, backs = assign_slots(lsv + vintage)
    ids = {s.sheet_id for s in fronts} | {b.sheet_id for b in backs if b}
    sheets = {i: Sheet(i, f"s{i}.jpg", f"https://h/s{i}.jpg") for i in ids}
    save = build_save([Cube("lsv", "LSV Cube", lsv), Cube("vintage", "MTGO Vintage Cube", vintage)],
                      sheets, "https://h/back.jpg")

    assert not [o for o in save["ObjectStates"] if o["Name"] == "Deck"]
    table_deck = _cube_decks(save)["lsv"]
    assert table_deck["GUID"] == "c00001" and table_deck["Nickname"] == "LSV Cube"
    assert len(table_deck["ContainedObjects"]) == 70

    script = save["LuaScript"]
    cubes = json.loads(re.search(r"^CUBES_JSON = \[==\[(.*)\]==\]$", script, re.MULTILINE).group(1))
    assert cubes == [{"key": "lsv", "name": "LSV Cube", "count": 70},
                     {"key": "vintage", "name": "MTGO Vintage Cube", "count": 80}]
    vintage_deck = _cube_decks(save)["vintage"]
    assert vintage_deck["Nickname"] == "MTGO Vintage Cube" and len(vintage_deck["ContainedObjects"]) == 80

    guids = [c["GUID"] for d in (table_deck, vintage_deck) for c in d["ContainedObjects"]]
    assert len(guids) == len(set(guids)), "card GUIDs are unique across cubes"
    lsv_sheets = {s.sheet_id for s in fronts[:70]}
    assert {int(k) for k in table_deck["CustomDeck"]} == lsv_sheets, "a deck only loads its own sheets"
    assert 'id="cubePick_White_2"' in save["XmlUI"] and 'id="cubeButton_Red"' in save["XmlUI"]
    assert save["Note"] == "", "no notes panel over the table"


def test_a_single_cube_save_has_no_picker() -> None:
    cards = _cards(10)
    fronts, _ = assign_slots(cards)
    sheets = {s.sheet_id: Sheet(s.sheet_id, "s.jpg", "https://h/s.jpg") for s in fronts}
    save = build_save([Cube("lsv", "LSV Cube", cards)], sheets, "https://h/back.jpg")
    assert "cubePick_" not in save["XmlUI"]


# ------------------------------------------------------------------ zone board


def test_zone_board_image_matches_its_layout_and_reaches_the_script(tmp_path: Path) -> None:
    import json

    from draft_duel import zones

    name = zones.render_all(tmp_path)
    assert zones.render_all(tmp_path) == name, "drawing is deterministic"
    with Image.open(tmp_path / name) as img:
        w, h = img.size
    assert abs(w / h - zones.BOARD["w"] / zones.BOARD["h"]) < 0.01, "a tile's width follows the image"
    top, bottom = zones.BOARD["d"] - zones.BOARD["h"] / 2, zones.BOARD["d"] + zones.BOARD["h"] / 2
    for area in (*zones.SLOTS.values(), *zones.BUTTONS.values()):
        assert top < area["d"] - area["h"] / 2 and area["d"] + area["h"] / 2 < bottom, "inside the board"
    assert zones.BOARD["u"] + zones.BOARD["w"] / 2 <= 22, "inside the 44-wide playmat"

    cards = [Card("a", Face("Bolt", "", "u/a"))]
    fronts, _ = assign_slots(cards)
    sheets = {s.sheet_id: Sheet(s.sheet_id, "s.jpg", "https://h/s.jpg") for s in fronts}
    save = build_save([Cube("lsv", "LSV Cube", cards)], sheets, "https://h/back.jpg", zones_url="https://h/z.jpg")
    line = next(x for x in save["LuaScript"].splitlines() if x.startswith("ZONES_JSON = "))
    data = json.loads(line.removeprefix("ZONES_JSON = [==[").removesuffix("]==]"))
    assert data["url"] == "https://h/z.jpg" and data["slots"] == zones.SLOTS
    plain = build_save([Cube("lsv", "LSV Cube", cards)], sheets, "https://h/back.jpg")
    assert "ZONES_JSON = [==[{}]==]" in plain["LuaScript"], "no image, no board"


# ------------------------------------------------------------------ table top


def test_table_image_fits_the_custom_table_and_reaches_the_save(tmp_path: Path) -> None:
    from draft_duel import tabletop, zones

    name = tabletop.render_all(tmp_path)
    assert tabletop.render_all(tmp_path) == name, "drawing is deterministic"
    with Image.open(tmp_path / name) as img:
        w, h = img.size
    assert max(w, h) <= 4096
    assert abs(w / h - tabletop.TABLE_W / tabletop.TABLE_H) < 0.005, "TTS stretches the image over the table"
    assert tabletop.PANEL_W >= 44, "the painted mat is at least as wide as the in-game playmat"
    assert zones.BOARD["u"] + zones.BOARD["w"] / 2 < tabletop.PANEL_W / 2, "the zone slots are on the painted mat"
    assert tabletop.MAT_MID + tabletop.MAT_D / 2 + tabletop.FRAME < tabletop.TABLE_H / 2

    cards = [Card("a", Face("Bolt", "", "u/a"))]
    fronts, _ = assign_slots(cards)
    sheets = {s.sheet_id: Sheet(s.sheet_id, "s.jpg", "https://h/s.jpg") for s in fronts}
    save = build_save([Cube("lsv", "LSV Cube", cards)], sheets, "https://h/back.jpg", table_url="https://h/t.jpg")
    assert save["Table"] == "Table_Custom" and save["TableURL"] == "https://h/t.jpg"
    plain = build_save([Cube("lsv", "LSV Cube", cards)], sheets, "https://h/back.jpg")
    assert plain["Table"] == "Table_RPG" and "TableURL" not in plain


# ------------------------------------------------------------------ table props


def test_props_are_read_from_the_edh_save_locked_and_never_collide(tmp_path: Path) -> None:
    import json

    from draft_duel import props

    wanted = [g for guids in props.PROP_GUIDS.values() for g in guids]
    objs = [{"GUID": g, "Name": "Infinite_Bag", "Locked": False,
             "ContainedObjects": [{"GUID": "c00001", "Name": "Die_20"}]} for g in wanted]
    objs.append({"GUID": "ffffff", "Name": "Custom_Token", "Nickname": "Card Importer"})  # not a prop
    save_file = tmp_path / f"{props.WORKSHOP_ID}.json"
    save_file.write_text(json.dumps({"ObjectStates": objs}), encoding="utf-8")

    loaded = props.load_props(save_file)
    assert [o["GUID"] for o in loaded] == wanted and all(o["Locked"] for o in loaded)
    assert props.load_props(None) == [] and props.load_props(tmp_path / "missing.json") == []

    cards = [Card("a", Face("Bolt", "", "u/a"))]
    fronts, _ = assign_slots(cards)
    sheets = {s.sheet_id: Sheet(s.sheet_id, "s.jpg", "https://h/s.jpg") for s in fronts}
    save = build_save([Cube("lsv", "LSV Cube", cards)], sheets, "https://h/back.jpg", props=loaded)

    def guids(o):
        return [o["GUID"]] + [g for c in o.get("ContainedObjects") or [] for g in guids(c)]
    every = [g for o in save["ObjectStates"] for g in guids(o)]
    assert len(every) == len(set(every)), "no GUID is used twice"
    reserved = set(guids(_cube_decks(save)["lsv"]))
    assert "c00001" in reserved and not reserved & set(every), "props never take a GUID the cube deck will use"
    assert len(save["ObjectStates"]) == 2 + len(wanted)


def test_props_name_what_the_edh_mod_no_longer_has(tmp_path: Path) -> None:
    import json

    import pytest

    from draft_duel import props

    save_file = tmp_path / "edh.json"
    save_file.write_text(json.dumps({"ObjectStates": []}), encoding="utf-8")
    with pytest.raises(KeyError, match="no longer has props"):
        props.load_props(save_file)


def test_prop_cards_move_from_dead_scryfall_hosts_onto_our_sheets() -> None:
    from draft_duel import props

    def card(guid: str, url: str, card_id: int) -> dict:
        return {"GUID": guid, "Name": "Card", "CardID": card_id,
                "CustomDeck": {str(card_id // 100): {"FaceURL": url, "BackURL": "https://dead/back.jpg",
                                                     "NumWidth": 1, "NumHeight": 1}}}
    old = "https://c1.scryfall.com/file/scryfall-cards/normal/front/5/8/aaa.jpg"
    deck = {"GUID": "d40d7e", "Name": "Deck", "DeckIDs": [5500, 5400],
            "CustomDeck": {}, "ContainedObjects": [card("x1", old, 5500),
                                                   card("x2", "https://cards.scryfall.io/large/back/2/c/bbb.jpg?1", 5400)]}
    bag = {"GUID": "a87f74", "Name": "Custom_Model_Bag", "ContainedObjects": [card("x3", old, 100)]}
    steam = {"GUID": "b1", "Name": "Card", "CardID": 200,
             "CustomDeck": {"2": {"FaceURL": "https://steamusercontent-a.akamaihd.net/ugc/1/", "BackURL": "b"}}}

    faces = props.card_faces([deck, bag, steam])
    assert faces == ["https://cards.scryfall.io/large/front/5/8/aaa.jpg",
                     "https://cards.scryfall.io/large/back/2/c/bbb.jpg?1"], "deduplicated, current host, Steam untouched"
    base = props.PROP_SHEET_BASE
    entry = {base: {"FaceURL": "https://h/props01.jpg", "BackURL": "https://h/back.jpg", "NumWidth": 10, "NumHeight": 7}}
    new_deck, new_bag, new_steam = props.rehost([deck, bag, steam], faces, entry, per_sheet=69)
    assert [c["CardID"] for c in new_deck["ContainedObjects"]] == [base * 100, base * 100 + 1]
    assert new_deck["DeckIDs"] == [base * 100, base * 100 + 1] and set(new_deck["CustomDeck"]) == {str(base)}
    assert new_bag["ContainedObjects"][0]["CardID"] == base * 100, "the same image shares a slot"
    assert new_steam == steam and deck["DeckIDs"] == [5500, 5400], "originals are left alone"


def test_custom_tokens_and_double_faced_prop_cards_are_rehosted_too() -> None:
    from draft_duel import props

    old_png = "https://c1.scryfall.com/file/scryfall-cards/png/front/4/7/poison.png?1"
    bag = {"GUID": "81ae86", "Name": "Custom_Model_Infinite_Bag",
           "ContainedObjects": [{"GUID": "t1", "Name": "Custom_Token", "CustomImage": {"ImageURL": old_png}}]}
    label = {"GUID": "b86992", "Name": "Custom_Token", "CustomImage": {"ImageURL": old_png}}
    day = {"GUID": "c1", "Name": "Card", "CardID": 100,
           "CustomDeck": {"1": {"FaceURL": "https://c1.scryfall.com/file/scryfall-cards/normal/front/9/c/day.jpg"}},
           "States": {"2": {"GUID": "c2", "Name": "Card", "CardID": 200, "CustomDeck": {
               "2": {"FaceURL": "https://c1.scryfall.com/file/scryfall-cards/normal/back/9/c/day.jpg"}}}}}

    assert props.token_images([bag, label]) == ["https://cards.scryfall.io/png/front/4/7/poison.png?1"]
    new_bag, new_label = props.rehost_tokens([bag, label], {props.token_images([bag])[0]: "https://h/poison.png"})
    assert new_bag["ContainedObjects"][0]["CustomImage"]["ImageURL"] == "https://h/poison.png"
    assert new_label["CustomImage"]["ImageURL"] == "https://h/poison.png"

    faces = props.card_faces([day])
    assert len(faces) == 2, "the Night face is a card state and is rehosted too"
    (new_day,) = props.rehost([day], faces, {props.PROP_SHEET_BASE: {"FaceURL": "https://h/p.jpg"}}, per_sheet=69)
    assert new_day["States"]["2"]["CardID"] == props.PROP_SHEET_BASE * 100 + 1


def test_build_names_sheets_the_branch_lacks(tmp_path: Path, monkeypatch) -> None:
    import subprocess

    from draft_duel import cli

    for name in ("front01-aaa.jpg", "front09-new.jpg", "proptoken01-bbb.png"):
        (tmp_path / name).write_bytes(b"x")
    calls: list[tuple[str, ...]] = []

    def fake_git(*args: str) -> str:
        calls.append(args)
        return "sheets/front01-aaa.jpg\nsheets/front09-old.jpg\nsheets/proptoken01-bbb.png"

    monkeypatch.setattr(cli, "_git", fake_git)
    assert cli.unpublished_sheets("main", tmp_path) == ["front09-new.jpg"]
    assert calls == [("ls-tree", "--name-only", "origin/main", "sheets/")]

    def no_branch(*args: str) -> str:
        raise subprocess.CalledProcessError(128, "git")

    monkeypatch.setattr(cli, "_git", no_branch)
    assert len(cli.unpublished_sheets("gone", tmp_path)) == 3, "an unknown branch has none of them"


# ------------------------------------------------------------------ four players


def test_four_player_save_seats_four_and_runs_the_queue_draft() -> None:
    import json
    import xml.etree.ElementTree as ET

    from draft_duel import zones
    from draft_duel.seats import FOUR

    cards = [Card("a", Face("Bolt", "", "u/a"))]
    fronts, _ = assign_slots(cards)
    sheets = {s.sheet_id: Sheet(s.sheet_id, "s.jpg", "https://h/s.jpg") for s in fronts}
    mats = [{"name": "Volcano", "url": "https://h/v38.jpg", "thumb": "https://h/vt.jpg"}]
    save = build_save([Cube("lsv", "LSV Cube", cards), Cube("vintage", "Vintage", cards)], sheets,
                      "https://h/back.jpg", mats=mats, zones_url="https://h/z.jpg", table=FOUR)
    assert save["SaveName"] == "Draft Duel 4P" and save["Note"] == ""

    hands = [o for o in save["ObjectStates"] if o["Name"] == "HandTrigger"]
    assert [h["FogColor"] for h in hands] == ["White", "Red", "Green", "Blue"]
    for h, seat in zip(hands, FOUR.seats, strict=True):
        t = h["Transform"]
        assert t["posX"] == seat.x and t["posZ"] == seat.side * FOUR.hand_d
        assert t["scaleX"] / 2 < abs(seat.x), "a hand zone stays in its own quarter"
    assert _cube_decks(save)["lsv"]["Transform"]["posX"] == 0

    lua = save["LuaScript"]
    seats_line = next(x for x in lua.splitlines() if x.startswith("SEATS_JSON = "))
    assert json.loads(seats_line.removeprefix("SEATS_JSON = [==[").removesuffix("]==]")) == FOUR.script_header()
    zones_line = next(x for x in lua.splitlines() if x.startswith("ZONES_JSON = "))
    board = json.loads(zones_line.removeprefix("ZONES_JSON = [==[").removesuffix("]==]"))["board"]
    assert board == zones.layout_for(FOUR.mat_w)["board"]
    assert "QueueDraft = {}" in lua and "DraftCore = {}" in lua

    xml = save["XmlUI"]
    ET.fromstring(f"<root>{xml}</root>")  # well-formed
    for color in FOUR.colors:
        for element in ("matButton", "cubeButton", "deck", "ready", "matPicker", "cubePicker"):
            assert xml.count(f'id="{element}_{color}"') == 1, f"{element} for {color}"
        assert f'id="land_{color}_Forest"' in xml
    assert "{seat}" not in xml and "<!--SEAT-->" not in xml


def test_eight_player_save_seats_four_humans_in_a_pod_of_eight() -> None:
    import json

    from draft_duel.seats import EIGHT, FOUR, TABLES

    assert TABLES[8] is EIGHT and EIGHT.seats == FOUR.seats, "the pod sits at the four-player table"
    assert EIGHT.cpus == ("CPU 1", "CPU 2", "CPU 3", "CPU 4")
    assert EIGHT.pod[::2] == FOUR.colors, "a CPU sits between each pair of players, passing order kept"
    assert "draft" not in FOUR.script_header()

    cards = [Card("a", Face("Bolt", "", "u/a"), colors="R")]
    fronts, _ = assign_slots(cards)
    sheets = {s.sheet_id: Sheet(s.sheet_id, "s.jpg", "https://h/s.jpg") for s in fronts}
    save = build_save([Cube("lsv", "LSV Cube", cards)], sheets, "https://h/back.jpg",
                      zones_url="https://h/z.jpg", table=EIGHT)
    assert save["SaveName"] == "Draft Duel 8P" and save["Note"] == ""
    assert [h["FogColor"] for h in save["ObjectStates"] if h["Name"] == "HandTrigger"] == list(FOUR.colors)
    lua = save["LuaScript"]
    seats_line = next(x for x in lua.splitlines() if x.startswith("SEATS_JSON = "))
    header = json.loads(seats_line.removeprefix("SEATS_JSON = [==[").removesuffix("]==]"))
    assert header["draft"] == {"order": list(EIGHT.pod), "pack": 15, "picks": 1, "sync": True, "bots": "colors"}
    assert "BotDrafter = {}" in lua and "QueueDraft = {}" in lua
    assert 'id="ready_CPU' not in save["XmlUI"], "CPU seats get no UI"


def test_the_duel_ui_keeps_its_two_seats() -> None:
    from draft_duel.tts_save import global_xml

    xml = global_xml()
    assert xml.count('id="ready_White"') == 1 and xml.count('id="ready_Red"') == 1
    assert "Green" not in xml and "{seat}" not in xml


def test_four_player_zone_layout_fits_the_narrow_mat_and_quarter() -> None:
    from draft_duel import zones
    from draft_duel.seats import FOUR

    assert zones.layout_for(44.0) is zones.LAYOUT
    lay = zones.layout_for(FOUR.mat_w)
    b = lay["board"]
    assert b["u"] + b["w"] / 2 <= FOUR.mat_w / 2, "the board lies on the playmat"
    side = [x for x in lay["buttons"].values() if "u" in x]
    assert all(x["u"] + x["w"] / 2 < FOUR.panel_w / 2 for x in side), "Scry / Surveil / Mulligan on the painted mat"
    edge = 17.5  # the mat's hand-side edge (MAT_Z 9.5 + 16 / 2)
    for spot in (lay["sideboard"], *lay["dice"]):
        assert edge < spot["d"] < FOUR.hand_d - 2, "between the mat and the hand zone"
        assert abs(spot["u"]) < FOUR.seats[0].x


def test_four_player_table_and_mats_render(tmp_path: Path) -> None:
    import pytest

    from draft_duel import playmats, tabletop, zones
    from draft_duel.seats import FOUR

    name = tabletop.render_all(tmp_path, FOUR)
    assert name.startswith("table4p-") and tabletop.render_all(tmp_path, FOUR) == name
    assert tabletop.render_all(tmp_path) != name
    for seat in FOUR.seats:
        assert abs(seat.x) + FOUR.panel_w / 2 + tabletop.FRAME <= tabletop.TABLE_W / 2, "panels stay on the image"

    narrow = playmats.render_narrow(tmp_path, FOUR.mat_w)
    assert [n for n, _ in narrow] == list(playmats.THEMES)
    with Image.open(tmp_path / narrow[0][1]) as img:
        assert img.size == playmats.quad_size(FOUR.mat_w)
        assert img.width / img.height == pytest.approx(FOUR.mat_w / 16, rel=0.01)
        px = img.width / FOUR.mat_w
        b = zones.layout_for(FOUR.mat_w)["board"]
        x = round((b["u"] + FOUR.mat_w / 2) * px)
        y = round((zones.SLOTS["exile"]["d"] - 9.5 + 8) * px)
        painted = img.convert("RGB").getpixel((x, y))
    plain = playmats.with_zones(Image.new("RGB", playmats.quad_size(FOUR.mat_w), (200, 0, 0)), FOUR.mat_w)
    assert painted == pytest.approx(plain.getpixel((x, y)), abs=12), "the zone board is painted where it lies"


# ---------------------------------------------------------------- Magic sets (8P play boosters)

def _print(number: str, name: str, rarity: str = "common", type_line: str = "Creature — Elf") -> dict:
    return {"id": f"p{number}", "name": name, "set": "tst", "collector_number": number, "rarity": rarity,
            "type_line": type_line, "image_uris": {"large": f"https://x/large/front/a/b/{number}.jpg"}}


def test_latest_sets_are_the_newest_released_paper_expansions() -> None:
    from datetime import date

    from draft_duel.sets import pick_latest

    sets = [
        {"code": "old", "set_type": "expansion", "released_at": "2026-01-01"},
        {"code": "mid", "set_type": "expansion", "released_at": "2026-06-01"},
        {"code": "new", "set_type": "expansion", "released_at": "2026-11-13"},
        {"code": "soon", "set_type": "expansion", "released_at": "2027-02-01"},  # not out yet
        {"code": "cmd", "set_type": "commander", "released_at": "2026-11-20"},
        {"code": "mb", "set_type": "draft_innovation", "released_at": "2026-10-19"},
        {"code": "dig", "set_type": "expansion", "released_at": "2026-11-01", "digital": True},
        {"code": "ancient", "set_type": "expansion", "released_at": "2020-01-01"},
    ]
    assert [s["code"] for s in pick_latest(sets, 3, date(2026, 11, 28))] == ["new", "mid", "old"]


def test_booster_pool_is_the_main_run_below_the_first_basic_land() -> None:
    from draft_duel.sets import booster_pool

    prints = [_print("1", "Elf", "common"), _print("2", "Dragon", "mythic"), _print("3", "Hall", "common", "Land"),
              _print("4", "Plains", "common", "Basic Land — Plains"),
              _print("5", "Island", "common", "Basic Land — Island"),
              _print("6", "Plains", "common", "Basic Land — Plains"),  # a second art: one Plains is enough
              _print("7", "Dragon", "mythic"),  # the borderless variant after the basics
              _print("2a", "Dragon", "mythic"), _print("★1", "Elf")]
    main, basics = booster_pool(list(reversed(prints)))
    assert [p["collector_number"] for p in main] == ["1", "2", "3"]
    assert [(p["name"], p["collector_number"]) for p in basics] == [("Plains", "4"), ("Island", "5")]


def test_set_cards_carry_rarity_and_basic_flags() -> None:
    card = card_from_scryfall(_print("9", "Forest", "common", "Basic Land — Forest"))
    assert card.rarity == "common" and card.basic and card.is_land
    assert card.front.image_url.endswith("/large/front/a/b/9.jpg")


def test_eight_player_save_offers_sets_after_cubes_without_moving_cube_slots() -> None:
    import json
    import re

    from draft_duel.seats import DUEL, EIGHT

    lsv = _cards(30)
    basics = [Card(f"b{i}", Face(n, "", f"u/basic/{i}"), is_land=True) for i, n in enumerate(["Plains", "Island"])]
    trk = [Card("t1", Face("Spock", "", "u/t1"), rarity="mythic", colors="U"),
           Card("t2", Face("Tribble", "", "u/t2"), rarity="common", colors="G"),
           Card("t3", Face("Plains", "", "u/t3"), is_land=True, rarity="common", basic=True)]
    fronts, backs = assign_slots(lsv + basics + trk)
    ids = {s.sheet_id for s in fronts} | {b.sheet_id for b in backs if b}
    sheets = {i: Sheet(i, f"s{i}.jpg", f"https://h/s{i}.jpg") for i in ids}
    star_trek = Cube("set-trk", "Star Trek", trk, booster=True)
    cube = Cube("lsv", "LSV Cube", lsv)

    eight = build_save([cube], sheets, "https://h/back.jpg", basics, table=EIGHT, sets=[star_trek])
    duel = build_save([cube], sheets, "https://h/back.jpg", basics, table=DUEL)
    plain_eight = build_save([cube], sheets, "https://h/back.jpg", basics, table=EIGHT)

    script = eight["LuaScript"]
    cubes = json.loads(re.search(r"^CUBES_JSON = \[==\[(.*)\]==\]$", script, re.MULTILINE).group(1))
    assert cubes == [{"key": "lsv", "name": "LSV Cube", "count": 30},
                     {"key": "set-trk", "name": "Star Trek", "count": 3, "booster": True, "kind": "play",
                      "pack": 14}]
    assert "set-trk" not in duel["LuaScript"], "sets are for the eight-player save only"
    set_deck = _cube_decks(eight)["set-trk"]
    infos = _script_globals(eight, "CUBE_INFOS").CUBE_INFOS["set-trk"]
    assert [(i["rarity"], i["basic"]) for i in infos.values()] == [("mythic", False), ("common", False), ("common", True)]
    notes = [json.loads(c["GMNotes"]) for c in set_deck["ContainedObjects"]]
    assert [(n["rarity"], n["basic"]) for n in notes] == [("mythic", False), ("common", False), ("common", True)]
    assert [c["CardID"] for c in set_deck["ContainedObjects"]] == [s.card_id for s in fronts[32:]]
    # The cube's deck, its basics and its cards' notes are the same with or without the sets.
    table_decks = [_cube_decks(save)["lsv"] for save in (eight, plain_eight)]
    assert table_decks[0] == table_decks[1]
    assert "rarity" not in table_decks[0]["ContainedObjects"][0]["GMNotes"]
    assert script.split("CUBES_JSON")[0] == plain_eight["LuaScript"].split("CUBES_JSON")[0], "same basic lands"
    assert "Choose the cube or set" in eight["XmlUI"] and "Star Trek  (set: play boosters)" in eight["XmlUI"]
    guids = [c["GUID"] for c in set_deck["ContainedObjects"] + table_decks[0]["ContainedObjects"]]
    assert len(guids) == len(set(guids))


def test_beta_and_older_sets_open_classic_boosters_and_sets_combine_on_the_command_line(monkeypatch) -> None:
    from draft_duel import cli
    from draft_duel.sets import DEFAULT_SETS, pack_kind

    assert pack_kind({"released_at": "1993-10-04"}) == "classic"
    assert pack_kind({"released_at": "2023-11-17"}) == "classic"
    assert pack_kind({"released_at": "2024-02-09"}) == pack_kind({"released_at": "2026-11-13"}) == "play"
    assert DEFAULT_SETS == ("latest:3", "leb", "un")

    class Client:
        def get(self, url: str):
            code = url.rsplit("/", 1)[1]
            return type("R", (), {"raise_for_status": lambda self: None,
                                  "json": lambda self: {"code": code, "name": code.upper()}})()

    latest = [{"code": "trk"}, {"code": "fra"}, {"code": "hob"}]
    monkeypatch.setattr(cli, "latest_sets", lambda client, n: latest[:n])
    assert [s["code"] for s in cli.pick_sets(Client(), "latest:3,leb")] == ["trk", "fra", "hob", "leb"]
    assert [s["code"] for s in cli.pick_sets(Client(), "leb, trk ,latest:2")] == ["leb", "trk", "fra"]
    assert cli.pick_sets(Client(), "none") == []


def test_classic_sets_are_labelled_by_pack_size_in_the_picker() -> None:
    from draft_duel.tts_save import cube_pickers

    xml = cube_pickers([{"key": "lsv", "name": "LSV Cube", "count": 516},
                        {"key": "set-leb", "name": "Limited Edition Beta", "count": 292, "booster": True,
                         "kind": "classic", "pack": 15},
                        {"key": "set-trk", "name": "Star Trek", "count": 311, "booster": True, "kind": "play",
                         "pack": 14}], ["White"])
    assert "Limited Edition Beta  (set: 15-card boosters)" in xml and "Star Trek  (set: play boosters)" in xml


def _token(id_: str, name: str, power: str | None = None, colors: tuple[str, ...] = (), text: str = "") -> dict:
    data = {"id": id_, "name": name, "type_line": f"Token Creature — {name}" if power else f"Token Artifact — {name}",
            "oracle_text": text, "colors": list(colors),
            "image_uris": {"large": f"https://x/large/front/t/k/{id_}.jpg"}}
    if power:
        data["power"], data["toughness"] = power, power
    return data


def test_cards_without_a_tokens_csv_row_get_scryfall_tokens() -> None:
    from draft_duel.models import Token
    from draft_duel.tokens import link_scryfall_tokens, token_label

    assert token_label(_token("a", "Bat", "1", ("B",))) == "Bat 1/1 Black"
    assert token_label(_token("b", "Construct", "4")) == "Construct 4/4 colorless"
    assert token_label(_token("c", "Treasure")) == "Treasure"
    assert token_label(_token("d", "Knight", "2", ("R", "W"))) == "Knight 2/2 White/Red"

    card = card_from_scryfall({**NORMAL, "id": "spock", "name": "Spock", "all_parts": [
        {"component": "combo_piece", "id": "spock"},
        {"component": "token", "id": "tribble"}, {"component": "token", "id": "treasure"}]})
    assert card.token_ids == ("tribble", "treasure")
    curated_card = Card("bolt", Face("Bolt", "", "u/b"), token_ids=("treasure",))
    plain = Card("elf", Face("Elf", "", "u/e"))
    catalog = [Token("Treasure", "Token Artifact — Treasure", "https://csv/treasure.jpg", makers=("Someone",)),
               Token("Goblin 1/1 Red", "Token Creature — Goblin", "https://csv/goblin.jpg", makers=("Bolt",))]
    found = {"tribble": _token("tribble", "Tribble", "1", ("G",)), "treasure": _token("treasure", "Treasure")}
    used, makers, gained = link_scryfall_tokens([card, curated_card, plain], found, [catalog[1]],
                                                {"bolt": ["Goblin 1/1 Red"]}, catalog)
    assert gained == 1
    assert makers == {"bolt": ["Goblin 1/1 Red"], "spock": ["Tribble 1/1 Green", "Treasure"]}, "curated rows win"
    assert [t.label for t in used] == ["Goblin 1/1 Red", "Tribble 1/1 Green", "Treasure"]
    assert used[2].front_url == "https://csv/treasure.jpg", "a label already in tokens.csv reuses that row"
    assert used[1].front_url == "https://x/large/front/t/k/tribble.jpg" and used[1].text.startswith("Token Creature")


def test_script_headers_keep_non_ascii_text_unescaped() -> None:
    """TTS's Lua JSON.decode garbles backslash-u escapes (seen in TTS: an em dash came out as three letters)."""
    from draft_duel.tts_save import global_lua

    tokens = {"tokens": {"Borg 1/1 colorless": {"Description": "Token Artifact Creature — Borg"}}, "makers": {}}
    script = global_lua(tokens=tokens, cubes=[{"key": "set-hob", "name": "Glóin's Set", "count": 1}],
                        cube_decks={"set-hob": {"ContainedObjects": [{"Nickname": "Glóin the Mighty"}]}})
    header = script.split("-- ", 1)[0]
    assert r"\u" not in header, "no JSON unicode escapes in any header"
    assert "Token Artifact Creature — Borg" in header and "Glóin the Mighty" in header


def test_set_cards_are_stack_ranked_by_17lands_pick_rate() -> None:
    import json

    import httpx

    from draft_duel import ratings
    from draft_duel.tts_save import card_note

    rows = {"PremierDraft": [{"name": "Bomb", "seen_count": 4000, "pick_count": 3600},
                             {"name": "Filler", "seen_count": 9000, "pick_count": 450},
                             {"name": "Lucky", "seen_count": 2, "pick_count": 2},
                             {"name": "Front // Back", "seen_count": 300, "pick_count": 150}],
            "QuickDraft": [{"name": "Bomb", "seen_count": 100, "pick_count": 90},
                           {"name": "Filler", "seen_count": 100, "pick_count": None}]}
    asked = []

    def answer(request: httpx.Request) -> httpx.Response:
        fmt = request.url.params["format"]
        asked.append((request.url.params["expansion"], fmt, request.url.params["start_date"]))
        return httpx.Response(200, json=rows[fmt]) if fmt in rows else httpx.Response(503)

    ratings.REQUEST_DELAY_S = 0
    with httpx.Client(transport=httpx.MockTransport(answer)) as client:
        counts = ratings.fetch_counts(client, "tst")
    assert [a[1] for a in asked] == list(ratings.DRAFT_FORMATS) and asked[0][0] == "TST"
    assert counts["Bomb"] == (4100, 3690) and counts["Filler"] == (9100, 450), "summed over every format"

    def card(id_: str, name: str, back: str | None = None, basic: bool = False) -> Card:
        return Card(id_, Face(name, "", "u"), Face(back, "", "u") if back else None, basic=basic, rarity="common")

    cards = [card("f", "Filler"), card("l", "Lucky"), card("b", "Bomb"), card("u", "Unseen"),
             card("d", "Front", "Back"), card("p", "Plains", basic=True)]
    counts["Plains"] = (5000, 4000)
    ranked = {c.scryfall_id: c.pick for c in ratings.rank_cards(cards, counts)}
    assert ranked["p"] is None, "basic lands are not ranked"
    order = sorted((i for i in ranked if ranked[i] is not None), key=lambda i: -ranked[i])
    assert order == ["b", "d", "l", "u", "f"], "Lucky's 2 of 2 is pulled toward the average; unseen is average"
    assert ranked["b"] == 1 and ranked["f"] == 0.2
    assert json.loads(card_note(ratings.rank_cards(cards, counts)[2], booster=True))["pick"] == 1
    assert "pick" not in json.loads(card_note(cards[2], booster=True)), "unranked: no pick in GMNotes"

    thin = {"Bomb": (40, 30), "Filler": (50, 5)}
    assert all(c.pick is None for c in ratings.rank_cards(cards, thin)), "too little data: no ranks"


# ---------------------------------------------------------------- Un-sets

def test_un_set_pool_keeps_lettered_variants_as_one_group_and_finds_contraptions() -> None:
    from draft_duel.sets import UN_PACKS, UN_SETS, booster_pool, expand_un, slot_of, variant_groups

    prints = [_print("1", "Elf"), _print("3a", "Amateur Auteur"), _print("3b", "Amateur Auteur"),
              _print("3c", "Amateur Auteur"), _print("145a", "Curious Killbot"), _print("145b", "Delighted Killbot"),
              _print("150", "Steamflogger", "common", "Artifact — Contraption"),
              _print("200a", "Balloon Stand", "uncommon", "Artifact — Attraction"),
              _print("200b", "Balloon Stand", "uncommon", "Artifact — Attraction"),
              _print("107", "Goblin"), _print("107m", "Goblin"),  # a promo beside the booster print
              _print("212", "Plains", "common", "Basic Land — Plains"), _print("12★", "Elf")]
    main, basics = booster_pool(prints)
    assert [p["collector_number"] for p in main] == ["1", "3a", "3b", "3c", "107", "145a", "145b", "150", "200a", "200b"]
    assert variant_groups(main) == [0, 1, 1, 1, 0, 0, 0, 0, 2, 2], "the Killbots are four cards, not variants"
    assert [slot_of(p) for p in main][-3:] == ["contraption", "attraction", "attraction"]
    assert slot_of(_print("9", "Attraction Fan", type_line="Creature — Human")) == ""
    assert [p["name"] for p in basics] == ["Plains"]
    assert expand_un(["latest:3", "un", "leb"]) == ["latest:3", *UN_SETS, "leb"]
    assert {k: sum(n for _, n in v) for k, v in UN_PACKS.items()} == {"ugl": 10, "unh": 15, "ust": 15, "und": 15,
                                                                     "unf": 14}


def test_sticker_sheet_parses_into_ten_stickers_and_renders_decals(tmp_path) -> None:
    from draft_duel.stickers import ABILITY_SIZE, NAME_SIZE, parse_sheet, render_sticker, sticker_header

    text = ("Stickers\n{TK}{TK} — Afflict 2 (Whenever this creature becomes blocked, defending player loses 2 life.)\n"
            "{TK}{TK}{TK} — Flying\n{TK}{TK} — 1/4\n{TK}{TK}{TK}{TK}{TK} — 8/6")
    card = Card("s1", Face("Ancestral Hot Dog Minotaur", text, "u/s1"), slot="sticker")
    sheet = parse_sheet(card)
    assert [(s.kind, s.text, s.cost) for s in sheet.stickers] == [
        ("name", "Ancestral", 0), ("name", "Hot Dog", 0), ("name", "Minotaur", 0),
        ("art", "", 0), ("art", "", 0), ("art", "", 0),
        ("ability", "Afflict 2 (Whenever this creature becomes blocked, defending player loses 2 life.)", 2),
        ("ability", "Flying", 3), ("pt", "1/4", 2), ("pt", "8/6", 5)]
    assert render_sticker(sheet.stickers[0]).size == NAME_SIZE
    ability = render_sticker(sheet.stickers[6])
    assert ability.size == ABILITY_SIZE and ability.getpixel((0, 0))[3] == 0, "transparent corners"
    art = render_sticker(sheet.stickers[3], Image.new("RGB", (672, 936), (10, 200, 10)))
    assert art.getpixel((180, 130))[:3] == (10, 200, 10)
    sheet.urls = [f"u/{i}" for i in range(10)]
    header = sticker_header([sheet])
    assert header["Ancestral Hot Dog Minotaur"][9] == {"kind": "pt", "text": "8/6", "cost": 5, "url": "u/9"}


def test_un_set_save_entry_lists_its_slots_and_notes_carry_slot_group_lights_and_sheet() -> None:
    import json
    import re

    from draft_duel.seats import EIGHT

    lsv = _cards(3)
    unf = [Card("a1", Face("Balloon Stand", "", "u/a1"), rarity="uncommon", slot="attraction", group=1, lights=(2, 6)),
           Card("a2", Face("Balloon Stand", "", "u/a2"), rarity="uncommon", slot="attraction", group=1, lights=(3, 6)),
           Card("p1", Face("Plains", "", "u/p1"), is_land=True, rarity="common", basic=True),
           Card("s1", Face("Sheet One Two", "", "u/s1"), rarity="common", slot="sticker")]
    fronts, backs = assign_slots(lsv + unf)
    sheets = {s.sheet_id: Sheet(s.sheet_id, "x.jpg", "https://h/x.jpg") for s in fronts}
    slots = (("rare", 1), ("uncommon", 3), ("common", 7), ("attraction", 2), ("land", 1))
    unfinity = Cube("set-unf", "Unfinity", unf, booster=True, pack="slots", slots=slots)
    save = build_save([Cube("lsv", "LSV Cube", lsv)], sheets, "https://h/back.jpg", table=EIGHT, sets=[unfinity],
                      stickers={"Sheet One Two": [{"kind": "name", "text": "Sheet", "cost": 0, "url": "u/n"}]})
    script = save["LuaScript"]
    cubes = json.loads(re.search(r"^CUBES_JSON = \[==\[(.*)\]==\]$", script, re.MULTILINE).group(1))
    assert cubes[-1] == {"key": "set-unf", "name": "Unfinity", "count": 4, "booster": True, "kind": "slots",
                         "pack": 14, "slots": [list(s) for s in slots]}
    notes = [json.loads(c["GMNotes"]) for c in _cube_decks(save)["set-unf"]["ContainedObjects"]]
    assert notes[0]["slot"] == "attraction" and notes[0]["group"] == 1 and notes[0]["lights"] == [2, 6]
    assert notes[3] == {"slot": "sticker", "sheet": "Sheet One Two"}, "a sticker sheet is no drafted card"
    infos = _script_globals(save, "CUBE_INFOS").CUBE_INFOS["set-unf"]
    assert infos[4]["sheet"] == "Sheet One Two" and infos[1]["group"] == 1
    assert 'STICKERS = { ["Sheet One Two"]' in script and "function visitAttractions" in script
    assert 'id="stickerPicker_White"' in save["XmlUI"] and 'id="stk_Blue_30"' in save["XmlUI"]
    assert "Unfinity  (set: 14-card boosters)" in save["XmlUI"]


def test_contraption_strip_is_drawn_and_reaches_the_eight_player_zones() -> None:
    import json
    import re

    from draft_duel import zones
    from draft_duel.seats import EIGHT, FOUR

    img = zones.render_sprockets()
    lanes = len(zones.SPROCKETS["lanes"])
    assert img.size == (round(zones.SPROCKETS["lane_w"] * zones.SPROCKET_PX) * lanes,
                        round(zones.SPROCKETS["h"] * zones.SPROCKET_PX))
    lsv = _cards(2)
    fronts, _ = assign_slots(lsv)
    sheets = {s.sheet_id: Sheet(s.sheet_id, "x.jpg", "https://h/x.jpg") for s in fronts}
    cube = Cube("lsv", "LSV Cube", lsv)
    eight = build_save([cube], sheets, "https://h/back.jpg", zones_url="https://h/z.jpg", table=EIGHT,
                       sprockets_url="https://h/sprockets.jpg")
    four = build_save([cube], sheets, "https://h/back.jpg", zones_url="https://h/z.jpg", table=FOUR)
    layout = json.loads(re.search(r"^ZONES_JSON = \[==\[(.*)\]==\]$", eight["LuaScript"], re.MULTILINE).group(1))
    assert layout["sprockets"]["url"] == "https://h/sprockets.jpg" and layout["sprockets"]["lane_w"] == 2.6
    assert {"assemble", "crank", "open", "visit"} <= set(layout["buttons"])
    four_zones = re.search(r"^ZONES_JSON = .*$", four["LuaScript"], re.MULTILINE).group(0)
    assert "sprockets" not in four_zones, "only the 8P save has Un-sets"


def test_each_art_sticker_is_cut_out_of_the_sheet_by_its_white_outline() -> None:
    from PIL import ImageDraw

    from draft_duel.stickers import ART_BOX, ART_SQUARE, Sticker, cut_art_stickers, render_sticker

    sheet = Image.new("RGB", (672, 936), (40, 30, 90))  # a dark starry sky...
    draw = ImageDraw.Draw(sheet)
    draw.ellipse((200, 160, 230, 190), fill=(220, 215, 240))  # ...with a pale nebula that is no sticker
    x0, y0 = int(672 * ART_BOX[0]), int(936 * ART_BOX[1])
    blobs = [((x0 + 60, y0 + 40, x0 + 200, y0 + 150), (200, 30, 30)),     # top left: red
             ((x0 + 380, y0 + 60, x0 + 560, y0 + 170), (30, 160, 40)),    # top right: green
             ((x0 + 200, y0 + 250, x0 + 330, y0 + 390), (240, 200, 30))]  # lower middle: yellow
    for (a, b, c, d), fill in blobs:
        draw.rounded_rectangle((a, b, c, d), radius=30, fill=(255, 255, 255))  # the die-cut white outline
        draw.rounded_rectangle((a + 10, b + 10, c - 10, d - 10), radius=24, fill=fill)
    pieces = cut_art_stickers(sheet)
    assert len(pieces) == 3, "three stickers, not the nebula"
    middles = [p.getpixel((p.width // 2, p.height // 2))[:3] for p in pieces]
    assert middles == [(200, 30, 30), (30, 160, 40), (240, 200, 30)], "each one alone, in reading order"
    assert all(p.getpixel((0, 0))[3] < 128 for p in pieces), "rounded corners: transparent outside the outline"
    assert abs(pieces[0].width - 140) <= 6 and abs(pieces[0].height - 110) <= 6
    square = render_sticker(Sticker("art"), pieces[1])
    assert square.size == (ART_SQUARE, ART_SQUARE) and square.getpixel((ART_SQUARE // 2, ART_SQUARE // 2))[:3] == (30, 160, 40)
