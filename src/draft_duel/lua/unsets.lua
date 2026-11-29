-- ---------------------------------------------------------------- Un-sets
-- Play helpers for the Un-sets (Draft Duel 8P's set drafts). Appended after
-- table.lua in the same chunk, so its locals (say, seatYaw, tokenSpot...) are in
-- scope; everything here is global to stay under Lua's 200-locals limit.
--
-- Attractions (Unfinity) and Contraptions (Unstable) are not part of the deck:
-- Ready to play gathers the ones in a player's deck into an Attraction /
-- Contraption deck of their own beside the sideboard pile (they don't count
-- toward the 40 cards). The zone board then shows "Open" (top Attraction onto the
-- battlefield, face up) and "Visit" (roll a d6: every Attraction you control with
-- that number lit up glows and is named in chat), or "Assemble" and "Crank" for
-- Contraptions, which live on a strip below the mat (§ Contraptions).
--
-- Stickers (Unfinity): every pack a player opens holds a sticker sheet (one of the
-- set's sticker cards, never drafted), so after the draft each player has three.
-- In a game they lie face up beside the player's sideboard with a Tickets counter.
-- Right-click one of your permanents > "Put a sticker on this..." opens a picker
-- of your unused stickers; a pick pays its ticket cost from your Tickets counter
-- and the sticker goes onto the card as a decal (it moves and taps with it) and
-- into its tooltip. "Remove stickers" (or the card going to a hand or into a
-- pile) puts them back on their sheet. STICKERS (the build's header) lists every
-- sheet's stickers: kind (name / art / ability / pt), text, ticket cost, decal url.

UN_DECKS = { attraction = "attractions", contraption = "contraptions" } -- GMNotes slot -> pile kind
UN_DECK_LABELS = { attractions = "Attraction deck", contraptions = "Contraption deck" }
UN_SPOT_STEP = 2.6       -- below a narrow mat: spots step left from the sideboard pile
STICKER_ROWS = 30        -- picker buttons per seat (three sheets of ten)
VISIT_GLOW = { 1, 0.82, 0.2 }
VISIT_GLOW_S = 15
-- Decals on a card (seen in TTS 2026-11-29, a face-up card at scale 1, camera straight down): a decal unit is DECAL_UNIT table
-- units across the face; local -z points at the card's top (DECAL_TOP) and local -x at its right (DECAL_X);
-- a decal under local y ~0.2 is hidden inside the card, so they sit at DECAL_Y; rotation (90, 180, 0) shows
-- the image upright. decalPlace works in table units (L.w x L.h) and refreshStickers converts.
DECAL_UNIT = 1
DECAL_TOP = -1
DECAL_X = -1
DECAL_Y = 0.25

stickerSheets = {}  -- color -> sticker-sheet card indices (CUBE_CARDS[cubeKey]) from the packs they opened
stickerObjs = {}    -- color -> GUIDs of their sheets on the table during a game
stuck = {}          -- card GUID -> { desc = its own description, list = { { owner, k, i } } }
extraDecks = {}     -- color -> { attractions = true } once Ready split them off
stickerTarget = {}  -- color -> GUID of the card the open picker is for
stickerRows = {}    -- color -> { { k, i } } per picker button

-- True when the set on the table has sticker sheets (Unfinity).
function setHasStickers()
  return boosterSet() ~= nil and #(setCards().pools.sticker or {}) > 0
end

-- dealTo: a seat opened a pack, so it keeps that pack's sticker sheet.
function gainStickerSheet(color, pools)
  if isCpuSeat(color) then return end
  local i = Booster.sticker(pools, math.random)
  if i == nil then return end
  stickerSheets[color] = stickerSheets[color] or {}
  table.insert(stickerSheets[color], i)
end

-- The sheet name of sticker card i (CUBE_INFOS[cubeKey][i].sheet).
function stickerSheetName(i)
  local info = CUBE_INFOS and CUBE_INFOS[cubeKey] and CUBE_INFOS[cubeKey][i]
  return info and info.sheet
end

-- Spot n (1 = next to the sideboard) of the seat's Un-set row: the extra deck, then the sticker
-- sheets, then the Tickets counter. Below a narrow mat the row runs left along d; beside a wide
-- one it runs toward the middle line.
function unSpot(color, n)
  if SIDEBOARD_D >= UNTAP_D_MAX then
    return SIDEBOARD_U - n * UN_SPOT_STEP, SIDEBOARD_D
  end
  return SIDEBOARD_U, SIDEBOARD_D - n * (L.h + 0.3)
end

-- ---------------------------------------------------------------- Attraction / Contraption decks

-- The deck's cards without the ones that go in an Attraction / Contraption deck, and those by kind.
function splitExtraDecks(color, cards)
  local deck, extra = {}, {}
  extraDecks[color] = nil
  for _, o in ipairs(cards) do
    local kind = UN_DECKS[cardInfo(o).slot or ""]
    if kind then
      extra[kind] = extra[kind] or {}
      table.insert(extra[kind], o)
      extraDecks[color] = extraDecks[color] or {}
      extraDecks[color][kind] = true
    else
      table.insert(deck, o)
    end
  end
  return deck, extra
end

-- readyUp: gathers each extra deck face down in its spot (and lays the Contraption strip).
function gatherExtraDecks(color, extra)
  for kind, cards in pairs(extra) do
    local u, d = unSpot(color, 1)
    gatherPile(color, cards, u, d, kind)
    if kind == "contraptions" then placeSprocketStrip(color) end
  end
end

function hasExtraDeck(color, kind)
  return extraDecks[color] ~= nil and extraDecks[color][kind] == true
end

-- The seat's Attraction / Contraption deck (or its last card).
function findExtraDeck(color, kind)
  local guid = piles[color] and piles[color][kind]
  local pile = guid and getObjectFromGUID(guid) or nil
  if pile then return pile end
  local u, d = unSpot(color, 1)
  return objectAt(color, u, d)
end

-- Opens an Attraction (or, with a spot, assembles a Contraption there): the top card face up.
function openTop(color, kind, spot, done)
  if not playing or L == nil then return end
  local pile = findExtraDeck(color, kind)
  local label = UN_DECK_LABELS[kind]
  if pile == nil then
    say(color, "Your " .. label .. " is empty" .. (kind == "contraptions" and ": nothing happens." or "."))
    return
  end
  spot = spot or tokenSpot(color, nil)
  local rot = { x = 0, y = seatYaw(color), z = 0 }
  local card
  if pile.type == "Deck" then
    card = pile.takeObject({ position = spot, rotation = rot, smooth = false })
  else
    pile.setPosition(spot)
    pile.setRotation(rot)
    card = pile
  end
  if card then
    card.setInvisibleTo({})
    if done then
      done(card)
    else
      broadcastToAll(color .. " opens an Attraction: " .. card.getName() .. ".", { 0.6, 0.85, 1 })
    end
  end
end

-- True when the card is face up on the seat's battlefield (not in a hand, not a pile spot past the mat).
function onBattlefield(color, o)
  local p = o.getPosition()
  local d = p.z * sideSign(color)
  local z = o.getRotation().z % 360
  return seatAt(p) == color and d > 0.5 and d < UNTAP_D_MAX and (z < 10 or z > 350) and not inSomeHand(o)
end

-- Rolls a d6 to visit the seat's Attractions: every one with that number lit up glows.
function visitAttractions(color)
  if not playing or L == nil then return end
  local roll = math.random(1, 6)
  local names, controlled = {}, 0
  for _, o in ipairs(getObjects()) do
    if o.type == "Card" then
      local info = cardInfo(o)
      if info.slot == "attraction" and onBattlefield(color, o) then
        controlled = controlled + 1
        for _, n in ipairs(info.lights or {}) do
          if n == roll then
            o.highlightOn(VISIT_GLOW, VISIT_GLOW_S)
            table.insert(names, o.getName())
          end
        end
      end
    end
  end
  local result
  if controlled == 0 then
    result = " (no Attractions to visit)"
  elseif #names == 0 then
    result = ": no Attraction lit up"
  else
    result = ": visit " .. table.concat(names, ", ")
  end
  broadcastToAll(color .. " rolls a " .. roll .. " to visit Attractions" .. result .. ".", { 1, 0.82, 0.3 })
end

function onZoneOpen(board, color)
  local owner = ownsBoard(board, color)
  if owner then openTop(owner, "attractions") end
end

function onZoneVisit(board, color)
  local owner = ownsBoard(board, color)
  if owner then visitAttractions(owner) end
end

function onZoneAssemble(board, color)
  local owner = ownsBoard(board, color)
  if owner then assembleContraption(owner) end
end

function onZoneCrank(board, color)
  local owner = ownsBoard(board, color)
  if owner then crankContraptions(owner) end
end

table.insert(BOARD_BUTTONS, { key = "open", click = "onZoneOpen", color = { 0.62, 0.36, 0.08 },
  tooltip = "Open an Attraction: the top card of your Attraction deck onto the battlefield",
  only = function(color) return hasExtraDeck(color, "attractions") end })
table.insert(BOARD_BUTTONS, { key = "visit", click = "onZoneVisit", color = { 0.7, 0.55, 0.05 },
  tooltip = "Roll to visit your Attractions (a d6, as your first main phase begins): the ones with that number lit up glow",
  only = function(color) return hasExtraDeck(color, "attractions") end })
table.insert(BOARD_BUTTONS, { key = "assemble", click = "onZoneAssemble", color = { 0.45, 0.45, 0.5 },
  tooltip = "Assemble a Contraption: the top card of your Contraption deck onto your emptiest sprocket "
    .. "(right-click it to reassemble it onto another)",
  only = function(color) return hasExtraDeck(color, "contraptions") end })
table.insert(BOARD_BUTTONS, { key = "crank", click = "onZoneCrank", color = { 0.62, 0.3, 0.1 },
  tooltip = "Your upkeep: move the CRANK! counter to the next sprocket; the Contraptions there glow and you may crank them",
  labelFor = function(color) return "Crank: " .. (crank[color] or 3) end,
  only = function(color) return hasExtraDeck(color, "contraptions") end })

-- ---------------------------------------------------------------- Contraptions (Unstable)
-- A seat with a Contraption deck gets a strip below its mat (ZONES.sprockets: drawn by
-- zones.render_sprockets) with four lanes, left to right: the scrapyard and sprockets 1-3,
-- at unSpot(color, 5 - lane), so the row reads scrapyard, 1, 2, 3, Contraption deck,
-- sideboard. Assemble puts the top Contraption on the sprocket holding the fewest (ties:
-- the lowest); more on one sprocket cascade toward the middle (SPROCKET_CASCADE). The
-- CRANK! counter (crank[color]) starts each game on sprocket 3; Crank (the board button,
-- or the CRANK! marker over the strip) moves it on and makes the Contraptions on that
-- sprocket glow. Right-click a Contraption to reassemble it onto another sprocket or put
-- it in the scrapyard; one dropped on a graveyard slot goes to the scrapyard instead.
-- (Lanes are laid out for a narrow mat, the 8P table: the only save with the Un-sets.)

SPROCKET_CASCADE = 0.75
SPROCKET_GLOW = { 1, 0.55, 0.15 }
crank = {}           -- color -> sprocket (1-3) the CRANK! counter is on
sprocketStrips = {}  -- color -> GUID of the seat's strip

-- Lane 0 is the scrapyard, 1-3 the sprockets: owner-relative u, d.
function laneSpot(color, lane)
  return unSpot(color, 5 - lane)
end

-- The lane a card lies in (0-3), or nil.
function laneOf(color, obj)
  local p = obj.getPosition()
  if seatAt(p) ~= color then return nil end
  local u, d = ownerU(color, p.x), p.z * sideSign(color)
  local _, d0 = laneSpot(color, 0)
  if d < d0 - 3.2 or d > d0 + 2 then return nil end
  for lane = 0, 3 do
    local lu = laneSpot(color, lane)
    if math.abs(u - lu) < UN_SPOT_STEP / 2 then return lane end
  end
  return nil
end

function isContraption(obj)
  return obj ~= nil and obj.type == "Card" and cardInfo(obj).slot == "contraption"
end

-- The face-up Contraptions on a sprocket.
function contraptionsOn(color, lane)
  local out = {}
  for _, o in ipairs(getObjects()) do
    if isContraption(o) and laneOf(color, o) == lane then
      local z = o.getRotation().z % 360
      if z < 10 or z > 350 then table.insert(out, o) end
    end
  end
  return out
end

-- Where the next Contraption on a lane goes: cascaded toward the middle.
function laneDrop(color, lane, n)
  local u, d = laneSpot(color, lane)
  return seatPoint(color, u, d - n * SPROCKET_CASCADE, L.feltY + 0.4 + n * 0.08)
end

function assembleContraption(color)
  local best, fewest = 1, nil
  for lane = 1, 3 do
    local n = #contraptionsOn(color, lane)
    if fewest == nil or n < fewest then best, fewest = lane, n end
  end
  openTop(color, "contraptions", laneDrop(color, best, fewest or 0), function(card)
    broadcastToAll(color .. " assembles " .. card.getName() .. " on sprocket " .. best .. ".", { 0.6, 0.85, 1 })
    Wait.frames(function() addPlayMenu(card) end, 2)
  end)
end

-- Moves a Contraption to another sprocket (it stays on the battlefield).
function reassemble(color, obj, lane)
  local n = 0
  for _, o in ipairs(contraptionsOn(color, lane)) do
    if o ~= obj then n = n + 1 end
  end
  obj.setRotation({ x = 0, y = seatYaw(color), z = 0 })
  settleAt(obj, laneDrop(color, lane, n))
  broadcastToAll(color .. " reassembles " .. obj.getName() .. " onto sprocket " .. lane .. ".", { 0.6, 0.85, 1 })
  Wait.frames(function() addPlayMenu(obj) end, 2)
end

-- Puts a card at rest at a spot: a card just dropped keeps its release speed after setPosition and
-- slid off the strip into the hand zone beyond it (seen in TTS 2026-11-29), so stop it first.
function settleAt(obj, pos)
  obj.setVelocity({ x = 0, y = 0, z = 0 })
  obj.setAngularVelocity({ x = 0, y = 0, z = 0 })
  obj.setPosition(pos)
end

-- A Contraption leaving the battlefield goes to its owner's scrapyard (face up, a pile).
function scrapContraption(color, obj)
  local u, d = laneSpot(color, 0)
  obj.setRotation({ x = 0, y = seatYaw(color), z = 0 })
  settleAt(obj, seatPoint(color, u, d, L.feltY + 0.6))
  broadcastToAll(obj.getName() .. " goes to " .. color .. "'s scrapyard.", { 0.6, 0.85, 1 })
end

-- Upkeep: the CRANK! counter moves to the next sprocket; the Contraptions there glow.
function crankContraptions(color)
  if not playing or L == nil then return end
  local any = false
  for lane = 1, 3 do
    if #contraptionsOn(color, lane) > 0 then any = true end
  end
  if not any then
    say(color, "You control no Contraptions: the CRANK! counter stays on sprocket " .. (crank[color] or 3) .. ".")
    return
  end
  crank[color] = (crank[color] or 3) % 3 + 1
  local names = {}
  for _, o in ipairs(contraptionsOn(color, crank[color])) do
    o.highlightOn(SPROCKET_GLOW, VISIT_GLOW_S)
    table.insert(names, o.getName())
  end
  broadcastToAll(color .. " moves the CRANK! counter to sprocket " .. crank[color]
    .. (#names > 0 and (" and may crank " .. table.concat(names, ", ")) or " (no Contraptions there)") .. ".",
    { 1, 0.6, 0.25 })
  refreshCrank(color)
end

function onSprocketCrank(strip, color)
  for c, guid in pairs(sprocketStrips) do
    if guid == strip.getGUID() then
      if color ~= c then
        say(color, "That is " .. c .. "'s CRANK! counter.")
        return
      end
      crankContraptions(c)
    end
  end
end

-- The CRANK! marker over the sprocket the counter is on, and the board's Crank label.
function refreshCrank(color)
  local strip = sprocketStrips[color] and getObjectFromGUID(sprocketStrips[color]) or nil
  if strip and ZONES and ZONES.sprockets then
    local sp = ZONES.sprockets
    local s = sp.h / 2
    local cu, cd = laneSpot(color, 0)
    local u3 = laneSpot(color, 3)
    cu = (cu + u3) / 2
    local lu = laneSpot(color, crank[color] or 3)
    strip.clearButtons()
    strip.createButton({
      click_function = "onSprocketCrank", function_owner = Global, label = "CRANK!",
      -- just above the strip (toward the middle): over the lane, Contraptions cascading up it hid the marker
      position = { x = BUTTON_X_SIGN * (lu - cu) / s, y = BOARD_THICKNESS / 2 + 0.05, z = (-sp.h / 2 - 0.35) / s },
      width = 2.2 * BUTTON_UNITS / s, height = 0.55 * BUTTON_UNITS / s, font_size = 0.4 * BUTTON_UNITS / s,
      color = { 0.75, 0.32, 0.08 }, font_color = { 1, 1, 1 },
      tooltip = "The CRANK! counter is on sprocket " .. (crank[color] or 3) .. ". Click on your upkeep to move it on.",
    })
  end
  local board = boards[color] and getObjectFromGUID(boards[color]) or nil
  if board then addBoardButtons(board, color) end
end

-- readyUp: the seat's strip, a locked tile below its mat.
function placeSprocketStrip(color)
  removeSprocketStrip(color)
  if ZONES == nil or ZONES.sprockets == nil or ZONES.sprockets.url == nil or L == nil then return end
  if SIDEBOARD_D < UNTAP_D_MAX then return end -- (laid out for a narrow mat: the 8P table)
  local sp = ZONES.sprockets
  local u0, d = laneSpot(color, 0)
  local u3 = laneSpot(color, 3)
  local s = sp.h / 2
  local tile = spawnObject({
    type = "Custom_Tile",
    position = seatPoint(color, (u0 + u3) / 2, d, L.feltY + BOARD_THICKNESS / 2 + 0.01),
    rotation = { x = 0, y = seatYaw(color), z = 0 },
    scale = { x = s, y = 1, z = s },
    sound = false,
    callback_function = function(o)
      o.setName(color .. " sprockets")
      o.setLock(true)
      sprocketStrips[color] = o.getGUID()
      refreshCrank(color)
    end,
  })
  if tile == nil then return end
  tile.setCustomObject({ image = sp.url, type = 0, thickness = BOARD_THICKNESS, stackable = false, stretch = true })
  tile.setLock(true)
  sprocketStrips[color] = tile.getGUID()
end

function removeSprocketStrip(color)
  local old = sprocketStrips[color] and getObjectFromGUID(sprocketStrips[color]) or nil
  if old then old.destruct() end
  sprocketStrips[color] = nil
end

-- addPlayMenu: a Contraption's sprocket items.
function addContraptionMenu(obj)
  if not playing or not isContraption(obj) then return end
  local owner = seatAt(obj.getPosition())
  if owner == nil or not hasExtraDeck(owner, "contraptions") then return end
  local lane = laneOf(owner, obj)
  for to = 1, 3 do
    if to ~= lane then
      obj.addContextMenuItem((lane and lane > 0 and "Reassemble" or "Assemble") .. " on sprocket " .. to,
        function(color) reassemble(owner, obj, to) end)
    end
  end
  if lane ~= 0 then
    obj.addContextMenuItem("Put in scrapyard", function(color) scrapContraption(owner, obj) end)
  end
end

-- onObjectDrop while playing: a Contraption dropped on a graveyard slot goes to the scrapyard.
function contraptionDropped(color, obj)
  if not isContraption(obj) or ZONES == nil or L == nil then return false end
  local p = obj.getPosition()
  for _, seat in ipairs(PLAY) do
    if hasExtraDeck(seat, "contraptions") then
      local x, z = worldX(seat, ZONES.board.u), sideSign(seat) * ZONES.slots.graveyard.d
      if math.abs(p.x - x) < L.w and math.abs(p.z - z) < L.h * 0.75 then
        Wait.frames(function() scrapContraption(seat, obj) end, 1) -- (after TTS has finished the drop)
        return true
      end
    end
  end
  Wait.frames(function() addPlayMenu(obj) end, 2) -- (the sprocket items follow it)
  return false
end

-- startGame: every seat's CRANK! counter starts on sprocket 3.
function startContraptions()
  for _, color in ipairs(PLAY) do
    if hasExtraDeck(color, "contraptions") then
      crank[color] = 3
      if sprocketStrips[color] == nil then placeSprocketStrip(color) else refreshCrank(color) end
    end
  end
end

-- Piles of a seat's own cards outside the library (game test census): extra decks and the scrapyard.
function unPiles(color)
  local out = {}
  for kind in pairs(extraDecks[color] or {}) do
    local pile = findExtraDeck(color, kind)
    if pile and pile.type == "Deck" then table.insert(out, pile) end
  end
  if hasExtraDeck(color, "contraptions") then
    local u, d = laneSpot(color, 0)
    local pile = objectAt(color, u, d)
    if pile and pile.type == "Deck" then table.insert(out, pile) end
  end
  return out
end

-- ---------------------------------------------------------------- stickers

function ticketsCounter(color)
  for _, o in ipairs(getObjects()) do
    if o.type == "Counter" and o.getName() == color .. " tickets" then return o end
  end
  return nil
end

-- startGame: each seat's sticker sheets face up in its row, and a Tickets counter at 0.
function placeStickerSheets()
  if not setHasStickers() then return end
  for _, color in ipairs(PLAY) do
    stickerObjs[color] = {}
    local sheets = stickerSheets[color] or {}
    for k, i in ipairs(sheets) do
      local json = cardCopyJson(cubeKey, i)
      local u, d = unSpot(color, k + 1)
      if json then
        local o = spawnObjectJSON({ json = json, position = seatPoint(color, u, d, L.feltY + 0.5),
                                    rotation = { x = 0, y = seatYaw(color), z = 0 } })
        if o then table.insert(stickerObjs[color], o.getGUID()) end
      end
    end
    if ticketsCounter(color) == nil then
      local u, d = unSpot(color, #sheets + 2)
      spawnObject({
        type = "Counter",
        position = seatPoint(color, u, d, L.feltY + 0.5),
        rotation = { x = 0, y = seatYaw(color), z = 0 },
        callback_function = function(counter)
          counter.Counter.setValue(0)
          counter.setName(color .. " tickets")
          counter.setDescription("Your {TK} tickets: stickers cost them.")
        end,
      })
    end
  end
end

-- nextGame: stickers come off every card; the sheets and Tickets counters leave the table.
function clearUnGame()
  for guid in pairs(stuck) do
    local o = getObjectFromGUID(guid)
    if o then unstick(o, true) end
  end
  stuck = {}
  for _, color in ipairs(COLORS) do
    for _, guid in ipairs(stickerObjs[color] or {}) do
      local o = getObjectFromGUID(guid)
      if o then o.destruct() end
    end
    local t = ticketsCounter(color)
    if t then t.destruct() end
    showStickerPicker(color, false)
  end
  for _, color in ipairs(COLORS) do removeSprocketStrip(color) end
  stickerObjs, extraDecks, crank = {}, {}, {}
end

-- A permanent that can take a sticker: a drafted card or a token, never a sticker sheet.
function stickerable(obj)
  if not playing or not setHasStickers() or obj == nil or obj.type ~= "Card" then return false end
  local info = cardInfo(obj)
  return info.slot ~= "sticker" and (info.id ~= nil or info.token ~= nil)
end

-- addPlayMenu: the Un-set items (it has cleared the menu already).
function addUnMenus(obj)
  addContraptionMenu(obj)
  addStickerMenu(obj)
end

function addStickerMenu(obj)
  if not stickerable(obj) then return end
  obj.addContextMenuItem("Put a sticker on this...", function(color) openStickerPicker(color, obj) end)
  if stuck[obj.getGUID()] then
    obj.addContextMenuItem("Remove stickers", function(color)
      unstick(obj)
      broadcastToAll(color .. " takes the stickers off " .. obj.getName() .. ".", { 0.6, 0.85, 1 })
    end)
  end
end

function stickerInUse(owner, k, i)
  for _, s in pairs(stuck) do
    for _, e in ipairs(s.list) do
      if e[1] == owner and e[2] == k and e[3] == i then return true end
    end
  end
  return false
end

function showStickerPicker(color, open)
  UI.setAttribute("stickerPicker_" .. color, "active", open and "true" or "false")
  if not open then stickerTarget[color] = nil end
end

local STICKER_KIND_LABEL = { name = "Name", art = "Art", ability = "Ability", pt = "P/T" }

-- One picker row: "Name: Eldrazi", "[2] Haste", "[3] P/T 5/3", "Art (Eldrazi Guacamole Tightrope)".
function stickerLabel(sheet, s)
  if s.kind == "name" then return "Name: " .. s.text end
  if s.kind == "art" then return "Art sticker (" .. sheet .. ")" end
  if s.kind == "pt" then return "[" .. s.cost .. "] P/T " .. s.text end
  return "[" .. s.cost .. "] " .. s.text
end

function openStickerPicker(color, obj)
  if not inList(PLAY, color) then
    say(color, "Sit at the table to use stickers.")
    return
  end
  local sheets = stickerSheets[color] or {}
  if #sheets == 0 then
    say(color, "You have no sticker sheets.")
    return
  end
  stickerTarget[color] = obj.getGUID()
  stickerRows[color] = {}
  local n = 0
  for k, i in ipairs(sheets) do
    local name = stickerSheetName(i)
    for j, s in ipairs(STICKERS and name and STICKERS[name] or {}) do
      if n < STICKER_ROWS and not stickerInUse(color, k, j) then
        n = n + 1
        stickerRows[color][n] = { k, j }
        local id = "stk_" .. color .. "_" .. n
        UI.setAttribute(id, "text", stickerLabel(name, s))
        UI.setAttribute(id, "tooltip", (STICKER_KIND_LABEL[s.kind] or "") .. " sticker"
          .. (s.cost > 0 and (", " .. s.cost .. " tickets") or "") .. (s.text ~= "" and (": " .. s.text) or ""))
        UI.setAttribute(id, "active", "true")
      end
    end
  end
  for m = n + 1, STICKER_ROWS do UI.setAttribute("stk_" .. color .. "_" .. m, "active", "false") end
  UI.setAttribute("stickerTitle_" .. color, "text", "Put a sticker on " .. obj.getName()
    .. "   (tickets: " .. ticketCount(color) .. ")")
  if n == 0 then
    say(color, "All your stickers are in use.")
    return
  end
  showStickerPicker(color, true)
end

function ticketCount(color)
  local t = ticketsCounter(color)
  return t and t.Counter.getValue() or 0
end

function onStickerClose(player)
  showStickerPicker(player.color, false)
end

function onStickerPick(player, _, id)
  local color, n = id:match("^stk_(%a+)_(%d+)$")
  if color == nil or player.color ~= color then return end
  local row = stickerRows[color] and stickerRows[color][tonumber(n)]
  local target = stickerTarget[color] and getObjectFromGUID(stickerTarget[color]) or nil
  showStickerPicker(color, false)
  if row == nil or target == nil then return end
  applySticker(color, target, row[1], row[2])
end

-- Sticker j of the seat's k-th sheet onto the card: pays its tickets, adds the decal and tooltip line.
function applySticker(color, obj, k, j)
  local i = stickerSheets[color] and stickerSheets[color][k]
  local sheet = i and stickerSheetName(i)
  local s = sheet and STICKERS and STICKERS[sheet] and STICKERS[sheet][j]
  if s == nil or stickerInUse(color, k, j) then return false end
  if s.cost > 0 then
    local t = ticketsCounter(color)
    local have = t and t.Counter.getValue() or 0
    if have < s.cost then
      say(color, "That sticker costs " .. s.cost .. " tickets; you have " .. have .. ".")
      return false
    end
    t.Counter.setValue(have - s.cost)
  end
  local guid = obj.getGUID()
  stuck[guid] = stuck[guid] or { desc = obj.getDescription(), list = {} }
  table.insert(stuck[guid].list, { color, k, j })
  refreshStickers(obj)
  addPlayMenu(obj)
  broadcastToAll(color .. " puts " .. stickerLabel(sheet, s) .. " on " .. obj.getName()
    .. (s.cost > 0 and (" (" .. s.cost .. " tickets)") or "") .. ".", { 0.6, 0.85, 1 })
  return true
end

-- Where the n-th sticker of a kind sits on a card: x, z (card units) and width.
function decalPlace(kind, n)
  local w, h = L.w, L.h
  local function fromTop(f) return DECAL_TOP * (h / 2 - f * h) end
  if kind == "name" then return (-0.31 + 0.31 * ((n - 1) % 3)) * w, fromTop(0.075), 0.3 * w, 96 / 420 end
  if kind == "art" then return (-0.2 + 0.2 * ((n - 1) % 3)) * w, fromTop(0.32), 0.42 * w, 260 / 360 end
  if kind == "ability" then return 0, fromTop(0.68 + 0.17 * ((n - 1) % 2)), 0.86 * w, 200 / 720 end
  return 0.3 * w, fromTop(0.925), 0.34 * w, 110 / 260 -- p/t: a later one covers an earlier one
end

-- Re-draws a card's sticker decals and tooltip from stuck.
function refreshStickers(obj)
  local s = stuck[obj.getGUID()]
  local decals, lines, seen = {}, {}, {}
  for _, e in ipairs(s and s.list or {}) do
    local i = stickerSheets[e[1]] and stickerSheets[e[1]][e[2]]
    local sheet = i and stickerSheetName(i)
    local st = sheet and STICKERS and STICKERS[sheet] and STICKERS[sheet][e[3]]
    if st then
      seen[st.kind] = (seen[st.kind] or 0) + 1
      local x, z, w, aspect = decalPlace(st.kind, seen[st.kind])
      table.insert(decals, { name = "sticker" .. #decals + 1, url = st.url,
                             position = { x = DECAL_X * x / DECAL_UNIT, y = DECAL_Y + #decals * 0.01, z = z / DECAL_UNIT },
                             rotation = { x = 90, y = 180, z = 0 },
                             scale = { x = w / DECAL_UNIT, y = w * aspect / DECAL_UNIT, z = 1 } })
      table.insert(lines, (STICKER_KIND_LABEL[st.kind] or "") .. " sticker: "
        .. (st.text ~= "" and st.text or sheet))
    end
  end
  obj.setDecals(decals)
  if s then
    obj.setDescription(#lines > 0 and ("[b]" .. table.concat(lines, "\n") .. "[/b]\n\n" .. (s.desc or "")) or s.desc or "")
  end
end

-- Takes every sticker off a card: back on its sheet (quiet: no menu refresh).
function unstick(obj, quiet)
  local s = stuck[obj.getGUID()]
  stuck[obj.getGUID()] = nil
  obj.setDecals({})
  if s then obj.setDescription(s.desc or "") end
  if not quiet then addPlayMenu(obj) end
end

-- Stickers come off a card that leaves the battlefield: into a hand or a pile.
function onObjectEnterZone(zone, obj)
  if zone and zone.type == "Hand" and obj and stuck[obj.getGUID()] then unstick(obj) end
end

function onObjectEnterContainer(container, obj)
  if obj and stuck[obj.getGUID()] then stuck[obj.getGUID()] = nil end
end

-- A card back out of a pile may still carry decals it went in with.
function cleanDecals(obj)
  if obj == nil or obj.type ~= "Card" or stuck[obj.getGUID()] then return end
  local d = obj.getDecals and obj.getDecals() or nil
  if d and #d > 0 then obj.setDecals({}) end
end

-- ---------------------------------------------------------------- state

function unState()
  return { sheets = stickerSheets, objs = stickerObjs, stuck = stuck, extra = extraDecks, crank = crank,
           strips = sprocketStrips }
end

function restoreUnState(s)
  s = s or {}
  stickerSheets = s.sheets or {}
  stickerObjs = s.objs or {}
  stuck = s.stuck or {}
  extraDecks = s.extra or {}
  crank = s.crank or {}
  sprocketStrips = s.strips or {}
  if next(sprocketStrips) then
    Wait.frames(function() -- after a reload the strips' CRANK! buttons are gone (buttons are not saved)
      for color in pairs(sprocketStrips) do refreshCrank(color) end
    end, 20)
  end
end
