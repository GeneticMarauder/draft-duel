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
stickerDeck = {}    -- color -> sheet names in the seat's sticker deck (built at deck building, § sticker deck)
peeled = {}         -- "<owner>/<k>/<j>" -> GUID of a sticker peeled off its sheet, not stuck on yet (§ peeling)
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
    chooseGameSheets(color)
    stickerObjs[color] = {}
    local sheets = stickerSheets[color] or {}
    for k, i in ipairs(sheets) do
      local json = cardCopyJson(cubeKey, i)
      local u, d = unSpot(color, k + 1)
      if json then
        local o = spawnObjectJSON({ json = json, position = seatPoint(color, u, d, L.feltY + 0.5),
                                    rotation = { x = 0, y = seatYaw(color), z = 0 } })
        if o then
          table.insert(stickerObjs[color], o.getGUID())
          Wait.frames(function() addPlayMenu(o) end, 2) -- the Peel items (§ peeling)
        end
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
  for _, o in ipairs(getObjects()) do
    if cardInfo(o).peel then o.destruct() end
  end
  stickerObjs, extraDecks, crank, peeled = {}, {}, {}, {}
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
  addSheetMenu(obj)
  addPeelMenu(obj)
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
  if peeled[owner .. "/" .. k .. "/" .. i] then return true end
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
-- Pays a sticker's ticket cost from the seat's Tickets counter and returns what was paid. Short of
-- tickets it only warns (players keep their own count) and takes nothing: never refuses.
function payTickets(color, cost)
  if cost <= 0 then return 0 end
  local t = ticketsCounter(color)
  local have = t and t.Counter.getValue() or 0
  if have < cost then
    say(color, "That sticker costs " .. cost .. " tickets; you have " .. have .. ".")
    return 0
  end
  t.Counter.setValue(have - cost)
  return cost
end

-- Sticks sticker j of the seat's k-th sheet on a card. paid: its tickets were paid already (it was
-- peeled off the sheet), so moving it onto a card costs nothing more.
function applySticker(color, obj, k, j, paid)
  local i = stickerSheets[color] and stickerSheets[color][k]
  local sheet = i and stickerSheetName(i)
  local s = sheet and STICKERS and STICKERS[sheet] and STICKERS[sheet][j]
  if s == nil or stickerInUse(color, k, j) then return false end
  if not paid then payTickets(color, s.cost) end
  local guid = obj.getGUID()
  stuck[guid] = stuck[guid] or { desc = obj.getDescription(), list = {} }
  table.insert(stuck[guid].list, { color, k, j })
  refreshStickers(obj)
  addPlayMenu(obj)
  refreshSheetMenus(color)
  broadcastToAll(color .. " puts " .. stickerLabel(sheet, s) .. " on " .. obj.getName()
    .. ((s.cost > 0 and not paid) and (" (" .. s.cost .. " tickets)") or "") .. ".", { 0.6, 0.85, 1 })
  return true
end

-- Where the n-th sticker of a kind sits on a card: x, z (card units) and width.
function decalPlace(kind, n)
  local w, h = L.w, L.h
  local function fromTop(f) return DECAL_TOP * (h / 2 - f * h) end
  if kind == "name" then return (-0.31 + 0.31 * ((n - 1) % 3)) * w, fromTop(0.075), 0.3 * w, 96 / 420 end
  if kind == "art" then return (-0.22 + 0.22 * ((n - 1) % 3)) * w, fromTop(0.3), 0.36 * w, 1 end -- (a square)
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
  if not quiet then
    addPlayMenu(obj)
    for _, e in ipairs(s and s.list or {}) do refreshSheetMenus(e[1]) end
  end
end

-- Stickers come off a card that leaves the battlefield: into a hand or a pile.
function onObjectEnterZone(zone, obj)
  if zone and zone.type == "Hand" and obj and stuck[obj.getGUID()] then unstick(obj) end
end

function onObjectEnterContainer(container, obj)
  if obj and stuck[obj.getGUID()] then stuck[obj.getGUID()] = nil end
  if building and isStickerSheet(obj) then Wait.frames(layoutStickerRows, 3) end -- (a sheet back in the pile)
end

