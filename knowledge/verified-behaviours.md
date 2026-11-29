# Verified TTS Behaviours

Facts about Tabletop Simulator that were **seen in the game** while building
this repo. Docs and forum posts are often wrong or out of date; these aren't.
Read this before changing in-game Lua. Add to it whenever TTS surprises you:
one line, what you saw, where it matters, and the date if you know it.

## Table and geometry (Table_RPG)

- Felt top is at y ≈ 0.96; the table is 64 x 43 units.
- The cube deck's centre sits at y = 2.01 with the deck 2.1 thick. A save that starts it lower (it used
  to say 1.2) leaves it half inside the table, non-interactable, so a layout measured from it read the
  felt as 0.15 (2026-10-29). A non-interactable deck does not fall: lifted to y=2.8 it stayed there.
  A switched-in cube measured while still dropping put the felt at 1.72 and the playmat then covered
  every card. So `computeLayout` no longer measures the felt: it is the constant `FELT_Y` 0.96.
- A `Custom_Tile`'s bounds run from its position up by its thickness (a mat at y=1.01, thickness 0.1,
  has its top at 1.11): cards floating with gravity off must sit above that (2026-10-29).
- A freshly spawned `Custom_Tile` has `loading_custom` true and bounds of size 0 (no collider) until its
  image loads, 20-30 frames later. A playmat spawned where cards already lay on the felt covered them:
  something has to lift them onto it once it has loaded (2026-10-30).
