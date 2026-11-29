# AGENTS.md - draft-duel

Policy layer + architecture for this repo. This file is the source of truth;
`CLAUDE.md` just imports it. Keep it current as the code evolves.

## Ground truth first

Before editing: inspect the actual repo tree and align to files that exist today.
Create new modules only when the task clearly requires them. Treat any
architecture described here as the target, not proof it already exists.

## Skills registry — start here

This repo is organised as a skills registry for Tabletop Simulator work
(modelled on oracle/Fusion-Setup-Configuration-Registry). Each skill is a folder
with a `SKILL.md` manifest, ready-to-use `scripts/` samples and `references/`.

- **Every change request starts at [`router/tts-change-router/SKILL.md`](router/tts-change-router/SKILL.md)**
  (or `/tts-change`). It classifies the request and picks the mod map, skills,
  prompt and definition of done.
- Layers, dependencies pointing downward only:

  | Layer | Holds |
  | --- | --- |
  | `router/` | Entry points: change router, in-game test planner. |
  | `mods/` | One feature map per mod (`mods/draft-duel/`): feature → code → state → tests. |
  | `shared/` | Reusable gameplay patterns: privacy, layout, rules engine, tokens, assets. |
  | `core/` | One TTS API area each, with Lua samples: state, objects, decks, buttons, UI, seats, events, debug, testing, build. |
  | `knowledge/` | `verified-behaviours.md` (what TTS really does), API links, `prompts/`. |
  | `schemas/` | Manifest, card GMNotes and Global script-state contracts. |
  | `governance/` | Skill and Lua sample standards, naming, review checklist, in-game testing, templates. |

- Full list: [`SKILLS_TAXONOMY.md`](SKILLS_TAXONOMY.md). Read
  [`knowledge/verified-behaviours.md`](knowledge/verified-behaviours.md) before changing in-game Lua,
  and add to it whenever TTS surprises you.
- New reusable techniques become samples under the right skill
  ([`governance/lua-sample-standards.md`](governance/lua-sample-standards.md)); `tests/test_registry.py`
  checks manifests, links, sample headers, MoonSharp syntax, and runs every sample under the mock.
- This file keeps the policy and the mod's architecture; skills link here instead of repeating it.

## Tooling — uv only (enforced by a global hook)

- Add a dependency:      `uv add <package>`   (dev: `uv add --group dev <package>`)
- Install / sync:        `uv sync`
- Run something:         `uv run <cmd>`  (e.g. `uv run pytest`)
- **Never** `pip install`, **never** `python -m venv` — the guard hook blocks both.
- Commit `uv.lock`.

## Structure

- src-layout: code in `src/draft_duel/`, tests in `tests/`.
- Slice by concern (`config`, `io`, `services`, `models`) rather than one module.

## Shared code — reuse agent-core, don't reinvent

Deterministic building blocks (config/`.env` loading, csv/json <-> Pydantic I/O,
logging) come from **agent-core**. Import them instead of re-writing:

```python
from agent_core.config import BaseConfig
from agent_core.io import read_table, validate_records, write_records
from agent_core.utils import get_logger
```

Only add the LLM extra (`agent-core[llm]`) if this project calls an LLM at runtime.

## Definition of done

1. `uv run pytest` passes.
2. Public functions have docstrings and type hints.
3. Ask before adding any new external dependency.

## Architecture

Builds **Draft Duel**, a Tabletop Simulator (TTS) save for a 1v1 pick-from-5 cube draft, and
**Draft Duel 4P**, the same mod for four players with a queue draft, and **Draft Duel 8P**, an
eight-player booster draft at the 4P table for one to four players, CPU drafters filling the pod. Each save
offers several cubes (default: the LSV Cube from CubeCobra and the latest MTGO Vintage Cube); players
pick one at the table before the draft. Both saves share the sheets, tokens and props. Two halves:

**Python builder** (`uv run draft-duel [--cubes lsv,vintage,cubecobra:ID] [--push]`)
- `seats.py` — the two tables: `DUEL` (White at -z, Red at +z, each half the table) and `FOUR` (as at the
  MTG EDH table: White and Red along -z, Green and Blue along +z, each a quarter centred `QUARTER_X` 22.1
  from the middle; seats in passing order). A `Table` has the save `name`, `seats` (`color`, `side`, `x`),
  `hand_d`/`hand_w`, `mat_w` (44 or 38; mats are always 16 deep) and the painted `panel_w`;
  `script_header()` reaches the script as `SEATS_JSON`. `EIGHT` sits at `FOUR`'s seats and adds `pod` (the
  passing order with every seat taken: White, CPU 1, Red, CPU 2, Green, CPU 3, Blue, CPU 4), `pack_size` 15 and
  `picks_per_turn` 1; with a `pod` the header carries `draft` (`order`, `pack`, `picks`, `sync`, `bots`).
  `Table.cpus` lists the pod seats that have no place at the table.
- `cubes.py` — `CUBES` registry (`CubeSource`: `key` saved with the game, display `name`, `kind`, `ref`).
  `cubecobra` sources use `fetch_cube_ids` (owner's printings, plus the cube's basics); the `mtgo` source
  reads MTGO's official page (`MTGO_VINTAGE_URL`, always the latest iteration) with `parse_mtgo_cardlist`
  (first Color | Card table = current list; the page also has the changelist and the previous list)
  and looks names up on Scryfall. `resolve` also accepts `cubecobra:<id>`. The first cube in `--cubes`
  is the one chosen at load; basics come from the first cube that lists them, else by name.