-- A card back out of a pile may still carry decals it went in with.
function cleanDecals(obj)
  if obj == nil or obj.type ~= "Card" or stuck[obj.getGUID()] then return end
  local d = obj.getDecals and obj.getDecals() or nil
  if d and #d > 0 then obj.setDecals({}) end
end

-- ---------------------------------------------------------------- peeling (sheet first)
-- Right-click one of your sticker sheets > "Peel: <sticker>": its ticket cost is paid from
-- your Tickets counter (too few tickets: just a warning) and it comes off as a token
-- beside it (peeled, so no one else can use it). Drop the token on a card or token to stick
-- it there; moving it around costs nothing more. Right-click a peeled sticker > "Put back on
-- the sheet" (the tickets it took come back). The card-first picker (Put a sticker on this...)
-- pays, or warns, when a sticker is picked.

PEEL_SCALE = { name = 0.1, art = 0.5, ability = 0.33, pt = 0.2 } -- token scale: a token is ~1.8 units tall per 1 (seen in TTS), its width follows the image; ~1.2x its decal

function isStickerSheet(obj)
  return obj ~= nil and obj.type == "Card" and cardInfo(obj).slot == "sticker"
end

-- The owner and sheet number k of one of the sheets on the table in a game.
function sheetOwner(obj)
  for color, list in pairs(stickerObjs) do
    for k, guid in ipairs(list) do
      if guid == obj.getGUID() then return color, k end
    end
  end
  return nil
end

function refreshSheetMenus(color)
  for _, guid in ipairs(stickerObjs[color] or {}) do
    local o = getObjectFromGUID(guid)
    if o then addPlayMenu(o) end
  end
end

-- addPlayMenu: a game sheet's Peel items, one per sticker still on it.
function addSheetMenu(obj)
  if not playing or not isStickerSheet(obj) then return end
  local owner, k = sheetOwner(obj)
  if owner == nil then return end
  local name = stickerSheetName(stickerSheets[owner][k])
  local arts = 0
  for j, s in ipairs(STICKERS and name and STICKERS[name] or {}) do
    if s.kind == "art" then arts = arts + 1 end
    if not stickerInUse(owner, k, j) then
      local label = stickerLabel(name, s)
      if s.kind == "art" then label = "Art sticker " .. arts end
      if #label > 40 then label = label:sub(1, 38) .. "..." end
      obj.addContextMenuItem("Peel: " .. label, function(color) peelSticker(color, owner, k, j) end)
    end
  end
end

-- Takes a sticker off its sheet as a token the player drags onto a card.
function peelSticker(color, owner, k, j)
  if color ~= owner then
    say(color, "Those are " .. owner .. "'s stickers.")
    return
  end
  local sheetObj = getObjectFromGUID(stickerObjs[owner][k])
  local name = stickerSheetName(stickerSheets[owner][k])
  local s = name and STICKERS and STICKERS[name] and STICKERS[name][j]
  if s == nil or sheetObj == nil or stickerInUse(owner, k, j) then return end
  local paid = payTickets(owner, s.cost) -- (peeling it off is when it is paid for; short: a warning)
  if paid > 0 then
    broadcastToAll(owner .. " peels " .. stickerLabel(name, s) .. " off a sticker sheet (" .. s.cost .. " tickets).",
      { 0.6, 0.85, 1 })
  end
  local p = sheetObj.getPosition()
  local u = ownerU(owner, p.x)
  local key = owner .. "/" .. k .. "/" .. j
  local scale = PEEL_SCALE[s.kind] or 0.4
  local token = spawnObject({
    type = "Custom_Token",
    position = seatPoint(owner, u, UNTAP_D_MAX - 3.2, L.feltY + 1),
    rotation = { x = 0, y = seatYaw(owner), z = 0 },
    scale = { x = scale, y = 1, z = scale },
    sound = false,
  })
  if token == nil then return end
  token.setCustomObject({ image = s.url, thickness = 0.05, merge_distance = 5, stackable = false })
  token.setName("Sticker: " .. (s.text ~= "" and s.text or name))
  token.setDescription(stickerLabel(name, s) .. "\nDrop it on a card to stick it there.")
  token.setGMNotes(JSON.encode({ peel = owner, k = k, j = j, paid = paid }))
  peeled[key] = token.getGUID()
  Wait.frames(function() addPlayMenu(token) end, 2)
  refreshSheetMenus(owner)