- A playmat tile turned to `seatYaw` shows its image as the owner sees it: the image's top toward the
  middle line (Synthwave's sun beyond the grid, seen from White). A centred mat covers the zone column the
  table image paints at u 18.7..21.7, so the mats carry that art themselves (2026-10-30).
- A `Custom_Tile` is 2 units deep at scale 1; its width follows the image's aspect ratio
  (a 2048 x 744 image at scale 8 makes a 44 x 16 mat).

- `Table_Custom` (custom rectangle, as the MTG EDH table uses): felt also at y = 0.96, flat to about
  x ±55, z ±37; the image covers 88.4 x 52.2 units, centred (fitted to the EDH mod's objects on its
  image), top edge toward +z, not mirrored (2026-10-29).
- `Tables.setTable(...)` in a running game removed both hand zones: set the table in the save instead.

## Objects, decks and containers

- Cards dropped or placed on each other merge into a deck unless `tryObjectEnterContainer` returns false.
  Cards stacked with `setPosition` merge by themselves as they land: 0.6 s later every card object is
  gone (they compare equal to nil), so `group()` had nothing to group and code holding the card list never
  found the pile. Find the pile by position and check it holds every card (2026-10-29).
- Locked cards stacked with `setPosition` (face-down, 0.03 apart) do not merge: the four-player
  queue's stacks of 14, 12 and 10 cards stayed separate card objects (2026-10-30).
- A locked deck refuses `putObject` — unlock, put, re-lock.
- `deck.putObject(card)` with the card turned like the deck: from above (y + 2) it becomes the top card
  (index 1 of `getObjects`, the next `takeObject` / deal), from below (y - 2) the bottom; at the same
  height it went on top. A card left at its own rotation once went to the bottom instead (2026-10-30).
- `takeObject{}` takes the top card (index 1); `takeObject{ top = false }` the bottom one (2026-10-30).
- A deck reduced to one card becomes that card (the deck's GUID is gone).
- Flipping a multi-state card (DFC) fires `onObjectStateChange(obj, oldGuid)` with a new GUID.
- `spawnObject` + `setCustomObject` in the same frame makes a working custom tile;
  hand-written `spawnObjectData` tile data failed to load.
- `interactable = false` is not saved; reapply after load.

- Decals on a card (`setDecals` / `addDecal`, 2026-11-29, face-up card at scale 1, camera straight down): one
  decal unit is one table unit across the face; local -z points at the card's top and local -x at its right
  (mirrored, like button x); rotation (90, 180, 0) shows the image upright; under local y ~0.2 the decal is
  hidden inside the card (0.02 and 0.15 never showed; 0.22 and 0.25 did). A tilted camera makes them look
  smaller and off-place: measure from straight above. `getDecals()` returns nil, not {}, once a card has none.
- `onObjectEnterZone(zone, obj)` fires for a player's hand zone (`zone.type == "Hand"`) when a card is moved
  into the hand with `setPosition` (2026-11-29).
- `highlightOn(color, seconds)` draws a clear outline round a card on the table (2026-11-29).
- A `Custom_Token` is about 1.8 table units tall per 1 of scale whatever its image's pixel size, and as wide
  as the image's aspect makes it: a 420x96 sticker at scale 0.32 was 2.46 x 0.53, a 360x360 one at 0.12 was
  0.27 x 0.23 (2026-11-29).
- A card dragged out of a deck's Search window fires `onObjectLeaveContainer` but no `onObjectDrop` when it
  is let go: watch `held_by_color` / `resting` to know when it has landed (2026-11-29).
- A card moved with `setPosition` from `onObjectDrop` keeps the speed it was released with: a Contraption
  dragged onto a graveyard and sent to a spot just below the mat slid on into the hand zone and was taken
  into the hand. Zero `setVelocity` / `setAngularVelocity` and move it a frame after the drop (2026-11-29).
- A custom tile whose image fails to load opens TTS's Custom Tile import dialog for the host (seen with a
  `file:///` URL containing `%20`). A plain local path (`C:/Users/.../x.jpg`, spaces and all) loads, which
  helps test a new image before it is pushed (2026-11-29).
- An object's buttons may sit outside its bounds: the zone board's Scry / Surveil / Mulligan float
  beside the tile and render and take real clicks there. A button's local +x on a tile turned to
  `seatYaw` is the owner's right (TTS mirrors button x) (2026-10-30).

## Visibility and privacy

- TTS can lose an object's `setInvisibleTo` list when a player picks it up, moves it or flips it:
  re-apply on every pickup/drop/state change, and again ~3 frames later.
- Hidden zones are drawn as solid blocks in the owner's color and ignore their tint.
- `setHiddenFrom(others)` lets others see the card back; `setInvisibleTo(others)` hides it entirely.
- Multiplayer (8P, host White + guest Blue, 2026-11-28): on the guest's screen its own locked pack
  cards stood tilted like dominoes, while the host's autosave 23 s later held them flat at their spots.
  So a client can show a locked, script-moved card in a transform the host doesn't have; turning it
  over (queued face-down -> face-up) is the suspect. `layoutPack` now places such cards slightly high
  and sets the transform again 0.6 s later (`placeLocked`). Whether that cures it has not been seen yet.
- Lua errors are not written to `Player.log`; they only show in the host's chat. The host's
  `TS_AutoSave*.json` (every ~5 min, with a thumbnail of the host's view) holds the script state and
  every transform, which is enough to inspect a game in progress without touching it.
- `draft-duel-live exec`: a `return` value never comes back (TTS v14.2.2, 2026-11-28); `print` does.
  Report test results with `print` (in game chat: keep hidden information out of it).
- 8P set drafts (2026-11-28, singleplayer): `spawnObjectData` copies of cards from a set deck's embedded
  JSON (GUIDs dropped) come back as objects at once, take their images from the sheets, lock and flip
  like dealt cube cards; Start Draft with Star Trek dealt every pack in well under a second.
- TTS's Lua `JSON.decode` turns a `—`-style escape into its UTF-8 bytes as separate characters
  (2026-11-28: "Token Artifact Creature â Borg"; every set-card copy and token text with a dash
  or accent). Literal non-ASCII text decodes fine, so script headers are written with `ensure_ascii=False`
  (`tts_save._json`). `spawnObjectJSON` (C#) was never affected.
- Starting a set draft the first time makes TTS stop answering for ~20 s while it downloads and decodes the
  set's sheets (Beta: 13); it carries on by itself, and later starts are quick (images cached).
- Computer-use clicks on the XML UI right after TTS gains focus can miss (Start Draft, the Cube button);
  the same click a little later works. Not a bug in the mod.

## Scripting lifecycle

- Buttons, context menus and visibility are not kept across a reload — rebuild them in `onLoad`.
- Context menu items are lost when a card enters a deck.
- Old saves and autosaves keep the script they were made with; test changes from a freshly built save.
- `onLoad` runs before objects are ready; this mod waits 10 frames before laying out.
- Lua's `JSON.decode` is very slow, about 12 KB/s, and the whole game stops while it runs (2026-11-28, v14.2.2:
  16 s for a 198 KB set deck, 4 s for the 98 KB token header at every load; Start Draft on Star Trek froze the
  game for most of a minute, "not responding" in Windows). Never decode anything big: embed card data as
  JSON strings handed straight to `spawnObjectJSON` (TTS parses those natively, instantly), and anything the
  script must read as Lua table constructors. The tests fail any script decode over 20 KB (`DECODE_LIMIT`).

## UI

- XML UI in the top-right corner (under TTS's player list) does not receive clicks.
- `UI.setValue` does not relabel a `Button`; use `UI.setAttribute(id, "text", …)`.
- TTS's `Dropdown` opened off-screen and couldn't be re-selected after a reload; a panel of buttons works.
- XML entities in labels show literally (`&amp;`); keep labels free of `<>&"`.
- The top ~70 px of the screen is TTS's own toolbar.

## Images and hosting

- Scryfall returns HTTP 400 for TTS's user agent (and generic library agents): download with a
  proper `User-Agent` and re-host.
- TTS caches images by URL; a changed image needs a new URL (content-hashed file names).

## Testing in game

- `/execute <lua>` in chat runs in Global (host only); lines over ~240 characters get cut.
- The external-editor API needs no screen: TTS listens on localhost:39999 and answers on 39998.
  `uv run draft-duel-live exec "<lua>"` runs Lua in Global and prints the game's prints and errors;
  script-local variables are not reachable from it. `uv run draft-duel-live load` is the editor's
  Save & Play: it swaps in the new script and reloads, and it can write the open game into the save
  file. It is **not** reliably a fresh load (once it came back fresh, once in an older session's
  sideboarding state): print the status bar after it, and reinstall the clean save afterwards (2026-10-29).
- In TTS, Start Draft was pressed while `onLoad`'s 10-frame layout had not run (`L` nil in `dealTo`):
  never rely on the delayed layout at a button press; `onStartClicked` re-measures (2026-10-29).
- After typing in chat, the next click on the table only takes focus away from the chat box.
- Driving TTS with automated (computer-use) clicks, 2026-11-29: a single click on a menu, dialog or XML UI
  button often only takes focus; a second click (or a double-click) acts. Clicks on an object's 3D buttons
  (the zone board) showed the tooltip but never fired: call the button's handler through
  `draft-duel-live exec` instead (e.g. `onZoneOpen(board, "White")`).

## Lua dialect

- TTS runs MoonSharp (Lua 5.2): no `//`, no `goto`, numbers are doubles.