- `sets.py` — Magic sets for the 8P save (`--sets`, default `DEFAULT_SETS` = `latest:3,leb,un`: the newest three
  expansions, Limited Edition Beta and the Un-sets; any mix of `latest:<n>`, set codes and `un`, or `none`):
  `latest_sets` / `pick_latest` take Scryfall's newest released paper `expansion`s (not commander, masters or
  Mystery Booster sets); `booster_pool` is a set's main run, every print numbered below its first basic land
  (Scryfall's `booster` flag is false on recent sets; showcase / borderless / extended-art prints are numbered
  after the basics), plus one print of each basic; `load_set` makes it a `Cube` with `booster=True`
  (`key` `set-<code>`) and `pack_kind`: "play" (14 cards) for sets from `PLAY_BOOSTERS_FROM` (2024-02-09) on,
  else "classic" (15: Beta's 1 rare, 3 uncommons, 11 commons). Cards carry `rarity`, `basic` and `token_ids`
  (Scryfall `all_parts` tokens). **Un-sets** (`UN_SETS` ugl, unh, ust, und, unf; `un` in `--sets`): pack kind
  "slots" with `Cube.slots` from `UN_PACKS` (Unglued 10 cards: 1 rare, 2 U, 6 C, 1 basic; Unhinged and Unsanctioned
  15: 1/3/10/1 — Unsanctioned was never sold in boosters; Unstable 15 with 2 Contraptions; Unfinity 14 with 2
  Attractions). `booster_pool` keeps lettered prints ("3a".."3d", Attractions "200a".."200d") when the card has
  no plain-numbered print (beside one, "107m" is a promo); `variant_groups` gives a card's variants one `group`;
  `slot_of` marks Contraptions / Attractions (`Card.slot`); `Card.lights` = Scryfall `attraction_lights`.
  Unfinity also loads its sticker sheets (`STICKER_SETS`: `sunf`) as cards with `slot` "sticker".
- `stickers.py` — Unfinity's sticker sheets: `parse_sheet` (three name stickers from the card name, `NAME_SPLITS`
  for "Ancestral / Hot Dog / Minotaur"; three art; two ability and two P/T stickers from the `{TK}` lines),
  `render_sheets` draws one decal PNG per sticker (names / abilities / P/T as labels with a ticket strip;
  `sheets/sticker??-*.png`, rendered in `cli.render_all`); each art sticker is cut out of the sheet's picture by
  its white die-cut outline (`cut_art_stickers`, numpy: near-grey pixels brighter than `CUT_WHITE` within
  `CUT_SPREAD` are outline, the starry sky's pale nebulae are tinted and don't count; background = reachable from
  the edge; the 3 largest remaining shapes in reading order; all 48 sheets give 3) and centred on a transparent
  `ART_SQUARE` square (`sticker??art<n>-*.png`; the whole picture if a sheet ever gives fewer), and
  `sticker_header` → the 8P script's `STICKERS` (sheet name → kind, text, ticket cost, decal url).
- `ratings.py` — 17lands stack ranks for the sets (`rank_set`, run on every set at build): `fetch_counts` asks
  17lands' `card_ratings/data` per `DRAFT_FORMATS` (Premier, Quick, Trad, Pick-Two) and sums each card's seen and
  picked counts (its averages and win rates stay null until a card has thousands of games; the raw counts
  are always there); `rank_cards` sorts by pick rate, picks / seen, smoothed toward the set's average with
  `PRIOR_SEEN` 20 sightings (a card 17lands never saw ranks as average; basics unranked), and sets
  `Card.pick` = `1 - (rank - 1) / n` → GMNotes `pick`. Under `MIN_SET_PICKS` (1000) picks for the whole set,
  no ranks (The Hobbit, not on Arena; Beta). A failed request skips that format with a warning.
- `sources.py` — (`Card.colors`: Scryfall color identity as WUBRG letters, written to GMNotes `colors` for
  the CPU drafters) CubeCobra mainboard ids → Scryfall `/cards/collection` → `Card`s; `fetch_cards_by_name`
  batches names and falls back to `/cards/named?exact=` (the collection endpoint misses some split cards
  by full name, e.g. "Life // Death"); image
  downloads cached in `.cache/images/`. `CARD_SWAPS` replaces cube cards by name with cards we play
  instead (Cogwork Librarian → Booster Tutor); the build prints each swap. Always sends `USER_AGENT`: Scryfall returns 400 for
  generic/library user agents, **including the one TTS itself sends**.