end

-- addPlayMenu: a peeled sticker goes back on its sheet.
function addPeelMenu(obj)
  if not playing or obj == nil then return end
  local info = cardInfo(obj)
  if info.peel == nil then return end
  obj.addContextMenuItem("Put back on the sheet", function(color)
    if color ~= info.peel then return end
    unpeel(obj)
  end)
end

-- A peeled sticker back on its sheet: its tickets come back.
function unpeel(token)
  local info = cardInfo(token)
  peeled[info.peel .. "/" .. info.k .. "/" .. info.j] = nil
  token.destruct()
  local t = ticketsCounter(info.peel)
  if (info.paid or 0) > 0 and t then t.Counter.setValue(t.Counter.getValue() + info.paid) end
  refreshSheetMenus(info.peel)
end

-- The topmost card a dropped sticker lies on (drafted cards and tokens, not sheets).
function cardUnder(x, z, except)
  local best = nil
  for _, o in ipairs(getObjects()) do
    if o ~= except and stickerable(o) and not inSomeHand(o) then
      local p = o.getPosition()
      local b = boundsSize(o) or { x = L.w, z = L.h }
      if math.abs(p.x - x) < b.x / 2 and math.abs(p.z - z) < b.z / 2 and (best == nil or p.y > best.getPosition().y) then
        best = o
      end
    end
  end
  return best
end

-- onObjectDrop while playing: a peeled sticker dropped on a card sticks to it.
function peelDropped(color, obj)
  local info = cardInfo(obj)
  if info.peel == nil then return false end
  local p = obj.getPosition()
  local card = cardUnder(p.x, p.z, obj)
  if card == nil then return true end
  if color ~= info.peel then
    say(color, "That is " .. info.peel .. "'s sticker.")
    return true
  end
  local key = info.peel .. "/" .. info.k .. "/" .. info.j
  peeled[key] = nil -- (applySticker refuses a sticker in use)
  if applySticker(info.peel, card, info.k, info.j, true) then -- (paid when it was peeled)
    obj.destruct()
  else
    peeled[key] = obj.getGUID()
  end
  return true
end

-- onObjectDrop while playing: Contraptions and peeled stickers.
function unDropped(color, obj)
  return contraptionDropped(color, obj) or peelDropped(color, obj)
end

-- ---------------------------------------------------------------- sticker deck (deck building)
-- At deck building in an Unfinity draft each seat gets, below its mat, a face-up pile of
-- the sticker sheets ("<color> sticker sheets", beside the sideboard spot: search it to see
-- them all) and a row to its left: the seat's sticker deck, at first the sheets it opened.
-- Drag sheets between the pile and the row (the row re-lays itself, and a sheet may only
-- merge into the pile). Ready to play takes the row as the sticker deck (stickerDeck) and
-- clears both away; each game then uses three of its sheets at random (all, with three or
-- fewer: the Limited rule is up to three of the sheets you opened; Constructed, three at
-- random from ten or more). Laid out for a narrow mat (the 8P table).

STICKER_ROW = 10     -- sheets the row shows side by side; more squeeze together

-- Index (CUBE_CARDS[cubeKey]) of the sticker sheet called name.
function stickerIndex(name)
  for i, info in ipairs(CUBE_INFOS and CUBE_INFOS[cubeKey] or {}) do
    if info.sheet == name then return i end
  end
  return nil
end

function stickerRowSpot(color, n, count)
  local step = UN_SPOT_STEP
  if count > STICKER_ROW then step = UN_SPOT_STEP * (STICKER_ROW - 1) / (count - 1) end
  return SIDEBOARD_U - 2 * UN_SPOT_STEP - (n - 1) * step, SIDEBOARD_D
end

-- A sticker sheet lying loose in the seat's row (left of the pile, below the mat).
function inStickerRow(color, obj)
  local p = obj.getPosition()
  if seatAt(p) ~= color then return false end
  local u, d = ownerU(color, p.x), p.z * sideSign(color)
  return math.abs(d - SIDEBOARD_D) < 2.6 and u < SIDEBOARD_U - 1.5 * UN_SPOT_STEP
    and u > SIDEBOARD_U - (STICKER_ROW + 2) * UN_SPOT_STEP
end

function stickerPileName(color) return color .. " sticker sheets" end

-- The seat's sticker objects: the pile (deck or last card) and the sheets in its row.
function stickerBuildObjects(color)
  local pile, row = nil, {}
  local pu, pd = unSpot(color, 1)
  for _, o in ipairs(getObjects()) do
    if o.getName() == stickerPileName(color) then
      pile = o
    elseif isStickerSheet(o) and inStickerRow(color, o) then
      table.insert(row, o)
    elseif isStickerSheet(o) and seatAt(o.getPosition()) == color and math.abs(ownerU(color, o.getPosition().x) - pu) < 1.2
        and math.abs(o.getPosition().z * sideSign(color) - pd) < 1.6 then
      pile = pile or o -- the pile down to one card
    end
  end
  return pile, row
end

-- The JSON of a face-up pile of the set's sticker sheets at the given indices.
function stickerPileJson(color, indices)
  local cards, ids = {}, {}
  for _, i in ipairs(indices) do
    local json = cardCopyJson(cubeKey, i)
    if json then
      table.insert(cards, json)
      table.insert(ids, json:match('"CardID": (%d+)'))
    end
  end
  local shell = CUBE_DECKS[cubeKey]
  shell = (shell:gsub('"GUID": "%w+", ', "", 1))
  shell = (shell:gsub('"DeckIDs": %b[]', '"DeckIDs": [' .. table.concat(ids, ", ") .. "]", 1))
  shell = (shell:gsub('"Nickname": "[^"]*"', '"Nickname": "' .. stickerPileName(color) .. '"', 1))
  shell = (shell:gsub('"Description": "[^"]*"', '"Description": "' .. #cards
    .. ' sticker sheets: right-click > Search to see them, drag one into your sticker deck row."', 1))
  return shell:sub(1, -2) .. ', "ContainedObjects": [' .. table.concat(cards, ", ") .. "]}"
end