- `sheets.py` — 6x4 JPEG deck sheets (23 cards each; last slot is TTS's hidden-card slot) of Scryfall's
  "large" images at full size, 672x936 per card (4032x3744, so sheets stay ≤4096 px; the old 10x7 at
  409x570 looked soft in game); content-hashed filenames to defeat TTS's URL cache.
- `tts_save.py` — save JSON: `Table_Custom` with our table image (`Table_RPG` without one), hand zones (fixed GUIDs), **no cube deck on the
  table** (the script spawns the chosen cube's deck at Start Draft: a deck on the table made TTS load all its
  full-size sheets with the save, 23 for the LSV Cube, and the load hung; props never take a GUID a cube deck
  uses, `props.merge(reserved=)`); each cube deck is `c00001` (DFC backs as card state 2 on sheets ≥ 401; card fronts 1..300), Global Lua + XML UI. The save's `Note` stays empty: TTS shows it as a text panel over the table. `build_save(cubes, …)`:
  cards take the front sheets cube by cube, then basics; card GUIDs are offset per cube so they never
  collide; each deck's `CustomDeck` lists only its own sheets. Every cube's deck is also embedded in the
  script (`deck_headers`): `CUBE_DECKS[key]` the deck without its cards, `CUBE_CARDS[key]` each card's JSON
  (GUID first), `CUBE_INFOS[key]` each card's id / rarity / land / basic as a Lua table, plus the `CUBES_JSON`
  list. Nothing big is ever `JSON.decode`d: TTS decodes ~12 KB/s with the game frozen (seen: Start Draft on
  a set froze it for most of a minute); tokens likewise (`token_headers`: `TOKEN_CARDS`, `TOKEN_MAKERS`). Headers use `lua_long_string` (enough `=` that card text can't end the string).
  `cube_pickers` writes the per-seat cube pickers into `<!--CUBE_PICKERS-->` (none for a one-cube save).
  `build_save(..., table=FOUR)` makes the four-player save: four hand zones, the cube decks at x 0, `SEATS_JSON`,
  `zones.layout_for(38)`. `build_save(..., sets=[...])` (the 8P save only) adds the sets after the cubes in
  `CUBES_JSON` (`booster: true`, `pack` `BOOSTER_SIZE` 14) and `CUBE_DECKS`; their cards take the front sheets
  after the basics, so the other saves' slots never move; their GMNotes add `rarity`. `global_xml(mats, cubes, colors)` repeats every `<!--SEAT-->`…`<!--/SEAT-->`
  block of ui.xml per seat (`{seat}` = its color); the pickers are per seat too. The script always holds
  both engines (`draft_core.lua`, `queue_draft.lua`, then `table.lua`).
- `tokens.py` — tokens from the curated `data/tokens.csv` (one row per token; "Made by" lists cube
  card names separated by `;`, DFCs as "Front // Back"). `match_makers` links them to the cards of
  every cube by name → card id (one card can have a different id per cube's printing); the build prints
  maker names in no cube. Cards that make tokens but have no row (common in the Vintage Cube) simply
  used to get no Create menu; now a card with no row gets the tokens Scryfall lists for it
  (`link_scryfall_tokens`: `fetch_token_objects` by `Card.token_ids`, labelled like the CSV by `token_label` —
  "Bat 1/1 Black" — and a label already in the CSV reuses that row; curated rows always win). Token images are downloaded
  through our client like card images and rendered on their own sheets (`TOKEN_SHEET_BASE` 301+:
  fronts, then backs of double-faced tokens).
- `playmats.py` — `THEMES`: twelve playmats drawn procedurally with Pillow (seeded, so identical pixels
  and hashed names every build; no copyrighted art). `MAT_SIZE` 2048x744 matches the 44x16 in-game mat.
  Pictures in the repo's `playmats/` folder are added after the themes (`fit_image`: whole picture,
  centred, padded with its edge colour; name from the file name). `with_zones` paints the zone board's
  art onto every mat where the board lies (the mat covered the column the table paints there; a mat image
  is drawn as its owner sees it, top toward the middle). `render_narrow` draws the same mats 38 wide for the
  four-player table (themes keep the centre of their art, pictures are fitted again; `sheets/mat38w??`), sharing
  the 1v1 thumbnails. Saved to `sheets/mat??-<hash>.jpg`
  plus `matthumb??` thumbnails (plain art, no zones); names/URLs reach the script as `MATS_JSON`; thumbnails are save-level
  `CustomUIAssets` (`matthumb<i>`) used by the pickers that `mat_pickers` writes into `<!--MAT_PICKERS-->`.
- `zones.py` — the zone board (borrowed from the MTG EDH table): `LAYOUT` (owner-relative `u` across,
  `d` from the middle line) holds the board, its Library / Graveyard / Exile slots, the Draw / Untap
  button strips, the Scry / Surveil / Mulligan buttons beside it (`SIDE_U`), the scry look row (`LOOK`),
  the sideboard spot and the dice; `layout_for(mat_w)` moves the board to a narrower mat's right edge and,
  with no room beside that mat, puts the sideboard pile and dice just past its hand-side edge (d 19.6);
  `render_board` draws the image from it (`render_sprockets`: Unstable's Contraption strip, `SPROCKETS`, the 8P save's
  `ZONES_JSON.sprockets`; buttons `assemble` / `crank` / `open` / `visit` only show for seats with those decks)
  (`sheets/zones-<hash>.jpg`) and the same numbers reach the script as `ZONES_JSON` (with the image `url`).
- `tabletop.py` — the table top, a 1v1 take on the MTG EDH table: grey wood grain, one wide dark
  mat per player (`PANEL_W` 62 x 16, the 44-wide playmat lies over its middle) in a light wood frame with
  a plain gold trim (no title or logo), and the zone board's art painted where the board lies in a game.
  `TABLE_W` x `TABLE_H` (88.4 x 52.2) is the area TTS's custom rectangle table stretches the image over
  (measured in TTS); Red's half is White's panel turned 180 degrees. Saved as `sheets/table-<hash>.jpg`.
  `render_table(FOUR)` paints four 43-wide panels, one per quarter (`sheets/table4p-<hash>.jpg`).
- `props.py` — table props from the MTG EDH mod (Workshop 2425949312), at their EDH spots on the
  custom table's wooden ends: mana counters, keyword markers and counter-token bags (left), d20/d10/d6
  and coin bags, the emblem deck, an extra-cards deck (Monarch, Day // Night, Initiative…) and the
  dungeon cards (right), black-hole bins in the corners. Other people's Workshop objects, so not in
  this repo: `load_props(workshop_file())` reads `PROP_GUIDS` from the player's downloaded EDH save each
  build (none if absent; `KeyError` if the mod dropped one), locks them, and `merge` re-GUIDs any
  collision. Their card and token images were on Scryfall (the retired c1 host, or cards.scryfall.io,
  which refuses TTS): `card_faces` / `token_images` list them on the current host, the build downloads
  them, renders cards onto `props??` sheets (`PROP_SHEET_BASE` 501+, their Scryfall URLs moved to the large size, card states such as Night included)
  and the custom-token art into `proptoken??` PNGs (PNG: a token's shape is its transparency), and
  `rehost` / `rehost_tokens` repoint the objects. Left out: importers / web-fetching tools and EDH-only
  counters. Our scripts only act on cards, so the props never interfere.
- `live.py` — `uv run draft-duel-live exec "<lua>"` / `load`: tests in the running game through TTS's
  external-editor API (localhost:39999/39998), no screen needed (see verified-behaviours).
- `cli.py` — orchestrates; writes `dist/Draft Duel.json`, `dist/Draft Duel 4P.json` and `dist/Draft Duel 8P.json`
  (the 8P save reuses the 4P table image and mats, so it adds no images) (`render_all` →
  `Rendered`: both tables' images and mats; it deletes every other image in `sheets/`, so one run must
  render everything both saves use), copies them into the TTS Saves
  folder when it exists, `--push` commits `sheets/` so raw.githubusercontent.com URLs resolve. Without
  `--push` the build warns about every `sheets/` image `origin/<branch>` lacks (`unpublished_sheets`):
  TTS shows a missing sheet as blank white cards ("unsupported format: UNKNOWN" in the log).
- Card images are served from this public repo (`sheets/`). TTS cannot load Scryfall images directly.

**Lua (in-game Global script)** — `src/draft_duel/lua/`
- `draft_core.lua` — pure rules engine (no TTS API). Per pack, starter S / other O:
  S picks, O picks, O picks, S picks — each from 5 cards (`PACK_SIZE`, topped up from the cube), then
  the 4 leftovers are discarded (the table destroys them: undrafted cards simply vanish). Starter alternates; 24 packs → 48 picks each (192 cards dealt).
- `queue_draft.lua` — the four-player rules engine (`QueueDraft`). Everyone opens a 16-card pack, takes 2
  (two separate picks; the turn ends on the second) and passes the rest to the back of the next seat's
  queue; a seat always picks from the front of its own queue, so fast drafters work ahead and packs pile
  up in front of a slow one. A pack goes round until empty (8 turns, two laps), so nothing is discarded.
  3 rounds (left, right, left); a seat opens its next pack as soon as it has taken its 8 turns of the round,
  without waiting for the table. 4 x 3 x 16 = 192 cards, 48 picks each. Both engines share the adapter's
  interface: `currentPack`, `queuedPacks`, `turnKey`, `canPick`, `pickers`, `addToPack(id, packId)`, and
  `pick` returning actions (`deal` with a `pack` id, `pick` with `turnOver`, `pass`, `finished`).
  The 8P booster draft runs `QueueDraft` with 15-card packs, 1 pick a turn, `syncRounds` (a round's next
  packs open for everyone at once, when every seat has finished) and `cpus` (summed up as "4 CPUs a-b/45" in
  the status line, left out of "Sit at …"). `QueueDraft.pod(humans, size)` builds the pod for the seated players. A 15-card pack doesn't go round eight seats evenly, but every
  seat still takes exactly 15 cards a round. 8 x 3 x 15 = 360 cards, 45 picks each.
- `bot_drafter.lua` — `BotDrafter`, pure: how CPU seats pick. First `mustTake`: a bot (any bot, every save) never
  passes the Power Nine, Sol Ring or Mana Crypt (`MUST_TAKE`, best first, by card name), so it takes one whenever
  its pack has one. Otherwise picks 1-2 at random; their color identity
  becomes the CPU's colors (`colorsAfter`; fewer than two colors fill up from later colored picks). Then
  weighted random (`weight`): on-color 3, colorless 2, off-color but still within two colors 1, off-color 0;
  nothing scoring → any card. In a ranked set (GMNotes `pick`, `ratings.py`) `choose` takes the card worth
  most instead (`value`: pick score x `RANKED` factor by that color weight: 1 / 0.8 / 0.6 / 0.2; picks 1-2 the
  score alone, so a CPU opens on its pack's best card; ties at random); the colors still come from picks 1-2.
- `booster.lua` — `Booster`, pure: a play booster from a set's cards (`pools` by rarity from GMNotes; `open`:
  kind "play": 1 rare or mythic (1 in 8), 2 wildcards of any rarity, 3 uncommons, 7 commons, 1 basic or common land (common
  lands only there: Star Trek's 11 common planets made packs of lands); no
  card twice; a missing rarity is filled from the rest of the set; rare first, land last). Kind "classic": 1 rare,
  3 uncommons, 11 commons, no basics (`CUBES_JSON` entries carry `kind` and `pack`). Kind "slots" (Un-sets) follows
  the entry's `slots` list: "rare" (or mythic), "land" (a basic; common lands go in the common slots there),
  "contraption" / "attraction" (from that pool only, rarity weighted like a wildcard). GMNotes `slot` cards are
  only in their own slot; a variant `group` is one pool entry, its card picked at random once drawn; sticker
  sheets are never in a pack (`Booster.sticker` draws one).
- `unsets.lua` — Un-set play, appended after `table.lua` in the same chunk (it uses table.lua's locals; its own
  names are globals, Lua allows 200 locals a chunk). `dealTo` → `gainStickerSheet`: a seat keeps the sticker
  sheet of each pack it opens (`stickerSheets`). `readyUp` → `splitExtraDecks`: Attractions / Contraptions leave
  the 40-card count and are gathered face down into a deck of their own (`unSpot(color, 1)`: beside the sideboard
  pile, below a narrow mat stepping left `UN_SPOT_STEP`); the board then shows **Open** + **Visit** (`only` on a
  `BOARD_BUTTONS` entry) or **Assemble**: `openTop` puts the top card face up on a free battlefield spot
  (`tokenSpot`), `visitAttractions` rolls a d6 and highlights every face-up Attraction on the seat's battlefield
  with that number in GMNotes `lights`, naming them in chat. `startGame` → `placeStickerSheets`: each seat's
  sheets face up in its row and a "<color> tickets" Counter. A stickerable card (drafted or token, while the
  set has stickers) gets "Put a sticker on this..." → the seat's `stickerPicker_<color>` (30 `stk_` rows) lists
  unused stickers; a pick pays its ticket cost from the counter (refused if short) and `refreshStickers` draws
  every sticker as a decal (`decalPlace`: names over the name bar, art in the art box, abilities in the text box,
  P/T bottom right; `DECAL_TOP`, `DECAL_Y`) and lists it at the top of the card's description. "Remove
  stickers", entering a hand (`onObjectEnterZone`) or a pile (`onObjectEnterContainer`) take them off;
  `nextGame` → `clearUnGame` removes stickers, sheets and counters. `un` persists (`unState`).
  **Peeling** (sheet first, beside the card-first picker): right-click one of your game sheets → "Peel: <sticker>"
  (`addSheetMenu`, only unused ones) → `peelSticker` pays the ticket cost (`payTickets`: short, it only warns and
  takes nothing, never refuses) and spawns a `Custom_Token` of the decal image (`PEEL_SCALE` by kind, GMNotes
  `{peel, k, j, paid}`, `peeled` marks it used) on the mat above the sheet; drop it on a card or token
  (`peelDropped` via `unDropped` from `onObjectDrop`: `cardUnder`) and `applySticker(..., paid)` sticks it with no
  further cost or warning; "Put back on the sheet" (`unpeel`) returns the tickets it took. **Sticker deck** (deck building,
  `startStickerBuilding` from `startDeckBuilding`): below each mat a face-up "<color> sticker sheets" pile at
  `unSpot(color, 1)` (`stickerPileJson`: the set's deck shell with the sheets not in the deck) and, to its left,
  the sticker deck row (`stickerRowSpot`, `STICKER_ROW` side by side, then squeezed), at first the sheets the
  seat opened (`stickerDeck`). Dropping a sheet re-lays the rows (`stickerSheetDropped` → `layoutStickerRow`);
  a sheet only merges into a sticker pile while building (`stickerMayEnter` from `tryObjectEnterContainer`).
  `readyUp` → `collectStickerDeck` reads the row and clears both away; `placeStickerSheets` → `chooseGameSheets`
  takes 3 at random (all of a deck of 3 or fewer) and names them when there were more.
  **Contraptions** (Unstable, § Contraptions; rules from Scryfall's rulings): a seat with a Contraption deck gets a
  locked strip below its mat (`placeSprocketStrip`, image `zones.render_sprockets` → `ZONES_JSON.sprockets`, 8P
  only) with four lanes at `laneSpot(color, lane)` = `unSpot(color, 5 - lane)`: scrapyard (0), sprockets 1-3, then
  the Contraption deck and the sideboard. Board buttons **Assemble** (`assembleContraption`: top card face up onto
  the sprocket with the fewest, ties to the lowest; more cascade toward the middle, `SPROCKET_CASCADE`) and
  **Crank: n** (`labelFor`; `crankContraptions`: only if the seat controls a Contraption, the CRANK! counter
  `crank[color]` — 3 at `startContraptions` — moves to the next sprocket and its Contraptions glow and are named);
  the strip's own CRANK! button sits over the counter's lane and cranks too (owner only). `laneOf` finds a card's
  lane by position. Right-click a Contraption (`addContraptionMenu` via `addUnMenus`): reassemble on another sprocket,
  Put in scrapyard (`scrapContraption`); one dropped on a graveyard slot goes to the scrapyard
  (`contraptionDropped`, from `onObjectDrop`). `unPiles` adds the extra decks and scrapyard to the game test census.
- `table.lua` — TTS adapter. Seats come from `SEATS_JSON` (default: the 1v1 table): `COLORS` (passing
  order), `SEAT_X`, `SEAT_SIDE`, `PLAYERS`; every placement goes through owner-relative helpers (`ownerU`,
  `worldX`, `seatPoint`) and `seatAt(p)` (whose part of the table a point is in, replacing the old z-sign
  checks), so the same code serves both tables. § four players overrides the sizes that must fit a quarter
  (pack 8 x 2 at 1.1x, queue stacks at `QUEUE_U`, deck columns u -15.8..15.8, tokens, cube parking).
  `layoutPack(color)` lays out a seat's current pack once per turn (`turnKey`: cards stay put between a
  seat's two picks), adds Draft buttons (`pickable`), and stacks queued packs face-down to its right (`placeLocked`: placed a little high, then
  set again 0.6 s later, for guests who saw them tilted);
  **CPU seats** (§ CPU seats; 8P only): Start Draft builds the pod from the seated players with
  `QueueDraft.pod(seated, 8)` (spread evenly: two players sit opposite, seats 1 and 5) and `setPod` sets
  `DRAFT_ORDER`, `CPU_SEATS` and `PLAY` (the table seats in the draft; `onLoad` rebuilds them from the draft's
  `colors`). An empty seat sits out: deck building, Ready, `startGame` and the UI loop over `PLAY`, not `COLORS`. The draft has no `picks` for an empty seat: code that
  loops over `COLORS` must allow for that (`privateOwner`, `onObjectStateChange`; seen in TTS as a Lua error on
  every pickup/drop of the other player's cards).
  `isCpuSeat` is any pod seat with no place at the table.
  A CPU's packs (dealt and passed) wait in a locked pile `STASH_HEIGHT` above the middle of the table,
  invisible to every color (`stashPacks`, called by `layoutPack`, so `layoutPacks` re-hides them after a
  reload and `!hide`); its picks are destroyed. CPU seats pick with `botPick` when `DRAFT.bots == "colors"`
  (the 1v1 / 4P bots for empty seats pick at random, but also never pass a `MUST_TAKE` card); `botColors` persists. Start Draft refuses a cube smaller than the draft deals.
  `runActions` re-lays only the seats an action touched; every bot with a pick waiting is scheduled
  (`botWaiting`). Per side, from the middle out: the cube in the middle strip, the pack row
  (current pack: 5 cards at 1.5x, side by side, locked, with an on-card **Draft** button and a
  right-click "Draft this card"), then the 12x4 pick grid (0.65x). Bots draft for seats empty at
  Start Draft (1v1 and 4P; in 8P an empty seat sits out). State persists via `onSave`/`onLoad` (buttons, menus and visibility are reapplied).
  Chat commands: `!draftdebug` (geometry dump), `!draftauto [n]` (random picks for testing), `!gametest [n]`
  (§ game test bot, `gameTest(n)`: during a game a bot takes every seat in `PLAY`, checks the deck saved in the
  deck editor came through — `owned[color].main` all in library / hand / its side, no foreign card in the
  library, library face down, sideboard pile = `owned[color].side`, 7 in hand at the start, a life counter —
  then drags n hand cards onto free battlefield spots (pick up, move, drop; TTS merges a card dropped on
  another), draws and untaps; every event handler is wrapped meanwhile so Lua errors are caught. Prints
  PASS / FAIL counts only, no card names; `gameTestReport` holds the lines).
  `computeLayout` measures card size and felt height from the cube (falling back to `FELT_Y` 0.96 when
  the cube hasn't settled); it runs from `onLoad` after 10 frames and again at Start Draft.
  **Deck editor** (after pick 96, and on reload of a finished draft): every card on a player's half
  is sorted into columns by mana value (0..7+, then lands), cascaded so names show, gravity off and
  non-sticky so cards stay flat and lift one at a time. The deck is centred on the table; owner-x
  beyond `SIDE_SPLIT_U` is the smaller sideboard (`AREAS`). `onObjectDrop` re-sorts. Basic lands come
  from the land buttons in the bottom panel (`onLandClicked`: left adds, right removes); a basic
  dropped in the sideboard is destroyed.
  `tryObjectEnterContainer` stops cards merging into piles. Card GMNotes carry
  `{"id","cmc","land","basic"}`; basic-land card data comes from the `BASIC_LANDS_JSON` script header, token data from `TOKEN_CARDS` / `TOKEN_MAKERS`.
  **Ready to play**: `readyUp` (min 40 cards; bot seats ready automatically) stacks the deck into a
  face-down library and the sideboard into a pile invisible to the opponent (`gatherPile`: the cards
  merge by themselves as they land, so `settlePile` finds the pile by position — `objectAt` — and waits
  until it holds every card before naming it and recording `piles`); `startWhenPilesSettle` waits for
  every library, then `startGame` — when every seat is
  ready, `startGame` removes the land bags, moves the cube (and any discard pile from an older save) to the table edges,
  shuffles, deals 7 to each hand and spawns 20-life counters. `ready`, `piles`, `playing` persist.
  **Tokens** (only while `playing`): a card whose GMNotes id is in `TOKEN_MAKERS` gets a
  right-click "Create <token>" per token; the token spawns in the nearest free card-sized spot beside
  the card (`tokenSpot`: along the row to the owner's right, then left, then rows toward the owner's
  hand; checked against every card/pile/counter's rotated bounds; kept on the owner's battlefield,
  `TOKEN_Z_MIN..MAX`, `|x| <= TOKEN_X_MAX`). A card in hand anchors at `TOKEN_HOME_*` on the
  clicker's side. (Fixed fan-out used to drop tokens on top of neighbouring cards — seen in TTS.) `UNIQUE_TOKENS` (The Monarch,
  Day // Night) move instead of duplicating. Menus are lost when a card enters a deck or on reload, so
  they are re-added on `onObjectSpawn` / `onObjectLeaveContainer` / state change / `onLoad`. Token
  GMNotes are `{"token": label}` (no `id`, so the deck editor ignores them). `addPlayMenu` builds
  these game-time menus.
  **Booster Tutor** (card named `BOOSTER_TUTOR`, right-click "Open a booster"): takes 15 cards from
  the undrafted cube into a face-up, locked row across the middle (revealed to all), each with a
  **Take** button / menu. Only the opener can take; the card goes to their hand, the rest are put
  back face-down into the cube (`returnToCube` unlocks the locked cube around `putObject`), which is
  shuffled. One booster open at a time; `booster` persists. The taken card's GUID goes in `tutored`:
  it only lasts one game.
  **Next game** (button in TTS's toolbar row, just left of the player list, while `playing`; second click within 4 s confirms) → `nextGame`:
  piles holding owned cards are emptied (all but the last card taken out; the last stays as a plain
  card; from bags and the cube only owned cards come out), then every card is routed by GUID —
  `owned[color].main/side` (recorded at `readyUp`, with `mainIds`/`sideIds` and `mainNames`/`sideNames`
  alongside) back to that player's deck/sideboard area, `tutored` back into the cube; tokens and
  "<color> life" counters are destroyed. **Safeguards** (`recoverOwned`; a player kept finding one card
  missing after a game): a drafted card no one owns by GUID is matched by card id to a missing owned card
  (preferring the owner whose side it is on; TTS can re-GUID a card, e.g. a pile's last card) and goes
  back to them; an owned card still missing is restored, a fresh copy from `CUBE_CARDS[cubeKey]` /
  `BASIC_LANDS` (`spawnCardById`, by `CUBE_INFOS`) spawned into its owner's area, and the owner is told its name; one
  with no data is reported. And `tryObjectEnterContainer` never lets a drafted card into a bag (TTS
  deletes what enters an infinite bag, such as the EDH counter bags at the table's end, and an open
  corner black hole empties itself) except a basic land into its land bag while building, nor a
  player's own card into the cube while playing. `building` is set first so `tryObjectEnterContainer` stops returning cards merging into
  piles (the cube is always allowed); returning cards float (gravity off) spread over the columns.
  `gameNumber` increments and the deck editor reopens ("Sideboarding for game N");
  Ready to play starts the next game via the same `readyUp`/`startGame`. `owned`, `tutored` and
  `gameNumber` persist and follow DFC flips in `onObjectStateChange`.
  **Playmats**: each seat's "Playmat: <name>" button (bottom right, `visibility` = that seat) opens a
  mid-screen picker of thumbnails (`onMatButton`); a thumbnail → `onMatPick` → `setPlaymat`
  (TTS's Dropdown opened off-screen and can't be re-selected after a reload, hence the picker): a `Custom_Tile` (spawnObject + `setCustomObject` in the same frame; raw
  `spawnObjectData` tile data failed to load in TTS) at scale `MAT_SCALE` (a tile is 2 units deep at
  scale 1 and its width follows the image), locked and non-interactable, centred `MAT_Z` from the middle.
  A replaced mat stays (`replacedMats`) until the new one's image has loaded (`whenMatLoaded`), so cards on
  it never drop to the felt; then `liftOntoPlaymat` raises every card/deck/die/counter whose bottom is
  inside the mat's footprint and below its top (a mat spawned where cards lay used to cover them all).
  `mats` persists; `onLoad` re-locks them (interactable is not saved), lifts anything buried, and
  `updateMatButtons` relabels the buttons. Next game leaves them alone.
  **Zones** (§ zones, from `ZONES_JSON`; empty header = no board, old pile spots): `readyUp` spawns the
  seat's zone board (`placeBoard`: a locked `Custom_Tile` on top of the playmat at the owner's right edge,
  scale `h/2`) before gathering the library into its Library slot; the sideboard pile goes off the mat
  (`SIDEBOARD_U/D`). The board carries real **Draw** (`drawCard`: deals 1 from `findLibrary` — the pile by
  GUID, else whatever is in the slot once the library is down to one card) and **Untap** buttons
  (`untapAll`: every unlocked card on the owner's side not in hand back to `seatYaw`, face-down kept
  face-down); only the owner may press them. Button sizes use `BUTTON_UNITS` (≈450 per table unit, an
  estimate). `boards` persists; `refreshBoards` re-adds buttons after a reload; `nextGame` removes the
  boards (the sideboard columns need that edge); `spotIsFree` keeps tokens off them. `placeDice` (onLoad)
  spawns a d20 and two d6 per seat, tinted its color, in its left corner, once (GMNotes `die:<color>:<i>`).
  **Scry / Surveil / Mulligan** (§ scry, surveil, mulligan): three more board buttons just right of the
  board (`zones.BUTTONS` entries with a `u`; the image paints no strip for them; `BUTTON_X_SIGN` maps
  owner-right to a button's local x). Scry / Surveil (`lookAtNext`) take the library's top card into the
  owner's look row (`zones.LOOK`, toward their left of the board): locked, face-up, `setHiddenFrom` the
  others; each click adds the next card. Each card has **Top** and **Bottom** (scry) or **Graveyard**
  (surveil) buttons and the same right-click items (`resolveLook`, owner only); `putInLibrary` returns a
  card with `putObject` from above (top) or below (bottom), see verified-behaviours; `putInGraveyard` drops
  it face-up on the graveyard slot. Draw and Mulligan wait until the row is empty. **Mulligan** (London,
  click twice: the label shows "Confirm?" for `MULLIGAN_CONFIRM` s) puts the hand's drafted cards back,
  shuffles and deals 7. The first mulligan of a game is free (`FREE_MULLIGANS`); each later one asks for
  one more card on the bottom (2nd: 1, 3rd: 2…), using the right-click
  "Put on bottom of library" that `addPlayMenu` now gives every drafted card in play (`putOnBottom`;
  not the opponent's card). `looks`, `mulligans`, `bottomOwed` persist; a new game clears them.
  **Cubes** (§ cubes): `CUBES` comes from `CUBES_JSON`; `cubeKey` (which cube) and `cubeGuid` (its deck,
  usually `c00001`) persist; every former `CUBE_GUID` check uses `cubeGuid`. A fresh save has no cube deck:
  Start Draft (`onStartClicked`, cube nil) broadcasts "Bringing out <cube>...", `spawnCube` spawns
  `deckJson(cubeKey)` (`CUBE_DECKS` + `CUBE_CARDS` joined) with `spawnObjectJSON` at `cubeHome()` (x -6 at the 1v1 table, 0 at the four-seat one,
  `CUBE_Y` 2.01, face down), non-interactable, `computeLayout`, then runs Start Draft again; `spawningCube`
  stops a second spawn. So TTS loads a cube's sheets when the draft starts, not with the save. Until the
  draft starts, each seat's "Cube: <name>" button (bottom right, above the playmat button) opens its picker
  (`onCubeButton`); a choice → `onCubePick` → `switchCube`: records `cubeKey` (a deck already on the table,
  from an older save, is destroyed) and broadcasts the choice; nothing spawns until Start Draft. `updateCubeButtons` (from `updateUI`) relabels and hides the buttons once the
  draft starts or when the save has one cube. The status bar and the Start Draft broadcast name the cube.
  A Magic set (`boosterSet()`: its entry has `booster`) reads "Set: <name>"; the draft's packs are its `pack`
  size, and `dealTo` opens each with `Booster.open` and spawns copies of the set's cards
  (`spawnObjectJSON` of `cardCopyJson`, GUIDs dropped) from `CUBE_CARDS[key]`, with `Booster.pools` of
  `CUBE_INFOS[key]` (`setCards`; never decoded), so
  the set's deck on the table stays whole and commons repeat across packs. 8 x 3 x 14 = 42 picks each.
  (Seen in TTS 2026-11-28: a Star Trek draft from deal to Ready, packs of copies with images.)
  (Seen in TTS 2026-11-28, multiplayer host: a fresh 8P save loads with no stall; Start Draft on Star Trek
  spawns the set and deals packs of copies with no stall; Next game brings back a re-GUIDed, a destroyed and a
  bag-dropped card; 7 ranked CPUs drafted 294 picks.)
- `ui.xml` — status bar (hidden once the game starts), Start Draft button, Reset view, Next game,
  per-seat playmat and cube buttons (pickers are generated). No "your pick" prompt: the pack laid out
  in front of the picker, with its Draft buttons, says it already.

**Privacy is per card, not hidden zones** (re-applied on every pickup/drop/state change via `rehide`, plus `!hide`). Pack cards use `setHiddenFrom(others)` (opponent sees
backs); picks use `setInvisibleTo(others)`. Hidden zones were dropped: TTS draws them as solid
blocks in the owner's color and ignores their tint. Hand zones exist only to define seats.

**Verified in game** — everything TTS was seen doing (Table_RPG felt y≈0.96 and 64 x 43 bounds, the
top-right UI dead zone, `UI.setValue` not relabelling Buttons, cards merging unless
`tryObjectEnterContainer` refuses, locked decks refusing `putObject`, `/execute` tips…) lives in
[`knowledge/verified-behaviours.md`](knowledge/verified-behaviours.md). Read it before changing `table.lua`;
add to it whenever TTS surprises you. (Reset view sits bottom right, above Ready to play, because of the dead zone.)

**Tests** — `tests/test_draft_lua.py` runs the real Lua under `lupa` against `tests/lua/tts_mock.lua`
(a mock of the TTS API); keep TTS-specific calls inside the mock's surface or extend the mock.
The mock's `Wait` has a clock (`Mock.now`; `flush` runs waits in time order) and can merge piles late
(`Mock.groupLate`). Passing the mock is not enough: before handing a change over, play it through in the
running game with `draft-duel-live` (fresh load → Start Draft → `autoPick(48)` → Ready → Next game → Ready).
`tests/test_registry.py` validates the skills registry and runs every Lua sample against the mock plus
`tests/lua/tts_mock_registry.lua` (extra API the samples use).
TTS Lua is MoonSharp (Lua 5.2): no `//`, no `goto`, no integer-only semantics.
<!-- Describe this project's real pipeline / modules here as it takes shape. -->