-- startDeckBuilding: (re)lays every seat's sticker pile and row from stickerDeck.
function startStickerBuilding()
  if not setHasStickers() or L == nil or SIDEBOARD_D < UNTAP_D_MAX then return end
  for _, color in ipairs(PLAY) do
    if stickerDeck[color] == nil then -- the first time: the sheets the seat opened
      local seen = {}
      stickerDeck[color] = {}
      for _, i in ipairs(stickerSheets[color] or {}) do
        local name = stickerSheetName(i)
        if name and not seen[name] then
          seen[name] = true
          table.insert(stickerDeck[color], name)
        end
      end
    end
    local pile, row = stickerBuildObjects(color)
    if pile then pile.destruct() end
    for _, o in ipairs(row) do o.destruct() end
    local inDeck, rest = {}, {}
    for _, name in ipairs(stickerDeck[color]) do inDeck[name] = true end
    for _, i in ipairs(setCards().pools.sticker or {}) do
      if not inDeck[stickerSheetName(i)] then table.insert(rest, i) end
    end
    local yaw = seatYaw(color)
    local pu, pd = unSpot(color, 1)
    if #rest > 0 then
      spawnObjectJSON({ json = stickerPileJson(color, rest), position = seatPoint(color, pu, pd, L.feltY + 0.6),
                        rotation = { x = 0, y = yaw, z = 0 } })
    end
    for n, name in ipairs(stickerDeck[color]) do
      local i = stickerIndex(name)
      local json = i and cardCopyJson(cubeKey, i)
      if json then
        local u, d = stickerRowSpot(color, n, #stickerDeck[color])
        spawnObjectJSON({ json = json, position = seatPoint(color, u, d, L.feltY + 0.4 + n * 0.02),
                          rotation = { x = 0, y = yaw, z = 0 } })
      end
    end
    say(color, "Your sticker deck is the row of sheets below your mat (" .. #stickerDeck[color]
      .. "). Search the sticker sheets pile beside it for more, drag sheets back onto it to remove them. "
      .. "Each game uses 3 of them at random.")
  end
end

-- Re-lays the seat's row (sorted by name) and records it as the sticker deck.
function layoutStickerRow(color)
  local _, row = stickerBuildObjects(color)
  table.sort(row, function(a, b) return a.getName() < b.getName() end)
  stickerDeck[color] = {}
  for n, o in ipairs(row) do
    table.insert(stickerDeck[color], cardInfo(o).sheet)
    local u, d = stickerRowSpot(color, n, #row)
    o.setRotation({ x = 0, y = seatYaw(color), z = 0 })
    settleAt(o, seatPoint(color, u, d, L.feltY + 0.4 + n * 0.02))
  end
end

function layoutStickerRows()
  for _, c in ipairs(PLAY) do layoutStickerRow(c) end
end

-- onObjectDrop while deck building: a sticker sheet re-lays the rows.
function stickerSheetDropped(color, obj)
  if not isStickerSheet(obj) then return false end
  Wait.frames(layoutStickerRows, 3)
  return true
end

-- Runs fn once obj is let go and at rest (or gone), checking every 0.25 s for up to 30 s.
function whenSettled(obj, fn, tries)
  tries = tries or 120
  if obj == nil then return fn() end
  if tries > 0 and (obj.held_by_color ~= nil or obj.resting == false) then
    Wait.time(function() whenSettled(obj, fn, tries - 1) end, 0.25)
    return
  end
  fn()
end

-- onObjectLeaveContainer while deck building: a sheet dragged out of the pile's Search window
-- never fires onObjectDrop (seen in TTS 2026-11-29), so re-lay the rows once it has landed.
function stickerSheetLeft(container, obj)
  if building and isStickerSheet(obj) then whenSettled(obj, layoutStickerRows) end
end

-- tryObjectEnterContainer: a sticker sheet merges only into a sticker pile while deck building.
function stickerMayEnter(container, obj)
  if not building then return true end
  local name = container.getName()
  return name:find(" sticker sheets$") ~= nil
end

-- readyUp: the row becomes the seat's sticker deck; the pile and row leave the table.
function collectStickerDeck(color)
  if not setHasStickers() or SIDEBOARD_D < UNTAP_D_MAX then return end
  local pile, row = stickerBuildObjects(color)
  if pile or #row > 0 then
    stickerDeck[color] = {}
    table.sort(row, function(a, b) return a.getName() < b.getName() end)
    for _, o in ipairs(row) do
      table.insert(stickerDeck[color], cardInfo(o).sheet)
      o.destruct()
    end
    if pile then pile.destruct() end
  end
end

-- placeStickerSheets: this game's sheets, 3 at random from the sticker deck (or all of a smaller one).
function chooseGameSheets(color)
  local names = stickerDeck[color]
  if names == nil then return end -- (no deck building yet: the sheets opened in the draft)
  local pool, chosen = {}, {}
  for _, name in ipairs(names) do table.insert(pool, name) end
  while #chosen < 3 and #pool > 0 do
    table.insert(chosen, table.remove(pool, math.random(1, #pool)))
  end
  stickerSheets[color] = {}
  for _, name in ipairs(chosen) do
    local i = stickerIndex(name)
    if i then table.insert(stickerSheets[color], i) end
  end
  if #names > 3 then
    broadcastToAll(color .. "'s sticker sheets this game (3 at random from " .. #names .. "): "
      .. table.concat(chosen, ", ") .. ".", { 0.6, 0.85, 1 })
  end
end

-- ---------------------------------------------------------------- state

function unState()
  return { sheets = stickerSheets, objs = stickerObjs, stuck = stuck, extra = extraDecks, crank = crank,
           strips = sprocketStrips, deck = stickerDeck, peeled = peeled }
end

function restoreUnState(s)
  s = s or {}
  stickerSheets = s.sheets or {}
  stickerObjs = s.objs or {}
  stuck = s.stuck or {}
  extraDecks = s.extra or {}
  crank = s.crank or {}
  sprocketStrips = s.strips or {}
  stickerDeck = s.deck or {}
  peeled = s.peeled or {}
  if next(sprocketStrips) then
    Wait.frames(function() -- after a reload the strips' CRANK! buttons are gone (buttons are not saved)
      for color in pairs(sprocketStrips) do refreshCrank(color) end
    end, 20)
  end
end
