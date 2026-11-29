-- Table adapter: wires DraftCore to Tabletop Simulator objects and UI.
-- The builder concatenates draft_core.lua + this file into the save's Global script.
--
-- Each player's half of the table, from the middle outward:
--   middle strip  : cube deck (z = 0); a pack's leftover cards vanish
--   pack row      : the current pack, 5 large cards side by side, with Draft buttons
--   pick grid     : the player's picks, 12 x 4 smaller cards
-- Privacy is per card: the pack is hidden from the opponent (they see card
-- backs), picks are invisible to everyone but their owner.
-- The four-player save (SEATS_JSON lists four seats) runs the queue draft
-- instead (queue_draft.lua) on a table split into quarters; see § four players.
-- The eight-player save sits at the same table and adds four CPU seats to the
-- pod (SEATS_JSON draft.order); see § CPU seats.

-- Seats from the SEATS_JSON header (seats.py): color, side (-1 = the -z edge,
-- looking toward +z) and x (centre of the seat's part of the table), in
-- passing order. Without the header: the 1v1 table.
SEATS = { hand = 20, mat_w = 44, seats = { { color = "White", side = -1, x = 0 }, { color = "Red", side = 1, x = 0 } } }
if SEATS_JSON then
  local ok, s = pcall(function() return JSON.decode(SEATS_JSON) end)
  if ok and type(s) == "table" and s.seats then SEATS = s end
end
COLORS, SEAT_X, SEAT_SIDE = {}, {}, {}
for i, seat in ipairs(SEATS.seats) do
  COLORS[i] = seat.color
  SEAT_X[seat.color] = seat.x
  SEAT_SIDE[seat.color] = seat.side
end
PLAYERS = #COLORS
SEAT_HALF_W = 1000     -- half the width of a seat's part of the table (1v1: the whole side)
if PLAYERS > 2 then SEAT_HALF_W = math.abs(SEAT_X[COLORS[1]]) end
SEAT_NAMES = table.concat(COLORS, ", ", 1, PLAYERS - 1) .. " or " .. COLORS[PLAYERS]

-- Draft format (SEATS_JSON draft, the eight-player save): every seat in passing
-- order, CPU seats included (they have no place at the table), pack size, picks
-- per turn, rounds in step, and how bots pick. Without it: the seats themselves.
-- The header's order is the pod with every seat taken; Start Draft rebuilds it
-- from the players who sat down (setPod), so an empty seat sits out.
DRAFT = SEATS.draft or {}
DRAFT_ORDER = nil      -- the draft's seats in passing order (setPod)
CPU_SEATS = nil        -- the ones drafted by CPUs (no place at the table)
PLAY = nil             -- the table seats in the draft and the games after it
function setPod(order)
  DRAFT_ORDER, CPU_SEATS, PLAY = order, {}, {}
  for _, c in ipairs(order) do
    if SEAT_X[c] == nil then table.insert(CPU_SEATS, c) else table.insert(PLAY, c) end
  end
end
setPod(DRAFT.order or COLORS)
function isCpuSeat(color) return SEAT_X[color] == nil end

CUBE_GUID = "c00001"   -- the cube deck (spawned at Start Draft; a deck whose GUID is taken gets a new one)
HAND_GUIDS = { White = "a00001", Red = "a00002", Green = "a00003", Blue = "a00004" }

-- Every seat color, so a card can be hidden from all but its owner.
ALL_COLORS = { "White", "Brown", "Red", "Orange", "Yellow", "Green", "Teal", "Blue",
               "Purple", "Pink", "Grey", "Black" }

PACK_SCALE = 1.5     -- pack cards are drawn larger than normal
PACK_GAP = 0.5       -- space between pack cards
PACK_ROW_Z = 5.2     -- distance of the pack row's centre from the middle line
PACK_COLS = 5        -- cards per pack row (a bigger pack wraps onto further rows)...
PACK_ROW_STEP = 5    -- ...this far apart
PICK_SCALE = 0.65
PICK_COLS = 12
PICK_ROWS = 4
PICK_GRID_Z = 9.8    -- distance of the first pick row's centre from the middle line
HAND_Z = SEATS.hand  -- hand zones (unused during the draft) sit past the pick grid
BOT_DELAY = 1.0
CAMERA_PITCH = 60
CAMERA_DISTANCE = 23
DRAFT_CAMERA_Z = PACK_ROW_Z + 1

local draft = nil       -- DraftCore instance
local cube = nil        -- the face-down cube deck
local cubeGuid = CUBE_GUID -- its GUID (changes when players switch cubes)
local cubeKey = nil     -- which entry of CUBES is on the table
CUBES = {}              -- { { key = ..., name = ..., count = ... }, ... } from CUBES_JSON
local L = nil           -- measured sizes
local bots = {}         -- color -> true for seats drafted by a bot: empty at Start Draft (1v1, 4P) or CPU (8P)
local botColors = {}    -- color -> colors a CPU drafter follows (BotDrafter), e.g. "UR"
local building = false  -- deck editor mode (after the draft)
local deckCounts = {}   -- color -> { main, side, lands }
local ready = {}        -- color -> true once their library and sideboard are gathered
local piles = {}        -- color -> { library = guid, sideboard = guid }
local playing = false   -- board set up for the game
local firstPlayer = nil
local booster = nil      -- { color = opener, cards = { guid, ... } } while Booster Tutor's pack is open
local owned = {}         -- color -> { main = { guid, ... }, side = { guid, ... }, mainIds, sideIds, mainNames,
                         -- sideNames (alongside) } as of their last Ready
local tutored = {}       -- guids of cards taken with Booster Tutor this game (they leave after it)
local gameNumber = 1
local mats = {}          -- color -> { name = ..., guid = ... } for each seat's chosen playmat
local boards = {}        -- color -> guid of the seat's zone board (from Ready until Next game)
local looks = {}         -- color -> { mode = "scry"/"surveil", cards = { guid, ... } } while looking at the top
local mulligans = {}     -- color -> mulligans taken this game
local bottomOwed = {}    -- color -> cards still to put on the bottom after a mulligan
local mulliganArmed = {} -- color -> true for MULLIGAN_CONFIRM seconds after a first click on Mulligan
ZONES = nil              -- zone board layout from ZONES_JSON (nil: no board, default pile spots)

-- ---------------------------------------------------------------- helpers

local function say(color, msg)
  if Player[color] and Player[color].seated then
    broadcastToColor(msg, color, { 1, 0.6, 0.4 })
  else
    printToAll("[" .. color .. "] " .. msg, { 1, 0.6, 0.4 })
  end
end

-- Yaw that makes a face-up card read upright for a seat.
local function seatYaw(color)
  local t = Player[color].getHandTransform()
  if t and t.rotation then return (t.rotation.y + 180) % 360 end
  if sideSign(color) < 0 then return 180 end
  return 0
end

function sideSign(color)
  return SEAT_SIDE[color] or 1
end

-- Owner-relative coordinates: u across the seat's part of the table (positive =
-- the owner's right), d away from the middle line toward the owner's hand.
function ownerU(color, x) return (x - SEAT_X[color]) * -sideSign(color) end
function worldX(color, u) return SEAT_X[color] + u * -sideSign(color) end

function seatPoint(color, u, d, y)
  return { x = worldX(color, u), y = y, z = sideSign(color) * d }
end

-- The seat whose part of the table holds point p (nil in the middle strip).
function seatAt(p)
  for _, color in ipairs(COLORS) do
    if p.z * sideSign(color) > 1 and math.abs(ownerU(color, p.x)) <= SEAT_HALF_W then return color end
  end
  return nil
end

local function inList(list, value)
  for _, v in ipairs(list) do
    if v == value then return true end
  end
  return false
end

local function othersThan(owner)
  local others = {}
  for _, c in ipairs(ALL_COLORS) do
    if c ~= owner then table.insert(others, c) end
  end
  return others
end

local function boundsSize(obj)
  if obj == nil then return nil end
  local ok, b = pcall(function() return obj.getBounds() end)
  if ok and b and b.size then return b.size end
  return nil
end

-- ---------------------------------------------------------------- layout

FELT_Y = 0.96          -- felt height of Table_RPG and Table_Custom (both verified in TTS)

-- Measures the card size from the cube deck. The felt height is the verified
-- constant: measured from the deck it was wrong whenever the deck had not
-- settled (a fresh save's cube started half inside the table; a switched-in
-- cube was still dropping, and the playmat then covered the cards).
function computeLayout()
  local w, h = 2.2, 3.06
  local size = boundsSize(cube)
  if size and size.x > 0.5 and size.z > 0.5 then w, h = size.x, size.z end
  local thick = (size and size.y > 0.1) and size.y or 2.1
  L = { w = w, h = h, tableY = FELT_Y + thick / 2, feltY = FELT_Y }
end

-- Moves the (unused) hand zones past the table edges.
function placeZones()
  for _, color in ipairs(COLORS) do
    local hand = getObjectFromGUID(HAND_GUIDS[color])
    if hand then
      local p = hand.getPosition()
      hand.setPosition({ x = SEAT_X[color], y = p.y, z = sideSign(color) * HAND_Z })
    end
  end
end

-- Pack card i of n, centred left-to-right on the player's pack row (PACK_COLS
-- to a row; a bigger pack continues on the rows behind, each centred).
function packPosition(color, i, n)
  local row = math.floor((i - 1) / PACK_COLS)
  local col = (i - 1) % PACK_COLS
  local inRow = math.min(PACK_COLS, n - row * PACK_COLS)
  local step = L.w * PACK_SCALE + PACK_GAP
  return seatPoint(color, (col - (inRow - 1) / 2) * step, PACK_ROW_Z + row * PACK_ROW_STEP, L.feltY + 0.25)
end

function slotPosition(color, slot)
  local i = slot - 1
  local col = i % PICK_COLS
  local row = math.floor(i / PICK_COLS)
  local dx = L.w * PICK_SCALE * 1.05
  local dz = L.h * PICK_SCALE * 1.05
  return seatPoint(color, (col - (PICK_COLS - 1) / 2) * dx, PICK_GRID_Z + row * dz, L.feltY + 0.25)
end

-- ---------------------------------------------------------------- debug

local function fmt(v)
  if v == nil then return "nil" end
  return string.format("(%.1f, %.1f, %.1f)", v.x, v.y, v.z)
end

-- Chat "!draftdebug": prints the numbers needed to diagnose layout problems.
function printDebug()
  local ok, tbl = pcall(function() return Tables.getTableObject() end)
  local tsize = ok and boundsSize(tbl) or nil
  printToAll("table=" .. tostring(ok and tbl ~= nil) .. " size=" .. fmt(tsize), { 0.8, 0.8, 0.8 })
  if L then
    printToAll(string.format("card=%.2fx%.2f tableY=%.2f feltY=%.2f", L.w, L.h, L.tableY, L.feltY),
      { 0.8, 0.8, 0.8 })
  end
  for _, color in ipairs(COLORS) do
    local o = getObjectFromGUID(HAND_GUIDS[color])
    if o then
      printToAll(color .. " hand: pos=" .. fmt(o.getPosition()), { 0.8, 0.8, 0.8 })
    else
      printToAll(color .. " hand: MISSING (" .. HAND_GUIDS[color] .. ")", { 1, 0.4, 0.4 })
    end
  end
end

-- Testing aid: make up to n random picks for human seats (bots keep picking on their own).
function autoPick(n)
  if n <= 0 or draft == nil or not draft.started or draft.finished then return end
  for _, picker in ipairs(draft:pickers()) do
    local cards = draft:currentPack(picker)
    if n > 0 and not bots[picker] and draft:canPick(picker) and cards and #cards > 0 then
      local actions = draft:pick(picker, cards[math.random(1, #cards)])
      if actions then
        runActions(actions)
        n = n - 1
      end
    end
  end
  Wait.time(function() autoPick(n) end, 0.4)
end

function onChat(message, player)
  if message == "!draftdebug" then
    printDebug()
    return false
  end
  if message == "!hide" then
    rehideAll()
    broadcastToAll("Private cards re-hidden.", { 0.6, 0.85, 1 })
    return false
  end
  local t = message:match("^!gametest%s*(%d*)$")
  if t then
    gameTest(tonumber(t) or 3)
    return false
  end
  local n = message:match("^!draftauto%s*(%d*)$")
  if n then
    autoPick(tonumber(n) or 48)
    return false
  end
end

-- ---------------------------------------------------------------- UI

function updateUI()
  local text = "Loading..."
  if draft then text = draft:status() end
  if building then text = "Deck building: your deck is on your left, your sideboard on your right." end
  if building and gameNumber > 1 then
    text = "Sideboarding for game " .. gameNumber .. ": your deck is on your left, your sideboard on your right."
  end
  if playing then text = "Game on! " .. (firstPlayer or "?") .. " goes first. Good luck!" end
  if cubeName(cubeKey) and draft and not draft.started then text = text .. "   " .. cubeLabel(cubeKey) end
  UI.setValue("statusText", text)
  updateCubeButtons()
  -- Once the game starts the bar would only sit over the opponent's side;
  -- who goes first is announced in a broadcast (and the chat log) instead.
  UI.setAttribute("statusPanel", "active", playing and "false" or "true")
  UI.setAttribute("nextGameButton", "active", playing and "true" or "false")
  local started = draft and draft.started
  UI.setAttribute("startButton", "active", started and "false" or "true")
  for _, color in ipairs(PLAY) do
    UI.setAttribute("deck_" .. color, "active", building and "true" or "false")
    UI.setAttribute("ready_" .. color, "active", (building and not ready[color]) and "true" or "false")
    local c = deckCounts[color]
    if ready[color] then
      UI.setValue("deckText_" .. color, "Ready! Waiting for your opponent...")
    elseif c then
      UI.setValue("deckText_" .. color, "Deck " .. c.main .. "  (" .. (c.main - c.lands) .. " spells + "
        .. c.lands .. " lands)      Sideboard " .. c.side)
    end
    for _, name in ipairs(BASIC_ORDER) do
      local n = c and c.basics and c.basics[name] or 0
      UI.setValue("land_" .. color .. "_" .. name, name .. "  " .. n)
    end
  end
end

-- ---------------------------------------------------------------- pack cards

local pickable = {}  -- guid -> true for cards carrying a Draft button (not saved: reapplied on load)
local laidOut = {}   -- color -> draft:turnKey(color) of the pack last laid out at that seat

-- Draft button under each pack card, plus a right-click menu entry. The button
-- keeps the same size on the table whatever the pack's scale (1.5 in the 1v1 save).
local function makePickable(card)
  local k = 1.5 / PACK_SCALE
  card.clearButtons()
  card.createButton({
    click_function = "onDraftButton",
    function_owner = Global,
    label = "Draft",
    position = { x = 0, y = 0.3, z = (L.h * PACK_SCALE / 2 + 0.33) / PACK_SCALE },
    width = 600 * k, height = 220 * k, font_size = 150 * k,
    color = { 0.72, 0.53, 0.04 }, font_color = { 1, 1, 1 },
    tooltip = "Draft this card",
  })
  card.clearContextMenu()
  card.addContextMenuItem("Draft this card", function(playerColor)
    tryPick(playerColor, card)
  end)
  pickable[card.getGUID()] = true
end

local function makeUnpickable(card)
  card.clearButtons()
  card.clearContextMenu()
  pickable[card.getGUID()] = nil
end

function onDraftButton(card, playerColor)
  tryPick(playerColor, card)
end

-- Queued pack q (1 = next up), stacked face-down to the owner's right of the pack.
QUEUE_U = 13           -- first stack's owner-relative x...
QUEUE_STEP = 2.9       -- ...the next ones further right
QUEUE_COLS = 3         -- stacks per row (rows follow the pack rows); more packs pile on the last stack
QUEUE_SCALE = 1.0
function queuePosition(color, q, k)
  local slots = QUEUE_COLS * 2
  local extra = math.max(0, q - slots)
  q = math.min(q, slots)
  local col = (q - 1) % QUEUE_COLS
  local row = math.floor((q - 1) / QUEUE_COLS)
  return seatPoint(color, QUEUE_U + col * QUEUE_STEP, PACK_ROW_Z + row * PACK_ROW_STEP,
    L.feltY + 0.2 + (k + extra * 16) * 0.03)
end

-- Places a locked pack card, then sets the same transform again a moment later.
-- Seen in TTS (8P, a guest's own pack): locked cards a script turned over
-- (queued face-down -> face-up, or back) sometimes stayed tilted on the guest's
-- screen, leaning like dominoes, while the host saw them flat. The card is first
-- placed SETTLE_LIFT above its spot, so the second placement is a real change
-- TTS sends to every client; skipped if the card has moved (or gone) since.
SETTLE_LIFT = 0.02
SETTLE_DELAY = 0.6
local function placeLocked(card, pos, rot)
  card.setRotation(rot)
  card.setPosition({ x = pos.x, y = pos.y + SETTLE_LIFT, z = pos.z })
  Wait.time(function()
    if card == nil or not card.getLock() then return end
    local p = card.getPosition()
    if math.abs(p.x - pos.x) > 0.01 or math.abs(p.z - pos.z) > 0.01
        or math.abs(p.y - (pos.y + SETTLE_LIFT)) > 0.005 then return end
    card.setRotation(rot)
    card.setPosition(pos)
  end, SETTLE_DELAY)
end

-- Lays a seat's packs out: the pack it is picking from on its pack rows
-- (face-up, large, locked, with Draft buttons, hidden from everyone else: they
-- see card backs) and any packs queued behind it as face-down stacks. The
-- current pack is laid out once per turn (force: again), so the cards left
-- after a first pick stay where they are.
function layoutPack(color, force)
  if draft == nil or not draft.started or draft.finished or L == nil then return end
  if isCpuSeat(color) then return stashPacks(color) end
  local cards = draft:currentPack(color)
  local key = draft:turnKey(color)
  if cards and (force or laidOut[color] ~= key) then
    laidOut[color] = key
    local n = #cards
    for i, id in ipairs(cards) do
      local card = getObjectFromGUID(id)
      if card then
        card.setHiddenFrom(othersThan(color))
        card.setInvisibleTo({})
        card.setLock(true)
        card.setScale({ x = PACK_SCALE, y = 1, z = PACK_SCALE })
        placeLocked(card, packPosition(color, i, n), { x = 0, y = seatYaw(color), z = 0 })
        if not pickable[id] then makePickable(card) end
      end
    end
  end
  for q, pack in ipairs(draft:queuedPacks(color)) do
    for k, id in ipairs(pack.cards) do
      local card = getObjectFromGUID(id)
      if card then
        if pickable[id] then makeUnpickable(card) end
        card.setHiddenFrom(othersThan(color))
        card.setInvisibleTo({})
        card.setLock(true)
        card.setScale({ x = QUEUE_SCALE, y = 1, z = QUEUE_SCALE })
        placeLocked(card, queuePosition(color, q, k), { x = 0, y = seatYaw(color), z = 180 })
      end
    end
  end
end

function layoutPacks(force)
  for _, color in ipairs(DRAFT_ORDER) do layoutPack(color, force) end
end

-- Deals a pack: count cards from the cube, or (a Magic set) a play booster of
-- copies spawned from the set's card JSON (see § cubes, setCards, cardCopyJson).
local function dealTo(color, count, packId)
  local set = boosterSet() and setCards() or nil
  local opened = set and Booster.open(set.pools, math.random, boosterSet().kind, boosterSet().slots) or nil
  if set then gainStickerSheet(color, set.pools) end -- (Unfinity: each pack opened holds a sticker sheet)
  for i = 1, count do
    local at = isCpuSeat(color) and stashPosition(color, i) or seatPoint(color, 0, PACK_ROW_Z, L.tableY + 2 + i * 0.2)
    local rotation = { x = 0, y = isCpuSeat(color) and 0 or seatYaw(color), z = 180 }
    local card
    if set then
      local json = opened[i] and cardCopyJson(cubeKey, opened[i])
      if json then card = spawnObjectJSON({ json = json, position = at, rotation = rotation }) end
    else
      card = cube.takeObject({ position = at, rotation = rotation, smooth = false })
    end
    if card then
      if isCpuSeat(color) then card.setInvisibleTo(ALL_COLORS) else card.setHiddenFrom(othersThan(color)) end
      draft:addToPack(card.getGUID(), packId)
    end
  end
end

local function placePick(color, id, slot)
  local card = getObjectFromGUID(id)
  if card == nil then return end
  if isCpuSeat(color) then
    card.destruct() -- a CPU's picks leave the game: nobody plays its deck
    return
  end
  makeUnpickable(card)
  card.setInvisibleTo(othersThan(color)) -- before it moves, so it is never seen
  card.setHiddenFrom({})
  card.setLock(false)
  card.setScale({ x = PICK_SCALE, y = 1, z = PICK_SCALE })
  card.setRotation({ x = 0, y = seatYaw(color), z = 0 })
  card.setPosition(slotPosition(color, slot)) -- left unlocked: picks are yours to move
end

-- A pack's leftover cards leave the game: nobody drafts them and they never come back.
local function discardCards(ids)
  for _, id in ipairs(ids) do
    local card = getObjectFromGUID(id)
    if card then card.destruct() end
  end
end

-- ---------------------------------------------------------------- flow

function runActions(actions)
  local touched = {} -- seats whose packs changed: they are laid out again
  for _, a in ipairs(actions) do
    if a.type == "deal" then
      dealTo(a.to, a.count, a.pack)
      touched[a.to] = true
    elseif a.type == "pick" then
      placePick(a.color, a.card, a.slot)
      if a.turnOver then touched[a.color] = true end
    elseif a.type == "pass" then
      -- No work of its own: layoutPack moves the pack to its new holder.
      touched[a.from] = true
      touched[a.to] = true
    elseif a.type == "discard" then
      discardCards(a.cards)
    elseif a.type == "finished" then
      broadcastToAll("Draft complete! Build your deck: drag cards between your deck (left) and sideboard (right).",
        { 0.5, 1, 0.5 })
      startDeckBuilding(true)
    end
  end
  for _, color in ipairs(DRAFT_ORDER) do
    if touched[color] then layoutPack(color) end
  end
  updateUI()
  promptPicker()
end

-- Schedules a pick for every bot that has one to make. (Human pickers see
-- their pack laid out in front of them, with a Draft button under each card.)
function promptPicker()
  if draft == nil then return end
  for _, color in ipairs(draft:pickers()) do
    if bots[color] then scheduleBotPick(color) end
  end
end

local botWaiting = {} -- color -> true while a bot's pick is scheduled

-- Bot: takes a card from its pack after a short pause: at random, or (the
-- eight-player save, DRAFT.bots = "colors") as a CPU drafter (botPick).
function scheduleBotPick(color)
  if botWaiting[color] then return end
  botWaiting[color] = true
  Wait.time(function()
    botWaiting[color] = nil
    if draft == nil or not draft:canPick(color) then return end
    local cards = draft:currentPack(color)
    local id
    if DRAFT.bots == "colors" then
      id = botPick(color, cards)
    else
      id = cards[BotDrafter.mustTake(cardNames(cards)) or math.random(1, #cards)]
    end
    local actions = draft:pick(color, id)
    if actions then runActions(actions) end
  end, BOT_DELAY)
end

-- ---------------------------------------------------------------- CPU seats
-- The eight-player save's pod (DRAFT_ORDER, built at Start Draft by setPod):
-- the players who sat down, spread evenly round eight places, and a CPU seat in
-- every other place (four players: White, CPU 1, Red, CPU 2, Green, CPU 3, Blue,
-- CPU 4; two: three CPUs between them each way). An empty table seat sits out:
-- no deck, no game. CPU seats have no place at the table and no player:
-- their packs wait in a locked pile high above the middle of the table,
-- invisible to everyone, and each card a CPU drafts is destroyed. They pick
-- with BotDrafter: two random cards, then the colors of those picks (but never
-- passing the Power Nine, Sol Ring or Mana Crypt); in a Magic set ranked from
-- 17lands, the best card by the stack rank, weighed by those colors.
STASH_HEIGHT = 25      -- the CPU packs' pile floats this high above the felt (locked, invisible)

function stashPosition(color, k)
  local i = 0
  for n, c in ipairs(CPU_SEATS) do
    if c == color then i = n end
  end
  return { x = (i - (#CPU_SEATS + 1) / 2) * 3, y = (L and L.feltY or FELT_Y) + STASH_HEIGHT + k * 0.03, z = 0 }
end

-- Puts every card a CPU seat holds (current pack and queue) in its pile, out of everyone's sight.
function stashPacks(color)
  local k = 0
  local function stash(id)
    local card = getObjectFromGUID(id)
    if card == nil then return end
    k = k + 1
    if pickable[id] then makeUnpickable(card) end -- a pack passed on from a player
    card.setInvisibleTo(ALL_COLORS)
    card.setLock(true)
    card.setRotation({ x = 0, y = 0, z = 180 })
    card.setPosition(stashPosition(color, k))
  end
  for _, id in ipairs(draft:currentPack(color) or {}) do stash(id) end
  for _, pack in ipairs(draft:queuedPacks(color)) do
    for _, id in ipairs(pack.cards) do stash(id) end
  end
end

-- The names of cards (guids), in order ("" for a card not found).
function cardNames(cards)
  local names = {}
  for i, id in ipairs(cards) do
    local card = getObjectFromGUID(id)
    names[i] = card and card.getName() or ""
  end
  return names
end

-- The card a CPU drafter takes from cards (guids): the Power Nine, Sol Ring or
-- Mana Crypt whenever the pack has one, else BotDrafter's choice; updates the
-- colors it follows.
function botPick(color, cards)
  local colors, picks, ranked = {}, {}, false
  for i, id in ipairs(cards) do
    local info = cardInfo(getObjectFromGUID(id))
    colors[i] = info.colors or ""
    picks[i] = type(info.pick) == "number" and info.pick or false -- a set's 17lands stack rank
    ranked = ranked or picks[i] ~= false
  end
  local n = draft:pickCount(color) + 1
  local i = BotDrafter.mustTake(cardNames(cards))
    or BotDrafter.choose(botColors[color] or "", n, colors, function(m) return math.random(1, m) end,
      ranked and picks or nil)
  botColors[color] = BotDrafter.colorsAfter(botColors[color] or "", n, colors[i])
  return cards[i]
end

function tryPick(color, card)
  if draft == nil or card == nil then return end
  local actions, err = draft:pick(color, card.getGUID())
  if not actions then
    say(color, err)
    return
  end
  runActions(actions)
end

-- Looks down at the seat's pack row, so the pack sits mid-screen with the
-- pick grid below it and the cube and opponent beyond.
function frameCamera(color)
  if L == nil or not inList(COLORS, color) or not Player[color].seated then return end
  local t = Player[color].getHandTransform()
  -- While deck building, pull back to show both the deck and sideboard columns.
  local z, distance = DRAFT_CAMERA_Z, CAMERA_DISTANCE
  if building then z, distance = DECK_TOP_Z + 6, BUILD_CAMERA_DISTANCE end
  if playing then
    -- Just in front of the hand zone (so only TTS's own hand display shows),
    -- looking across your battlefield toward your opponent's.
    z = PLAY_CAMERA_Z
    distance = (HAND_Z - 2.5 - PLAY_CAMERA_Z) / math.cos(math.rad(CAMERA_PITCH))
  end
  Player[color].lookAt({
    position = seatPoint(color, 0, z, L.feltY),
    pitch = CAMERA_PITCH,
    yaw = t and t.rotation and t.rotation.y or 0,
    distance = distance,
  })
end

-- ---------------------------------------------------------------- deck editor
-- After the draft each player's picks are laid out in columns by mana value
-- (0 .. 7+, then lands). The deck sits in the middle of the table; the
-- sideboard is a smaller area to the owner's right. Dropping a card re-sorts
-- that player's side. Basic lands are added and removed with the land buttons
-- in the bottom panel; a basic dropped in the sideboard is removed.

DECK_SCALE = 0.8
DECK_COLS = 9          -- mana value 0..7+, then a lands column
DECK_COL_STEP = 1.95
DECK_CASCADE = 0.55    -- how much of each card shows above the next one
DECK_LAYER = 0.06      -- height step between cascaded cards (more than a card is thick)
DECK_TOP_Z = 3.6       -- first card's centre, measured from the middle line
SIDE_SPLIT_U = 9.4     -- owner-relative x: left of this is the deck, right is the sideboard
-- Per-area column layout, in owner-relative x (negative = owner's left).
AREAS = {
  main = { u0 = -(DECK_COLS - 1) * DECK_COL_STEP / 2, step = DECK_COL_STEP, scale = DECK_SCALE, cascade = DECK_CASCADE },
  side = { u0 = 10.8, step = 1.55, scale = 0.65, cascade = 0.45 },
}
BASIC_ORDER = { "Plains", "Island", "Swamp", "Mountain", "Forest" }
BUILD_CAMERA_DISTANCE = 38

function cardInfo(obj)
  if obj == nil then return {} end
  local ok, t = pcall(function() return JSON.decode(obj.getGMNotes()) end)
  if ok and type(t) == "table" then return t end
  return {}
end

-- A drafted card or basic land (not the cube deck).
function isDeckCard(obj)
  return obj ~= nil and obj.type == "Card" and cardInfo(obj).id ~= nil
end

local function areaOf(color, obj)
  if ownerU(color, obj.getPosition().x) < SIDE_SPLIT_U then return "main" end
  return "side"
end

-- Re-sorts everything on a player's side into deck and sideboard columns.
-- forceMain puts every card in the deck (used when the draft ends).
function layoutDeck(color, forceMain)
  if L == nil or ready[color] then return end
  local sign = sideSign(color)
  local cols = { main = {}, side = {} }
  for _, area in ipairs({ "main", "side" }) do
    for c = 0, DECK_COLS - 1 do cols[area][c] = {} end
  end
  local counts = { main = 0, side = 0, lands = 0, basics = {} }
  for _, o in ipairs(getObjects()) do
    if isDeckCard(o) and seatAt(o.getPosition()) == color then
      local info = cardInfo(o)
      local area = "side"
      if forceMain or areaOf(color, o) == "main" then area = "main" end
      if info.basic and area == "side" then
        o.destruct()
      else
        local col = math.min(math.floor(info.cmc or 0), DECK_COLS - 2)
        if info.land then col = DECK_COLS - 1 end
        table.insert(cols[area][col], o)
        counts[area] = counts[area] + 1
        if area == "main" and info.land then counts.lands = counts.lands + 1 end
        if area == "main" and info.basic then
          counts.basics[o.getName()] = (counts.basics[o.getName()] or 0) + 1
        end
      end
    end
  end
  for area, byCol in pairs(cols) do
    local a = AREAS[area]
    for c = 0, DECK_COLS - 1 do
      local list = byCol[c]
      table.sort(list, function(x, y) return x.getName() < y.getName() end)
      for k, o in ipairs(list) do
        o.setInvisibleTo(othersThan(color))
        o.setHiddenFrom({})
        makeUnpickable(o)
        -- Gravity off: a cascaded card would otherwise rest half on the card
        -- before it and half on the felt, tilting or sliding underneath it.
        -- Each card floats flat, a step above the one before, and stays draggable.
        o.setLock(false)
        o.use_gravity = false
        -- Not sticky: lifting a card must not carry the cards cascaded on top of it.
        o.sticky = false
        o.setScale({ x = a.scale, y = 1, z = a.scale })
        o.setRotation({ x = 0, y = seatYaw(color), z = 0 })
        o.setPosition({
          x = worldX(color, a.u0 + c * a.step),
          y = L.feltY + MAT_THICKNESS + 0.05 + k * DECK_LAYER, -- floating just above a playmat
          z = sign * (DECK_TOP_Z + (k - 1) * a.cascade),
        })
        o.setVelocity({ x = 0, y = 0, z = 0 })
        o.setAngularVelocity({ x = 0, y = 0, z = 0 })
      end
    end
  end
  deckCounts[color] = counts
  updateUI()
end

local function basicLandData(name)
  for _, land in ipairs(BASIC_LANDS) do
    if land.Nickname == name then return land end
  end
  return nil
end

-- Adds one basic land straight into the player's Lands column.
function addBasic(color, name)
  local land = basicLandData(name)
  if land == nil or not building or ready[color] or L == nil then return end
  local a = AREAS.main
  spawnObjectData({
    data = land,
    position = { x = worldX(color, a.u0 + (DECK_COLS - 1) * a.step), y = L.feltY + 2,
                 z = sideSign(color) * DECK_TOP_Z },
    rotation = { x = 0, y = seatYaw(color), z = 0 },
    callback_function = function() layoutDeck(color, false) end,
  })
end

-- Removes one basic land of that name from the player's deck.
function removeBasic(color, name)
  if not building or ready[color] then return end
  for _, o in ipairs(getObjects()) do
    if isDeckCard(o) and cardInfo(o).basic and o.getName() == name
        and seatAt(o.getPosition()) == color and areaOf(color, o) == "main" then
      o.destruct()
      Wait.frames(function() layoutDeck(color, false) end, 1)
      return
    end
  end
end

-- Land buttons in the bottom panel: left-click adds one, right-click removes one.
function onLandClicked(player, mouseButton, id)
  local color, name = id:match("^land_(%a+)_(%a+)$")
  if color == nil or player.color ~= color then return end
  if mouseButton == "-2" then removeBasic(color, name) else addBasic(color, name) end
end

-- forceMain: true when the draft has just ended (every pick starts in the
-- deck); false when resuming after a reload (keep the player's choices).
function startDeckBuilding(forceMain)
  building = true
  for _, color in ipairs(PLAY) do
    layoutDeck(color, forceMain)
    frameCamera(color)
  end
  startStickerBuilding() -- Unfinity: each seat's sticker deck row and sheets pile (unsets.lua)
  updateUI()
end

-- ---------------------------------------------------------------- ready & play

MIN_DECK = 40
LIBRARY_U = 14         -- owner-relative x of the library (owner's right)...
LIBRARY_D = 13         -- ...and its distance from the middle line (both from ZONES_JSON when present)
SIDEBOARD_U = 18.5
SIDEBOARD_D = 13
LIFE_U = -14           -- life counter on the owner's left
PILE_Z = 13
PLAY_CAMERA_Z = 5
CUBE_PARK_X = 28       -- in a game the cube waits at x = -CUBE_PARK_X on the middle line

-- The cards a player currently has in their deck (left) and sideboard (right).
function sideCards(color)
  local main, side = {}, {}
  for _, o in ipairs(getObjects()) do
    if isDeckCard(o) and seatAt(o.getPosition()) == color then
      if areaOf(color, o) == "main" then table.insert(main, o) else table.insert(side, o) end
    end
  end
  return main, side
end

-- Stacks cards face-down at a spot on the owner's side and groups them into one
-- pile; the sideboard stays invisible to the opponent, the library shows its backs.
local function gatherPile(color, cards, u, d, kind)
  local sign = sideSign(color)
  local pos = { x = worldX(color, u), y = L.feltY + 0.5, z = sign * d }
  piles[color] = piles[color] or {}
  for k, o in ipairs(cards) do
    makeUnpickable(o)
    o.use_gravity = true
    o.setScale({ x = 1, y = 1, z = 1 })
    o.setRotation({ x = 0, y = seatYaw(color), z = 180 })
    if kind == "sideboard" then o.setInvisibleTo(othersThan(color)) else o.setInvisibleTo({}) end
    o.setPosition({ x = pos.x, y = pos.y + k * 0.05, z = pos.z })
  end
  local guids = {}
  for _, o in ipairs(cards) do table.insert(guids, o.getGUID()) end
  Wait.time(function()
    -- In TTS the cards usually merge by themselves as they land on each other
    -- (the objects are gone by now); group whatever is still loose.
    local loose = {}
    for _, g in ipairs(guids) do
      local o = getObjectFromGUID(g)
      if o then table.insert(loose, o) end
    end
    if #loose >= 2 then group(loose) end
    settlePile(color, u, d, kind, #guids, PILE_TRIES)
  end, 0.6)
end

-- Names and records a pile once it has formed in its spot, found by position
-- (merging gives the pile a GUID we never saw, and 40+ cards can take a while):
-- the spot is checked until it holds one pile of every card.
PILE_TRIES = 40        -- checks, PILE_POLL seconds apart, before taking whatever is there
PILE_POLL = 0.25
function settlePile(color, u, d, kind, expected, tries)
  local pile = objectAt(color, u, d)
  local whole = pile ~= nil and ((pile.type == "Deck" and pile.getQuantity() == expected)
    or (expected == 1 and pile.type == "Card"))
  if not whole and tries > 0 then
    Wait.time(function() settlePile(color, u, d, kind, expected, tries - 1) end, PILE_POLL)
    return
  end
  if pile then
    pile.setName(color .. " " .. kind)
    if kind == "sideboard" then pile.setInvisibleTo(othersThan(color)) end
    piles[color][kind] = pile.getGUID()
  end
end

-- Starts the game once every library has formed (or the checks run out).
function startWhenPilesSettle(tries)
  for _, c in ipairs(PLAY) do
    if not (piles[c] and piles[c].library) and tries > 0 then
      Wait.time(function() startWhenPilesSettle(tries - 1) end, PILE_POLL)
      return
    end
  end
  startGame()
end

function readyUp(color)
  if not building or ready[color] or L == nil then return end
  layoutDeck(color, false)
  local main, side = sideCards(color)
  -- Attractions / Contraptions go in decks of their own and don't count toward the 40 (unsets.lua).
  local deck, extra = splitExtraDecks(color, main)
  if #deck < MIN_DECK and not bots[color] then
    local note = #deck < #main and " (not counting Attractions or Contraptions)" or ""
    say(color, "Your deck has " .. #deck .. " cards" .. note .. "; a limited deck needs at least " .. MIN_DECK .. ".")
    extraDecks[color] = nil
    return
  end
  ready[color] = true
  collectStickerDeck(color) -- Unfinity: the sticker deck row is read and cleared (unsets.lua)
  -- Who owns what, so Next game can bring every card back to the right player.
  -- mainIds / sideIds (card ids from GMNotes) and the names run alongside the GUID lists, so a
  -- card TTS gave a new GUID is still recognised and a lost one can be restored (recoverOwned).
  owned[color] = { main = {}, side = {}, mainIds = {}, sideIds = {}, mainNames = {}, sideNames = {} }
  for _, area in ipairs({ "main", "side" }) do
    for _, o in ipairs(area == "main" and main or side) do
      table.insert(owned[color][area], o.getGUID())
      table.insert(owned[color][area .. "Ids"], cardInfo(o).id or "")
      table.insert(owned[color][area .. "Names"], o.getName())
    end
  end
  placeBoard(color) -- before the library lands in its slot
  gatherPile(color, deck, LIBRARY_U, LIBRARY_D, "library")
  gatherExtraDecks(color, extra)
  if #side > 0 then gatherPile(color, side, SIDEBOARD_U, SIDEBOARD_D, "sideboard") end
  broadcastToAll(color .. " is ready to play.", { 0.6, 0.85, 1 })
  -- Bot seats ready up with whatever is in their deck.
  for _, c in ipairs(PLAY) do
    if bots[c] and not ready[c] then readyUp(c) end
  end
  updateUI()
  local all = true
  for _, c in ipairs(PLAY) do
    if not ready[c] then all = false end
  end
  if all then startWhenPilesSettle(PILE_TRIES + 8) end
end

function onReadyClicked(player)
  if not inList(PLAY, player.color) then return end
  readyUp(player.color)
end

-- Clears the middle of the table, shuffles both libraries, deals opening hands
-- and sets life counters.
function startGame()
  if playing then return end
  building = false
  playing = true
  for _, o in ipairs(getObjects()) do
    local note = o.getGMNotes()
    if note and note:find("^basic%-bag") then o.destruct() end
  end
  if cube then
    cube.setPosition({ x = -CUBE_PARK_X, y = L.tableY + 1, z = 0 })
    cube.setLock(true)
  end
  -- Whatever cards or piles are left in the middle strip (a discard pile from older saves).
  -- (Found by position, not GUID: merging cards into a pile can give it a new GUID.)
  local n = 0
  for _, o in ipairs(getObjects()) do
    if o ~= cube and (o.type == "Deck" or o.type == "Card") then
      local p = o.getPosition()
      if math.abs(p.z) < 2.5 and math.abs(p.x) < 12 then
        o.setPosition({ x = CUBE_PARK_X, y = L.tableY + 1 + n * 0.5, z = 0 })
        o.setLock(true)
        n = n + 1
      end
    end
  end
  firstPlayer = PLAY[math.random(1, #PLAY)]
  mulligans, bottomOwed = {}, {}
  for _, color in ipairs(PLAY) do
    local lib = findLibrary(color)
    if lib and lib.type == "Deck" then
      lib.shuffle()
      lib.deal(7, color)
    end
    local sign = sideSign(color)
    spawnObject({
      type = "Counter",
      position = { x = worldX(color, LIFE_U), y = L.feltY + 0.5, z = sign * PILE_Z },
      rotation = { x = 0, y = seatYaw(color), z = 0 },
      callback_function = function(counter)
        counter.Counter.setValue(20)
        counter.setName(color .. " life")
      end,
    })
    frameCamera(color)
  end
  placeStickerSheets() -- Unfinity: each player's sticker sheets and Tickets counter
  startContraptions() -- Unstable: CRANK! counters on sprocket 3
  for _, color in ipairs(PLAY) do
    for kind in pairs(extraDecks[color] or {}) do
      local pile = findExtraDeck(color, kind)
      if pile and pile.type == "Deck" then pile.shuffle() end
    end
  end
  broadcastToAll("Game on! " .. firstPlayer .. " goes first. Libraries are shuffled and you have drawn 7.",
    { 0.5, 1, 0.5 })
  addPlayMenus()
  updateUI()
end

-- ---------------------------------------------------------------- tokens
-- During the game, right-clicking a card that makes tokens offers
-- "Create <token>": the token appears beside that card (or, for a card in
-- hand, on your side of the table). Which cards make which tokens comes from
-- the TOKEN_MAKERS script header, keyed by the card id in GMNotes, and each
-- token's card from TOKEN_CARDS (a JSON string for spawnObjectJSON). Menus are
-- lost when a card goes into a deck or the game reloads, so they are re-added
-- whenever a card appears.

TOKEN_GAP = 0.3        -- space kept between a new token and the cards around it
TOKEN_HOME_U = -8      -- where tokens from a card in hand go (owner-relative)
TOKEN_HOME_Z = 8
TOKEN_Z_MIN = 1.8      -- a token lands on its owner's battlefield: this far from the middle line...
TOKEN_Z_MAX = 16       -- ...and no further (the hand zone starts beyond)
TOKEN_U_MAX = 29       -- and inside the table's edges (owner-relative x)
-- One of a kind: creating it again moves the existing card to you.
UNIQUE_TOKENS = { ["The Monarch"] = true, ["Day // Night"] = true }

-- Token labels this card makes, or nil.
function tokensFor(obj)
  if obj == nil or obj.type ~= "Card" then return nil end
  local id = cardInfo(obj).id
  if id == nil then return nil end
  return TOKEN_MAKERS and TOKEN_MAKERS[id]
end

-- Adds a card's game-time menu: "Create <token>" for each token it makes,
-- "Open a booster" on Booster Tutor and, on every drafted card, "Put on bottom
-- of library" (mulligans, tuck effects). Calling it again replaces them.
function addPlayMenu(obj)
  if obj == nil or inBooster(obj) or inLook(obj) then return end
  if obj.type ~= "Card" and cardInfo(obj).peel == nil then return end -- (a peeled sticker is a token)
  local labels = tokensFor(obj)
  local tutor = obj.getName() == BOOSTER_TUTOR
  local drafted = isDeckCard(obj)
  local sticky = stickerable(obj) or (playing and (isStickerSheet(obj) or cardInfo(obj).peel ~= nil))
  if labels == nil and not tutor and not drafted and not sticky then return end
  obj.clearContextMenu()
  for _, label in ipairs(labels or {}) do
    obj.addContextMenuItem("Create " .. label, function(color) createToken(color, label, obj) end)
  end
  if tutor then
    obj.addContextMenuItem("Open a booster", function(color) openBooster(color) end)
  end
  if drafted and cardInfo(obj).slot ~= "contraption" and cardInfo(obj).slot ~= "attraction" then
    obj.addContextMenuItem("Put on bottom of library", function(color) putOnBottom(color, obj) end)
  end
  addUnMenus(obj) -- Un-sets: sprocket and sticker items (unsets.lua)
end

function addPlayMenus()
  for _, o in ipairs(getObjects()) do addPlayMenu(o) end
end

local function inSomeHand(obj)
  local guid = obj.getGUID()
  for _, color in ipairs(COLORS) do
    for _, h in ipairs(Player[color].getHandObjects() or {}) do
      if h.getGUID() == guid then return true end
    end
  end
  return false
end

-- True when a card-sized spot at (x, z) touches no zone board, card, pile or
-- counter (other than `ignore`). Bounds follow rotation, so tapped cards count as wide.
local function onABoard(x, z)
  if ZONES == nil then return false end
  local function near(color, u, d, w, h)
    return math.abs(x - worldX(color, u)) < (w + L.w) / 2 + TOKEN_GAP - 0.01
      and math.abs(z - sideSign(color) * d) < (h + L.h) / 2 + TOKEN_GAP - 0.01
  end
  local b = ZONES.board
  for _, color in ipairs(COLORS) do
    if boards[color] then
      if near(color, b.u, b.d, b.w, b.h) then return true end
      for _, btn in pairs(ZONES.buttons) do -- the buttons beside the board
        if btn.u and near(color, btn.u, btn.d, btn.w, btn.h) then return true end
      end
    end
  end
  return false
end

local function spotIsFree(x, z, ignore)
  if onABoard(x, z) then return false end
  for _, o in ipairs(getObjects()) do
    if o ~= ignore and (o.type == "Card" or o.type == "Deck" or o.type == "Counter") then
      local p = o.getPosition()
      local b = boundsSize(o) or { x = L.w, z = L.h }
      if math.abs(p.x - x) < (b.x + L.w) / 2 + TOKEN_GAP - 0.01
          and math.abs(p.z - z) < (b.z + L.h) / 2 + TOKEN_GAP - 0.01 then
        return false
      end
    end
  end
  return true
end

-- Candidate offsets around the anchor, in card steps (du to the owner's right,
-- dv toward the owner's hand), nearest first: along the row to the right, then
-- the left, then the next row.
local TOKEN_OFFSETS = {}
for dv = 0, 3 do
  for du = -6, 6 do
    if du ~= 0 or dv ~= 0 then
      local cost = (du > 0 and du or -du + 1.5) + dv * 3
      table.insert(TOKEN_OFFSETS, { du = du, dv = dv, cost = cost })
    end
  end
end
table.sort(TOKEN_OFFSETS, function(a, b) return a.cost < b.cost end)

-- The nearest free spot on the owner's battlefield beside the source card (or
-- beside their "home" spot when the card is in hand).
local function tokenSpot(color, source, ignore)
  local sign = sideSign(color)
  local ax, az
  if source ~= nil and not inSomeHand(source) then
    local p = source.getPosition()
    ax, az = p.x, p.z
  else
    ax, az = worldX(color, TOKEN_HOME_U), sign * TOKEN_HOME_Z
  end
  local su, sv = L.w + TOKEN_GAP, L.h + TOKEN_GAP
  for _, off in ipairs(TOKEN_OFFSETS) do
    local x = ax + worldX(color, off.du * su)
    local z = az + sign * off.dv * sv
    if math.abs(ownerU(color, x)) <= TOKEN_U_MAX and z * sign >= TOKEN_Z_MIN and z * sign <= TOKEN_Z_MAX
        and spotIsFree(x, z, ignore) then
      return { x = x, y = L.feltY + 0.3, z = z }
    end
  end
  -- Battlefield full: put it on top of the spot to the card's right.
  return { x = ax + worldX(color, su), y = L.feltY + 1, z = az }
end

local function findToken(label)
  for _, o in ipairs(getObjects()) do
    if o.type == "Card" and cardInfo(o).token == label then return o end
  end
  return nil
end

function createToken(color, label, source)
  local json = TOKEN_CARDS and TOKEN_CARDS[label]
  if json == nil or L == nil then return end
  if not inList(COLORS, color) then
    say(color, "Sit at " .. SEAT_NAMES .. " to create tokens.")
    return
  end
  local rot = { x = 0, y = seatYaw(color), z = 0 }
  if UNIQUE_TOKENS[label] then
    local existing = findToken(label)
    if existing then
      existing.setPosition(tokenSpot(color, source, existing))
      existing.setRotation(rot)
      broadcastToAll(color .. " takes " .. label .. ".", { 0.6, 0.85, 1 })
      return
    end
  end
  spawnObjectJSON({ json = json, position = tokenSpot(color, source), rotation = rot })
end

-- Drawn, dealt and searched-for cards are new objects with no menu yet.
function onObjectSpawn(obj)
  cleanDecals(obj) -- (a card out of a pile may still carry its old sticker decals)
  if not playing then return end
  Wait.frames(function()
    if obj ~= nil then addPlayMenu(obj) end
  end, 1)
end

function onObjectLeaveContainer(container, obj)
  onObjectSpawn(obj)
  stickerSheetLeft(container, obj) -- (a sheet out of the sticker pile: re-lay the row once it lands)
end

-- ---------------------------------------------------------------- booster tutor
-- Booster Tutor (right-click > "Open a booster") reveals 15 cards from the
-- undrafted rest of the cube in a row across the middle of the table. The
-- player who opened it clicks Take on one: it goes to their hand and the
-- other cards are shuffled back into the cube.

BOOSTER_TUTOR = "Booster Tutor"
BOOSTER_SIZE = 15
BOOSTER_SCALE = 0.9
BOOSTER_GAP = 0.2

function inBooster(obj)
  if booster == nil or obj == nil then return false end
  return inList(booster.cards, obj.getGUID())
end

-- Card i of n, in a row across the middle, reading left to right for the opener.
function boosterPosition(color, i, n)
  local step = L.w * BOOSTER_SCALE + BOOSTER_GAP
  return { x = (i - (n + 1) / 2) * step * -sideSign(color), y = L.feltY + 1.5, z = 0 }
end

-- Lays the open booster out face-up for everyone, locked, each card with a Take button.
function layoutBooster()
  if booster == nil or L == nil then return end
  local n = #booster.cards
  for i, id in ipairs(booster.cards) do
    local card = getObjectFromGUID(id)
    if card then
      card.setHiddenFrom({})
      card.setInvisibleTo({})
      card.setLock(true)
      card.setScale({ x = BOOSTER_SCALE, y = 1, z = BOOSTER_SCALE })
      card.setRotation({ x = 0, y = seatYaw(booster.color), z = 0 })
      card.setPosition(boosterPosition(booster.color, i, n))
      card.clearButtons()
      card.createButton({
        click_function = "onBoosterTake",
        function_owner = Global,
        label = "Take",
        position = { x = 0, y = 0.3, z = 1.75 },
        width = 600, height = 220, font_size = 150,
        color = { 0.35, 0.2, 0.55 }, font_color = { 1, 1, 1 },
        tooltip = "Put this card into your hand",
      })
      card.clearContextMenu()
      card.addContextMenuItem("Take this card", function(color) takeFromBooster(color, card) end)
    end
  end
end

function openBooster(color)
  if not inList(COLORS, color) then
    say(color, "Sit at " .. SEAT_NAMES .. " to open a booster.")
    return
  end
  if booster then
    say(color, booster.color .. " already has a booster open.")
    return
  end
  if cube == nil or L == nil then return end
  local n = math.min(BOOSTER_SIZE, cube.getQuantity())
  if n < 1 then
    say(color, "The cube has no cards left to open.")
    return
  end
  cube.shuffle()
  booster = { color = color, cards = {} }
  for i = 1, n do
    local card = cube.takeObject({ position = boosterPosition(color, i, n), smooth = false })
    if card then table.insert(booster.cards, card.getGUID()) end
  end
  layoutBooster()
  broadcastToAll(color .. " opens a booster with Booster Tutor.", { 0.6, 0.85, 1 })
end

function onBoosterTake(card, color)
  takeFromBooster(color, card)
end

-- Puts cards back face-down into the cube and reshuffles it. The cube is
-- locked during the game, and a locked deck refuses putObject.
function returnToCube(cards)
  if cube == nil or #cards == 0 then return end
  cube.setLock(false)
  for _, o in ipairs(cards) do
    o.clearButtons()
    o.clearContextMenu()
    o.setLock(false)
    o.setScale({ x = 1, y = 1, z = 1 })
    o.setHiddenFrom({})
    o.setInvisibleTo({})
    o.setRotation(cube.getRotation()) -- face-down like the cube, so it stays hidden there
    cube.putObject(o)
  end
  Wait.time(function()
    if cube then
      cube.shuffle()
      cube.setLock(true)
    end
  end, 1)
end

-- The opener takes one card into their hand; the rest go back into the cube.
-- The taken card is only theirs for this game (see nextGame).
function takeFromBooster(color, card)
  if card == nil or not inBooster(card) then return end
  if color ~= booster.color then
    say(color, "Only " .. booster.color .. " can take a card from this booster.")
    return
  end
  local taken = card.getGUID()
  local rest = {}
  for _, id in ipairs(booster.cards) do
    local o = getObjectFromGUID(id)
    if o and id ~= taken then table.insert(rest, o) end
  end
  booster = nil
  returnToCube(rest)
  table.insert(tutored, taken)
  card.clearButtons()
  card.clearContextMenu()
  card.setLock(false)
  card.setScale({ x = 1, y = 1, z = 1 })
  card.setRotation({ x = 0, y = seatYaw(color), z = 0 })
  card.setPosition(Player[color].getHandTransform().position)
  addPlayMenu(card)
  broadcastToAll(color .. " takes " .. card.getName() .. " from the booster (it goes back to the cube after this game).",
    { 0.6, 0.85, 1 })
end

-- ---------------------------------------------------------------- next game
-- "Next game" (click twice to confirm) ends the current game and starts a
-- sideboarding phase: every card a player owns comes back from their library,
-- hand, battlefield and piles into the deck editor, deck and sideboard as they
-- were at Ready. Tokens and life counters are removed and Booster Tutor picks
-- go back into the cube. Ready to play then starts the next game.

local nextGameArmed = nil  -- color that clicked Next game once and must confirm

function onNextGameClicked(player)
  local color = player.color
  if not playing or not inList(COLORS, color) then return end
  if nextGameArmed ~= color then
    nextGameArmed = color
    UI.setAttribute("nextGameButton", "text", "Click again to confirm")
    Wait.time(function()
      if nextGameArmed == color then
        nextGameArmed = nil
        UI.setAttribute("nextGameButton", "text", "Next game")
      end
    end, 4)
    return
  end
  nextGameArmed = nil
  UI.setAttribute("nextGameButton", "text", "Next game") -- (UI.setValue does not relabel a Button)
  nextGame()
end

-- Where a card goes between games: "cube", or its owner and "main"/"side".
local function routeOf(guid)
  if inList(tutored, guid) then return "cube" end
  for _, color in ipairs(COLORS) do
    local o = owned[color]
    if o and inList(o.main, guid) then return color, "main" end
    if o and inList(o.side, guid) then return color, "side" end
  end
  return nil
end

-- Moves a card to its owner's deck or sideboard area (layoutDeck tidies it up).
-- k spreads the cards over the columns; they float, so they never land on each other.
local function sendToEditor(card, color, area, k)
  local a = AREAS[area]
  card.setInvisibleTo(othersThan(color)) -- before it moves, so it is never seen
  card.setHiddenFrom({})
  card.clearButtons()
  card.clearContextMenu()
  card.setLock(false)
  card.setScale({ x = a.scale, y = 1, z = a.scale })
  card.use_gravity = false
  card.setRotation({ x = 0, y = seatYaw(color), z = 0 })
  card.setPosition({
    x = worldX(color, a.u0 + (k % DECK_COLS) * a.step),
    y = L.feltY + 0.5 + k * DECK_LAYER,
    z = sideSign(color) * (DECK_TOP_Z + math.floor(k / DECK_COLS) * a.cascade),
  })
end

-- Owned cards Next game did not find by GUID: { color, area, index, id, name }.
local function missingOwned(found)
  local missing = {}
  for _, color in ipairs(COLORS) do
    local o = owned[color]
    for _, area in ipairs({ "main", "side" }) do
      for i, guid in ipairs(o and o[area] or {}) do
        if not found[guid] then
          local id = (o[area .. "Ids"] or {})[i]
          table.insert(missing, { color = color, area = area, index = i, id = id ~= "" and id or nil,
                                  name = (o[area .. "Names"] or {})[i] })
        end
      end
    end
  end
  return missing
end

-- Spawns a fresh copy of a drafted card by its GMNotes id, from the save's cube or set
-- (CUBE_INFOS / CUBE_CARDS, never decoded) or its basic lands: params as for spawnObjectJSON
-- minus json. Returns false when the save has no such card.
local cardIndex = { key = nil }
function spawnCardById(id, params)
  if cardIndex.key ~= cubeKey then
    cardIndex = { key = cubeKey, byId = {} }
    for i, info in ipairs(CUBE_INFOS and CUBE_INFOS[cubeKey] or {}) do
      if info.id and cardIndex.byId[info.id] == nil then cardIndex.byId[info.id] = i end
    end
  end
  local i = cardIndex.byId[id]
  local json = i and cardCopyJson(cubeKey, i)
  if json then
    params.json = json
    spawnObjectJSON(params)
    return true
  end
  for _, data in ipairs(BASIC_LANDS or {}) do
    local ok, note = pcall(function() return JSON.decode(data.GMNotes) end)
    if ok and type(note) == "table" and note.id == id then
      params.data = copyCardData(data)
      spawnObjectData(params)
      return true
    end
  end
  return false
end

-- Safeguards for Next game, so a player never loses a card between games:
--  1. a drafted card no one owns by GUID (TTS can give a card a new GUID, e.g. the last card
--     left of a pile) is matched by its card id to a missing owned card, preferring the owner
--     whose side of the table it lies on, and goes back to that player;
--  2. an owned card still missing (destroyed, or lost) is restored: a fresh copy is spawned
--     from the cube's data (spawnCardById) into its owner's deck or sideboard.
-- Each player is told about their own restored cards.
function recoverOwned(found, strays, send)
  local missing = missingOwned(found)
  if #missing == 0 then return end
  local function claim(o, m)
    owned[m.color][m.area][m.index] = o.getGUID()
    found[o.getGUID()] = true
    send(o, m.color, m.area)
  end
  for _, o in ipairs(strays) do
    local id, side = cardInfo(o).id, seatAt(o.getPosition())
    local best = nil
    for k, m in ipairs(missing) do
      if m.id == id or (m.id == nil and m.color == side) then
        if best == nil or (m.color == side and missing[best].color ~= side) then best = k end
      end
    end
    if best then claim(o, table.remove(missing, best)) end
  end
  local restored, lost = {}, {}
  for _, m in ipairs(missing) do
    local entry = m
    if m.id and spawnCardById(m.id, {
      position = { x = worldX(m.color, 0), y = L.feltY + 3, z = sideSign(m.color) * DECK_TOP_Z },
      callback_function = function(o) claim(o, entry) end,
    }) then
      restored[m.color] = restored[m.color] or {}
      table.insert(restored[m.color], m.name or m.id)
    else
      lost[m.color] = (lost[m.color] or 0) + 1
    end
  end
  for _, color in ipairs(COLORS) do
    local n = restored[color] and #restored[color] or 0
    if n > 0 then
      local names = table.concat(restored[color], ", ")
      if not names:find("[%.!?]$") then names = names .. "." end -- "Set Phasers to . . ." ends itself
      say(color, n .. (n == 1 and " card" or " cards") .. " from your deck went missing during the game and "
        .. (n == 1 and "was" or "were") .. " put back: " .. names)
    end
    if lost[color] then
      say(color, lost[color] .. (lost[color] == 1 and " card" or " cards") .. " from your deck could not be found.")
    end
  end
end

function nextGame()
  if not playing or L == nil then return end
  -- Deck-building rules from here on: tryObjectEnterContainer stops the cards
  -- coming back from merging into piles again as they are moved.
  playing = false
  building = true
  ready = {}
  piles = {}
  firstPlayer = nil
  gameNumber = gameNumber + 1
  looks, mulligans, bottomOwed = {}, {}, {} -- (look cards are owned cards: routed below by GUID)
  clearUnGame() -- stickers off every card, sticker sheets and Tickets counters away (unsets.lua)
  removeBoards() -- the sideboard columns need that edge of the table
  if booster then
    local open = {}
    for _, id in ipairs(booster.cards) do
      local o = getObjectFromGUID(id)
      if o then table.insert(open, o) end
    end
    booster = nil
    returnToCube(open)
  end
  -- Empty every pile holding someone's cards (library, sideboard, graveyard...).
  -- All but the last card are taken out; the last is left as a plain card.
  -- From bags and the cube, only the players' own cards come out.
  for _, d in ipairs(getObjects()) do
    if d.type == "Bag" or (d.type == "Deck" and d.getGUID() == cubeGuid) then
      for i, e in ipairs(d.getObjects()) do
        local route = routeOf(e.guid)
        if route and route ~= "cube" then
          local p = d.getPosition()
          d.takeObject({ guid = e.guid, position = { x = p.x, y = p.y + 3 + i * 0.05, z = p.z }, smooth = false })
        end
      end
    elseif d.type == "Deck" then
      local entries = d.getObjects()
      local ours = false
      for _, e in ipairs(entries) do
        if routeOf(e.guid) then ours = true end
      end
      if ours then
        for i = 1, #entries - 1 do
          local p = d.getPosition()
          d.takeObject({ guid = entries[i].guid, position = { x = p.x, y = p.y + 2 + i * 0.05, z = p.z },
                         smooth = false })
        end
      end
    end
  end
  Wait.time(function()
    local toCube = {}
    local count = {}  -- "<color><area>" -> cards sent there so far
    local found = {}  -- GUID -> true for every owned card found
    local strays = {} -- drafted cards no one owns by GUID
    local function send(o, color, area)
      local key = color .. area
      count[key] = (count[key] or 0) + 1
      sendToEditor(o, color, area, count[key] - 1)
    end
    for _, o in ipairs(getObjects()) do
      if o.type == "Card" then
        local info = cardInfo(o)
        local color, area = routeOf(o.getGUID())
        if info.token then
          o.destruct()
        elseif color == "cube" then
          table.insert(toCube, o)
        elseif color then
          found[o.getGUID()] = true
          send(o, color, area)
        elseif info.id then
          table.insert(strays, o)
        end
      elseif o.type == "Counter" and o.getName():find(" life$") then
        o.destruct()
      end
    end
    returnToCube(toCube)
    tutored = {}
    recoverOwned(found, strays, send)
    broadcastToAll("Game over. Sideboard for game " .. gameNumber
      .. ": drag cards between your deck (left) and sideboard (right), then press Ready to play.", { 0.5, 1, 0.5 })
    Wait.time(function() startDeckBuilding(false) end, 0.5)
  end, 0.5)
end

-- ---------------------------------------------------------------- zones
-- Borrowed from the MTG EDH table. From Ready until Next game each seat has a
-- zone board on the right edge of its battlefield: Library, Graveyard and Exile
-- slots painted on it (the library is gathered into its slot) and Draw / Untap
-- buttons. A d20 and two d6 in the seat's color sit in its left corner for the
-- whole session. The geometry comes from the ZONES_JSON header; zones.py draws
-- the board image from the same numbers. Positions there are owner-relative:
-- u across (positive = the owner's right), d away from the middle line.

BOARD_THICKNESS = 0.1
BUTTON_UNITS = 450     -- button width/height per table unit at object scale 1 (estimated from the Draft button)
UNTAP_D_MAX = 19       -- cards up to this far from the middle line are on the battlefield (the hand is beyond)

function loadZones()
  ZONES = nil
  if ZONES_JSON then
    local ok, z = pcall(function() return JSON.decode(ZONES_JSON) end)
    if ok and type(z) == "table" and z.board then ZONES = z end
  end
  if ZONES then
    LIBRARY_U, LIBRARY_D = ZONES.board.u, ZONES.slots.library.d
    SIDEBOARD_U, SIDEBOARD_D = ZONES.sideboard.u, ZONES.sideboard.d
  end
end

-- Smallest difference between two angles, in degrees (0..180).
local function angleOff(a, b)
  local x = (a - b) % 360
  if x > 180 then x = 360 - x end
  return x
end

-- The board's buttons: Untap and Draw on its painted strips, Scry, Surveil and
-- Mulligan just to its right (a button may sit outside its object). A tile's
-- local units are table units divided by its scale; local +z points at the
-- owner, and BUTTON_X_SIGN turns owner-right into a button's local x.
BUTTON_X_SIGN = 1      -- TTS mirrors button x, so +x is the owner's right (seen in TTS, 2026-10-30)
BOARD_BUTTONS = {
  { key = "untap", click = "onZoneUntap", color = { 0.16, 0.45, 0.2 }, tooltip = "Untap all your permanents" },
  { key = "draw", click = "onZoneDraw", color = { 0.13, 0.36, 0.62 }, tooltip = "Draw a card" },
  { key = "mulligan", click = "onZoneMulligan", color = { 0.55, 0.2, 0.2 },
    tooltip = "Shuffle your hand into your library and draw 7 (click twice). The first mulligan is free; "
      .. "after each later one put a card on the bottom: right-click it > Put on bottom of library" },
  { key = "scry", click = "onZoneScry", color = { 0.38, 0.25, 0.6 },
    tooltip = "Look at the top card of your library; click again for one more. Put each on top or bottom" },
  { key = "surveil", click = "onZoneSurveil", color = { 0.1, 0.42, 0.42 },
    tooltip = "Look at the top card of your library; click again for one more. Put each on top or in your graveyard" },
}

function addBoardButtons(board, color)
  local b = ZONES.board
  local s = b.h / 2
  board.clearButtons()
  for _, def in ipairs(BOARD_BUTTONS) do
    local btn = ZONES.buttons[def.key] -- (a save built before a button existed has no entry for it)
    if btn and (def.only == nil or def.only(color)) then -- (only: Un-set buttons for seats with that deck)
      local label = btn.label
      if def.key == "mulligan" and mulliganArmed[color] then label = "Confirm?" end
      if def.labelFor then label = def.labelFor(color) or label end -- (Crank shows where the CRANK! counter is)
      board.createButton({
        click_function = def.click,
        function_owner = Global,
        label = label,
        position = { x = BUTTON_X_SIGN * ((btn.u or b.u) - b.u) / s, y = BOARD_THICKNESS / 2 + 0.05,
                     z = (btn.d - b.d) / s },
        width = btn.w * BUTTON_UNITS / s, height = btn.h * BUTTON_UNITS / s,
        font_size = btn.h * BUTTON_UNITS * 0.55 / s,
        color = def.color,
        font_color = { 1, 1, 1 },
        tooltip = def.tooltip,
      })
    end
  end
end

-- Spawns (or replaces) a seat's zone board: a locked custom tile on top of the playmat.
function placeBoard(color)
  removeBoard(color)
  if ZONES == nil or ZONES.url == nil or L == nil then return end
  local b = ZONES.board
  local s = b.h / 2 -- a tile is 2 units deep at scale 1; its width follows the image
  local pos = seatPoint(color, b.u, b.d, L.feltY + MAT_THICKNESS + BOARD_THICKNESS / 2 + 0.01)
  local tile = spawnObject({
    type = "Custom_Tile",
    position = pos,
    rotation = { x = 0, y = seatYaw(color), z = 0 },
    scale = { x = s, y = 1, z = s },
    sound = false,
    callback_function = function(o)
      o.setName(color .. " zones")
      o.setLock(true)
      addBoardButtons(o, color)
    end,
  })
  if tile == nil then return end
  tile.setCustomObject({ image = ZONES.url, type = 0, thickness = BOARD_THICKNESS, stackable = false, stretch = true })
  tile.setLock(true)
  boards[color] = tile.getGUID()
end

function removeBoard(color)
  local old = boards[color] and getObjectFromGUID(boards[color]) or nil
  if old then old.destruct() end
  boards[color] = nil
end

function removeBoards()
  for _, color in ipairs(COLORS) do removeBoard(color) end
end

-- After a reload: buttons are not saved, so put them back (or the board, if it is gone).
function refreshBoards()
  for _, color in ipairs(COLORS) do
    if boards[color] then
      local board = getObjectFromGUID(boards[color])
      if board and ZONES then
        board.setLock(true)
        addBoardButtons(board, color)
      else
        placeBoard(color)
      end
    end
  end
end

local function boardOwner(board)
  for _, color in ipairs(COLORS) do
    if boards[color] == board.getGUID() then return color end
  end
  return nil
end

local function ownsBoard(board, color)
  local owner = boardOwner(board)
  if owner == nil then return nil end
  if color ~= owner then
    say(color, "That is " .. owner .. "'s board.")
    return nil
  end
  return owner
end

-- The library: its pile (by GUID), else whatever deck or card is in the library slot
-- (a library down to one card is no longer a deck and has a new GUID).
function findLibrary(color)
  local guid = piles[color] and piles[color].library or nil
  local lib = guid and getObjectFromGUID(guid) or nil
  if lib then return lib end
  return objectAt(color, LIBRARY_U, LIBRARY_D)
end

-- The topmost deck or card centred within half a card of an owner-relative spot.
function objectAt(color, u, d)
  local x, z = worldX(color, u), sideSign(color) * d
  local best = nil
  for _, o in ipairs(getObjects()) do
    if o.type == "Deck" or o.type == "Card" then
      local p = o.getPosition()
      if math.abs(p.x - x) < L.w / 2 and math.abs(p.z - z) < L.h / 2
          and (best == nil or p.y > best.getPosition().y) then
        best = o
      end
    end
  end
  return best
end

function drawCard(color)
  if not playing or L == nil then return end
  if looks[color] then
    say(color, "Put the cards you are looking at back first (Top / Bottom / Graveyard under each).")
    return
  end
  local lib = findLibrary(color)
  if lib == nil then
    say(color, "Your library is empty.")
    return
  end
  if lib.type == "Deck" then
    lib.deal(1, color)
  else
    lib.setPosition(Player[color].getHandTransform().position)
  end
end

-- Turns every tapped card on the seat's side of the table back upright,
-- keeping face-down cards face down. Locked cards (an open booster) and cards
-- in hand are left alone.
function untapAll(color)
  if not playing or L == nil then return 0 end
  local sign = sideSign(color)
  local yaw = seatYaw(color)
  local n = 0
  for _, o in ipairs(getObjects()) do
    if o.type == "Card" and not o.getLock() then
      local p = o.getPosition()
      local d = p.z * sign
      local r = o.getRotation()
      if d > 0.5 and d < UNTAP_D_MAX and math.abs(ownerU(color, p.x)) <= SEAT_HALF_W and angleOff(r.y, yaw) > 5 and not inSomeHand(o) then
        local faceDown = angleOff(r.z, 0) > 90
        o.setRotationSmooth({ x = 0, y = yaw, z = faceDown and 180 or 0 })
        n = n + 1
      end
    end
  end
  return n
end

function onZoneDraw(board, color)
  local owner = ownsBoard(board, color)
  if owner then drawCard(owner) end
end

function onZoneUntap(board, color)
  local owner = ownsBoard(board, color)
  if owner then untapAll(owner) end
end

-- A d20 and two d6 per seat, tinted its color; spawned once, then left to the players.
function placeDice(color)
  if ZONES == nil or ZONES.dice == nil or L == nil then return end
  local have = {}
  for _, o in ipairs(getObjects()) do
    local note = o.getGMNotes()
    if note and note ~= "" then have[note] = true end
  end
  for i, die in ipairs(ZONES.dice) do
    local key = "die:" .. color .. ":" .. i
    if not have[key] then
      local label = (die.type:gsub("^Die_", "d"))
      spawnObject({
        type = die.type,
        position = seatPoint(color, die.u, die.d, L.feltY + 1),
        rotation = { x = 0, y = seatYaw(color), z = 0 },
        callback_function = function(o)
          o.setName(color .. " " .. label)
          o.setGMNotes(key)
          o.setColorTint(stringColorToRGB(color))
        end,
      })
    end
  end
end

-- ---------------------------------------------------------------- scry, surveil, mulligan
-- Scry / Surveil (beside Untap / Draw) take the top card of the owner's library
-- into a row beside their board, face-up for them and face-down for everyone
-- else; each further click adds the next card. Under each card: Top, and
-- Bottom (scry) or Graveyard (surveil). Top puts it back on top at once, so of
-- several cards kept on top the last one put back is drawn first.
-- Mulligan (London, first one free; click twice) shuffles the hand into the
-- library and deals 7; from the second mulligan of a game on, the player then
-- puts one card per mulligan after the free one on the bottom, with the
-- right-click "Put on bottom of library" every drafted card has in play.
-- (Seen in TTS: a card turned like the deck and put in from above lands on top,
-- from below on the bottom.)

LOOK_LIFT = 1.5        -- look cards float this high above the felt, locked
MULLIGAN_CONFIRM = 4   -- seconds the Mulligan button waits for its confirming click
HAND_SIZE = 7
FREE_MULLIGANS = 1     -- mulligans per game that cost no card

-- The seat whose look row holds this card, or nil.
function inLook(obj)
  if obj == nil then return nil end
  local guid = obj.getGUID()
  for color, look in pairs(looks) do
    if inList(look.cards, guid) then return color end
  end
  return nil
end

-- Card i of the seat's look row: from beside the board toward the owner's left.
function lookPosition(color, i)
  local lk = (ZONES and ZONES.look) or { u = LIBRARY_U - 2.9, d = LIBRARY_D - 5.3, step = 2.5 }
  return seatPoint(color, lk.u - (i - 1) * lk.step, lk.d, L.feltY + LOOK_LIFT)
end

local function lookButton(card, click, label, z, color, tooltip)
  card.createButton({
    click_function = click, function_owner = Global, label = label,
    position = { x = 0, y = 0.3, z = z },
    width = 900, height = 200, font_size = 140,
    color = color, font_color = { 1, 1, 1 }, tooltip = tooltip,
  })
end

-- Lays the seat's look row out (again), with each card's buttons and menu.
function layoutLook(color)
  local look = looks[color]
  if look == nil or L == nil then return end
  local others = othersThan(color)
  for i, id in ipairs(look.cards) do
    local card = getObjectFromGUID(id)
    if card then
      card.setHiddenFrom(others)
      card.setInvisibleTo({})
      card.setLock(true)
      card.setScale({ x = 1, y = 1, z = 1 })
      card.setRotation({ x = 0, y = seatYaw(color), z = 0 })
      card.setPosition(lookPosition(color, i))
      card.clearButtons()
      card.clearContextMenu()
      lookButton(card, "onLookTop", "Top", 1.8, { 0.13, 0.36, 0.62 },
        "Put it back on top of your library (of several, the last put back is drawn first)")
      card.addContextMenuItem("Put on top of library", function(c) resolveLook(c, card, "top") end)
      if look.mode == "scry" then
        lookButton(card, "onLookBottom", "Bottom", 2.3, { 0.38, 0.25, 0.6 }, "Put it on the bottom of your library")
        card.addContextMenuItem("Put on bottom of library", function(c) resolveLook(c, card, "bottom") end)
      else
        lookButton(card, "onLookGraveyard", "Graveyard", 2.3, { 0.1, 0.42, 0.42 }, "Put it in your graveyard")
        card.addContextMenuItem("Put in graveyard", function(c) resolveLook(c, card, "graveyard") end)
      end
    end
  end
end

function layoutLooks()
  for _, color in ipairs(COLORS) do layoutLook(color) end
end

-- Takes the next card off the top of the seat's library into its look row.
function lookAtNext(color, mode)
  if not playing or L == nil then return end
  local look = looks[color]
  if look and look.mode ~= mode then
    say(color, "Finish your " .. look.mode .. " first.")
    return
  end
  local lib = findLibrary(color)
  if lib == nil then
    say(color, "Your library is empty.")
    return
  end
  local n = (look and #look.cards or 0) + 1
  local card = lib -- a library down to one card is that card
  if lib.type == "Deck" then
    card = lib.takeObject({ position = lookPosition(color, n), rotation = { x = 0, y = seatYaw(color), z = 180 },
                            smooth = false })
  end
  if card == nil then return end
  card.setHiddenFrom(othersThan(color)) -- before layoutLook turns it face-up
  looks[color] = look or { mode = mode, cards = {} }
  table.insert(looks[color].cards, card.getGUID())
  layoutLook(color)
  broadcastToAll(color .. (mode == "scry" and " scries " or " surveils ") .. #looks[color].cards .. ".",
    { 0.6, 0.85, 1 })
end

-- Readies a card to leave the look row or a hand: unlocked, plain, visible.
local function release(card)
  card.clearButtons()
  card.clearContextMenu()
  card.setHiddenFrom({})
  card.setInvisibleTo({})
  card.setLock(false)
  card.use_gravity = true
  card.setScale({ x = 1, y = 1, z = 1 })
end

-- Puts a card face-down on top of (or under) the seat's library.
function putInLibrary(color, card, onTop)
  release(card)
  local down = { x = 0, y = seatYaw(color), z = 180 }
  card.setRotation(down)
  local lib = findLibrary(color)
  local slot = seatPoint(color, LIBRARY_U, LIBRARY_D, L.feltY + 0.5)
  if lib and lib.type == "Deck" then
    local p = lib.getPosition()
    card.setRotation(lib.getRotation())
    card.setPosition({ x = p.x, y = p.y + (onTop and 2 or -2), z = p.z })
    lib.putObject(card)
  elseif lib then
    -- One card left: stack the two in the slot; the upper one lands on the other and they merge.
    local under, over = card, lib
    if onTop then under, over = lib, card end
    over.setRotation(down)
    under.setPosition(slot)
    over.setPosition({ x = slot.x, y = slot.y + 1, z = slot.z })
  else
    card.setPosition(slot)
  end
end

-- Drops a card face-up on top of the seat's graveyard.
function putInGraveyard(color, card)
  release(card)
  card.setRotation({ x = 0, y = seatYaw(color), z = 0 })
  local u, d = LIBRARY_U, LIBRARY_D - 5.9
  if ZONES then u, d = ZONES.board.u, ZONES.slots.graveyard.d end
  local top = objectAt(color, u, d)
  card.setPosition(seatPoint(color, u, d, top and top.getPosition().y + 1 or L.feltY + 0.5))
end

-- A look card's Top / Bottom / Graveyard: only its owner may choose.
function resolveLook(color, card, where)
  local owner = inLook(card)
  if owner == nil then return end
  if color ~= owner then
    say(color, "Those are " .. owner .. "'s cards.")
    return
  end
  local look = looks[owner]
  local guid = card.getGUID()
  for i, id in ipairs(look.cards) do
    if id == guid then
      table.remove(look.cards, i)
      break
    end
  end
  if where == "graveyard" then putInGraveyard(owner, card) else putInLibrary(owner, card, where == "top") end
  if #look.cards == 0 then looks[owner] = nil else layoutLook(owner) end
end

function onLookTop(card, color) resolveLook(color, card, "top") end
function onLookBottom(card, color) resolveLook(color, card, "bottom") end
function onLookGraveyard(card, color) resolveLook(color, card, "graveyard") end

function onZoneScry(board, color)
  local owner = ownsBoard(board, color)
  if owner then lookAtNext(owner, "scry") end
end

function onZoneSurveil(board, color)
  local owner = ownsBoard(board, color)
  if owner then lookAtNext(owner, "surveil") end
end

-- The seat that owns a drafted card (as of its last Ready), or nil.
function cardOwner(obj)
  local guid = obj.getGUID()
  for _, color in ipairs(COLORS) do
    local o = owned[color]
    if o and (inList(o.main, guid) or inList(o.side, guid)) then return color end
  end
  return nil
end

-- Right-click "Put on bottom of library": into the clicker's library (never the opponent's card).
function putOnBottom(color, card)
  if not playing or L == nil or card == nil or not inList(COLORS, color) then return end
  local owner = cardOwner(card)
  if owner and owner ~= color then
    say(color, "That is " .. owner .. "'s card.")
    return
  end
  putInLibrary(color, card, false)
  local owed = bottomOwed[color] or 0
  if owed > 0 then
    bottomOwed[color] = owed - 1
    if owed > 1 then
      say(color, (owed - 1) .. " more to put on the bottom.")
    else
      broadcastToAll(color .. " keeps " .. (HAND_SIZE - (mulligans[color] or 0) + FREE_MULLIGANS) .. ".",
        { 0.6, 0.85, 1 })
    end
  end
end

-- London mulligan: the hand (tokens aside) goes back, the library is shuffled and 7 are dealt.
function mulligan(color)
  if not playing or L == nil then return end
  if looks[color] then
    say(color, "Put the cards you are looking at back first.")
    return
  end
  local lib = findLibrary(color)
  if lib == nil or lib.type ~= "Deck" then
    say(color, "Your library is too small to mulligan.")
    return
  end
  local p = lib.getPosition()
  for _, o in ipairs(Player[color].getHandObjects() or {}) do
    if isDeckCard(o) then
      release(o)
      o.setRotation(lib.getRotation())
      o.setPosition({ x = p.x, y = p.y + 2, z = p.z })
      lib.putObject(o)
    end
  end
  lib.shuffle()
  lib.deal(HAND_SIZE, color)
  mulligans[color] = (mulligans[color] or 0) + 1
  local n = mulligans[color]
  bottomOwed[color] = n - FREE_MULLIGANS
  if bottomOwed[color] <= 0 then
    bottomOwed[color] = 0
    broadcastToAll(color .. " takes a free mulligan and draws a new 7.", { 0.6, 0.85, 1 })
    return
  end
  local owed = bottomOwed[color]
  broadcastToAll(color .. " mulligans (" .. n .. " times), draws a new 7 and puts " .. owed
    .. (owed == 1 and " card" or " cards") .. " on the bottom (right-click > Put on bottom of library).",
    { 0.6, 0.85, 1 })
end

function onZoneMulligan(board, color)
  local owner = ownsBoard(board, color)
  if owner == nil or not playing then return end
  if not mulliganArmed[owner] then
    mulliganArmed[owner] = true
    addBoardButtons(board, owner)
    Wait.time(function()
      if not mulliganArmed[owner] then return end
      mulliganArmed[owner] = nil
      local b = boards[owner] and getObjectFromGUID(boards[owner]) or nil
      if b then addBoardButtons(b, owner) end
    end, MULLIGAN_CONFIRM)
    return
  end
  mulliganArmed[owner] = nil
  addBoardButtons(board, owner)
  mulligan(owner)
end

-- ---------------------------------------------------------------- playmats
-- Each seated player's "Playmat: <name>" button (bottom right, visible only to
-- them) opens a mid-screen picker of thumbnails. The mat is a locked, non-interactable tile under
-- their half of the table; cards and tokens rest on it. The artwork is drawn
-- by the builder (playmats.py) and listed in the MATS_JSON script header.

MAT_D = 16             -- playmat depth in table units (it covers the owner's battlefield...)
MAT_Z = 9.5            -- ...centred this far from the middle line); the width (44) follows
MAT_THICKNESS = 0.1    -- the image's 2048 x 744 shape
-- Measured in TTS: a custom tile at scale 1 is 2 units deep. (Its bounds are not
-- known until the image has loaded, so the scale is set up front.)
MAT_SCALE = MAT_D / 2
MATS = {}              -- { { name = ..., url = ... }, ... }

local function matUrl(name)
  for _, m in ipairs(MATS) do
    if m.name == name then return m.url end
  end
  return nil
end

MAT_W = SEATS.mat_w    -- playmat width in table units (follows the image, see above): 44, or 38 at four seats
MAT_LOAD_FRAMES = 600  -- give up waiting for a mat's image after this many frames

-- Locks the mat in place over the owner's battlefield.
local function fitPlaymat(tile, color)
  if tile == nil or L == nil then return end
  tile.setScale({ x = MAT_SCALE, y = 1, z = MAT_SCALE })
  tile.setPosition(seatPoint(color, 0, MAT_Z, L.feltY + MAT_THICKNESS / 2))
  tile.setLock(true)
  tile.interactable = false
end

-- Seen in TTS: a custom tile has no size and no collider (bounds 0, loading_custom
-- true) until its image has loaded, 20-30 frames after the spawn. Runs fn then.
local function whenMatLoaded(guid, fn, frames)
  frames = frames or 0
  local tile = getObjectFromGUID(guid)
  if tile == nil then return end -- destroyed (replaced) meanwhile
  if tile.loading_custom and frames < MAT_LOAD_FRAMES then
    Wait.frames(function() whenMatLoaded(guid, fn, frames + 1) end, 1)
    return
  end
  fn()
end

-- Bottom of an object's bounds (the mock's bounds have no centre: use the position).
local function bottomOf(o)
  local p = o.getPosition()
  local ok, b = pcall(function() return o.getBounds() end)
  if not ok or b == nil or b.size == nil then return p.y end
  return (b.center and b.center.y or p.y) - b.size.y / 2
end

local LIFTED_TYPES = { Card = true, Deck = true, Dice = true, Counter = true, Tile = true, Token = true, Generic = true }

-- Puts everything lying inside the seat's playmat back on top of it. A mat
-- spawned where cards already lie (picked after them, or while a switched-out
-- mat's cards had dropped to the felt) covered every one of them (seen in TTS).
function liftOntoPlaymat(color)
  local m = mats[color]
  local tile = m and getObjectFromGUID(m.guid) or nil
  if tile == nil or L == nil then return end
  -- Seen in TTS: a tile's bounds run from its position up by its thickness.
  local top = tile.getPosition().y + MAT_THICKNESS
  local sign = sideSign(color)
  for _, o in ipairs(getObjects()) do
    local p = o.getPosition()
    local d = sign * p.z
    if LIFTED_TYPES[o.type] and o.getGUID() ~= m.guid and not (o.getName() or ""):find("playmat")
        and math.abs(ownerU(color, p.x)) <= MAT_W / 2 and math.abs(d - MAT_Z) <= MAT_D / 2 then
      local bottom = bottomOf(o)
      if bottom < top - 0.005 then
        o.setPosition({ x = p.x, y = p.y + (top + 0.02 - bottom), z = p.z })
        o.setVelocity({ x = 0, y = 0, z = 0 })
      end
    end
  end
end

-- Replaces a seat's playmat (name nil or unknown: no playmat). The old mat
-- stays until the new one has loaded, so cards on it never drop to the felt.
local replacedMats = {} -- color -> { guid, ... } of mats waiting for their replacement to load

local function clearReplacedMats(color)
  for _, guid in ipairs(replacedMats[color] or {}) do
    local o = getObjectFromGUID(guid)
    if o then o.destruct() end
  end
  replacedMats[color] = {}
end

function setPlaymat(color, name)
  replacedMats[color] = replacedMats[color] or {}
  if mats[color] then table.insert(replacedMats[color], mats[color].guid) end
  mats[color] = nil
  local url = matUrl(name)
  if url == nil or L == nil then
    clearReplacedMats(color)
    return
  end
  -- spawnObject + setCustomObject in the same frame is TTS's way to make a
  -- custom tile (raw spawnObjectData without every field fails to load).
  local tile = spawnObject({
    type = "Custom_Tile",
    position = seatPoint(color, 0, MAT_Z, L.feltY + MAT_THICKNESS / 2),
    rotation = { x = 0, y = seatYaw(color), z = 0 },
    scale = { x = MAT_SCALE, y = 1, z = MAT_SCALE },
    sound = false,
    callback_function = function(o) o.setName(color .. " playmat: " .. name) end,
  })
  if tile == nil then
    clearReplacedMats(color)
    return
  end
  tile.setCustomObject({ image = url, type = 0, thickness = MAT_THICKNESS, stackable = false, stretch = true })
  tile.setLock(true)
  local guid = tile.getGUID()
  mats[color] = { name = name, guid = guid }
  whenMatLoaded(guid, function()
    -- Picked over again while loading: the newer mat clears this one when it loads.
    if mats[color] == nil or mats[color].guid ~= guid then return end
    clearReplacedMats(color)
    fitPlaymat(tile, color)
    liftOntoPlaymat(color)
  end)
end

-- Labels each seat's button with its current playmat (also after a reload).
function updateMatButtons()
  for _, color in ipairs(COLORS) do
    local name = mats[color] and mats[color].name or "None"
    UI.setAttribute("matButton_" .. color, "text", "Playmat: " .. name)
  end
end

local pickerOpen = {}  -- color -> true while that seat's picker is shown

local function showPicker(color, open)
  pickerOpen[color] = open
  UI.setAttribute("matPicker_" .. color, "active", open and "true" or "false")
end

-- The playmat button (and the picker's Close button) toggle the picker.
function onMatButton(player, _, id)
  local color = id:match("^mat%a+_(%a+)$")
  if color == nil or player.color ~= color then return end
  showPicker(color, not pickerOpen[color])
end

-- A thumbnail in the picker: index 0 is "None", otherwise MATS[index].
function onMatPick(player, _, id)
  local color, index = id:match("^matPick_(%a+)_(%d+)$")
  if color == nil or player.color ~= color then return end
  local mat = MATS[tonumber(index)]
  setPlaymat(color, mat and mat.name or nil)
  showPicker(color, false)
  updateMatButtons()
end

-- ---------------------------------------------------------------- cubes
-- The save offers several cubes (CUBES_JSON); the first is chosen when the save
-- loads. Until the draft starts, either seat can switch with its "Cube: <name>"
-- button. No deck is on the table until Start Draft spawns the chosen one
-- (spawnCube) from its embedded save data: CUBE_DECKS[key] (the deck without its
-- cards) and CUBE_CARDS[key] (each card's JSON), joined by deckJson, so nothing is
-- ever JSON.decoded (far too slow in TTS); CUBE_INFOS[key] indexes the cards.

local cubePickerOpen = {}   -- color -> true while that seat's cube picker is shown
local spawningCube = false -- the cube deck is on its way (spawnCube)

function cubeName(key)
  for _, c in ipairs(CUBES) do
    if c.key == key then return c.name end
  end
  return nil
end

-- The CUBES entry for key (nil if unknown). A Magic set's entry has booster = true and pack (its size).
function cubeEntry(key)
  for _, c in ipairs(CUBES) do
    if c.key == key then return c end
  end
  return nil
end

-- The entry of the set on the table when it is drafted from play boosters, else nil.
function boosterSet()
  local e = cubeEntry(cubeKey)
  if e and e.booster then return e end
  return nil
end

-- "Cube: LSV Cube" / "Set: Star Trek", for the picker buttons and the status bar.
function cubeLabel(key)
  local e = cubeEntry(key)
  if e and e.booster then return "Set: " .. e.name end
  return "Cube: " .. (e and e.name or "?")
end

-- What the Start Draft broadcast drafts: "the LSV Cube" / "Star Trek play boosters".
function draftLabel()
  local e = cubeEntry(cubeKey)
  if e and e.booster then return e.name .. ((e.kind or "play") == "play" and " play boosters" or " boosters") end
  return "the " .. (e and e.name or "cube")
end

-- A set's cards: Booster.pools of its CUBE_INFOS (card i is CUBE_CARDS[key][i]).
-- Packs are copies of these cards (cardCopyJson). Nothing is JSON.decoded: in TTS
-- that took 16 s for a 198 KB set, the whole game frozen.
local setCache = { key = nil }
function setCards()
  if setCache.key ~= cubeKey then
    setCache = { key = cubeKey, pools = Booster.pools(CUBE_INFOS and CUBE_INFOS[cubeKey] or {}) }
  end
  return setCache
end

-- The deck's JSON for spawnObjectJSON: CUBE_DECKS[key] is the deck without its
-- cards, CUBE_CARDS[key] the cards' JSON (a deck written whole is used as it is).
function deckJson(key)
  local shell, cards = CUBE_DECKS and CUBE_DECKS[key], CUBE_CARDS and CUBE_CARDS[key]
  if shell == nil or cards == nil then return shell end
  return shell:sub(1, -2) .. ', "ContainedObjects": [' .. table.concat(cards, ", ") .. "]}"
end

-- Card i of a cube or set as JSON without its GUIDs (TTS gives the copy new ones).
-- The build writes "GUID" first in every card and state.
function cardCopyJson(key, i)
  local json = CUBE_CARDS and CUBE_CARDS[key] and CUBE_CARDS[key][i]
  return json and (json:gsub('"GUID": "%w+", ', ""))
end

-- A copy of a card's save data without its GUIDs (TTS gives the copy new ones).
function copyCardData(data)
  local copy = {}
  for k, v in pairs(data) do copy[k] = v end
  copy.GUID = nil
  if data.States then
    copy.States = {}
    for state, face in pairs(data.States) do
      local f = {}
      for k, v in pairs(face) do f[k] = v end
      f.GUID = nil
      copy.States[state] = f
    end
  end
  return copy
end

local function showCubePicker(color, open)
  cubePickerOpen[color] = open
  UI.setAttribute("cubePicker_" .. color, "active", open and "true" or "false")
end

-- Labels each seat's Cube button; hides the buttons once the draft starts (or
-- when the save has only one cube).
function updateCubeButtons()
  local show = #CUBES > 1 and draft ~= nil and not draft.started
  for _, color in ipairs(COLORS) do
    UI.setAttribute("cubeButton_" .. color, "text", cubeLabel(cubeKey))
    UI.setAttribute("cubeButton_" .. color, "active", show and "true" or "false")
    if not show and cubePickerOpen[color] then showCubePicker(color, false) end
  end
end

-- The Cube button (and the picker's Close button) toggle the picker.
function onCubeButton(player, _, id)
  local color = id:match("^cube%a+_(%a+)$")
  if color == nil or player.color ~= color then return end
  showCubePicker(color, not cubePickerOpen[color])
end

function onCubePick(player, _, id)
  local color, index = id:match("^cubePick_(%a+)_(%d+)$")
  if color == nil or player.color ~= color then return end
  showCubePicker(color, false)
  local choice = CUBES[tonumber(index)]
  if choice then switchCube(choice.key, color) end
end

-- Chooses another cube (only before the draft starts). No deck is spawned yet:
-- the chosen cube's deck comes onto the table at Start Draft (spawnCube), so
-- neither loading the save nor switching cubes makes TTS load a cube's sheets.
-- A deck already on the table (a save from before this) is removed.
function switchCube(key, color)
  if draft and draft.started then
    say(color, "The cube can't change once the draft has started.")
    return
  end
  if key == cubeKey or CUBE_DECKS == nil or CUBE_DECKS[key] == nil or spawningCube then return end
  if cube then cube.destruct() end
  cube = nil
  cubeGuid = CUBE_GUID
  cubeKey = key
  updateUI()
  local chosen = cubeEntry(key)
  if chosen and chosen.booster then
    broadcastToAll(color .. " chose " .. chosen.name .. ": a booster draft of its "
      .. ((chosen.kind or "play") == "play" and "play boosters." or (chosen.pack .. "-card boosters.")), { 0.6, 0.85, 1 })
  else
    broadcastToAll(color .. " chose the " .. (cubeName(key) or key) .. " (" .. (chosen and chosen.count or "?")
      .. " cards).", { 0.6, 0.85, 1 })
  end
end

-- Where the cube deck lies: the middle line, left of centre at the 1v1 table,
-- in the very middle of the four-player one (as the builder used to place it),
-- face down. CUBE_Y is its centre resting on the felt (seen in TTS).
CUBE_Y = 2.01
function cubeHome()
  return { x = PLAYERS > 2 and 0 or -6, y = CUBE_Y, z = 0 }, { x = 0, y = 180, z = 180 }
end

-- Puts the chosen cube's deck (CUBE_DECKS[cubeKey]) on the table, then calls
-- onReady. TTS starts loading its sheets now, not when the save loads.
function spawnCube(onReady)
  local data = deckJson(cubeKey)
  if data == nil then
    broadcastToAll("No deck for " .. tostring(cubeKey) .. " in this save; rebuild it.", { 1, 0.3, 0.3 })
    return
  end
  if spawningCube then return end
  spawningCube = true
  local position, rotation = cubeHome()
  spawnObjectJSON({
    json = data,
    position = position,
    rotation = rotation,
    callback_function = function(deck)
      spawningCube = false
      cube = deck
      cubeGuid = deck.getGUID()
      deck.interactable = false
      computeLayout()
      onReady()
    end,
  })
end

-- ---------------------------------------------------------------- privacy
-- TTS can lose a card's "invisible to" list when a player picks it up, moves
-- or flips it, so private cards are re-hidden on every pickup, drop and flip
-- (and again a few frames later, after TTS has finished its own handling).

-- Seat a card is private to, or nil if it is public.
function privateOwner(obj)
  if obj == nil or draft == nil then return nil end
  local id = obj.getGUID()
  for _, color in ipairs(COLORS) do
    if inList(draft.picks[color] or {}, id) and not playing then return color end
    if piles[color] and piles[color].sideboard == id then return color end
  end
  if building and isDeckCard(obj) then return seatAt(obj.getPosition()) end
  return nil
end

function rehide(obj, owner)
  owner = owner or privateOwner(obj)
  if owner == nil then return end
  obj.setInvisibleTo(othersThan(owner))
  Wait.frames(function()
    if obj ~= nil then obj.setInvisibleTo(othersThan(owner)) end
  end, 3)
end

-- Re-applies privacy to every card on the table (chat command "!hide").
function rehideAll()
  for _, o in ipairs(getObjects()) do
    local owner = privateOwner(o)
    if owner then o.setInvisibleTo(othersThan(owner)) end
  end
  layoutPacks(true)
end

function onObjectPickUp(color, obj)
  rehide(obj)
end

-- A double-faced card flipped to its other face becomes a new object.
function onObjectStateChange(obj, oldGuid)
  if draft then
    for _, color in ipairs(COLORS) do
      for i, id in ipairs(draft.picks[color] or {}) do
        if id == oldGuid then draft.picks[color][i] = obj.getGUID() end
      end
    end
  end
  local lists = { tutored }
  for _, color in ipairs(COLORS) do
    if owned[color] then
      table.insert(lists, owned[color].main)
      table.insert(lists, owned[color].side)
    end
  end
  for _, list in ipairs(lists) do
    for i, id in ipairs(list) do
      if id == oldGuid then list[i] = obj.getGUID() end
    end
  end
  rehide(obj)
  if playing then addPlayMenu(obj) end
end

function onObjectDrop(color, obj)
  rehide(obj)
  if playing and unDropped(color, obj) then return end -- (Contraptions to the scrapyard, peeled stickers onto cards)
  if building and stickerSheetDropped(color, obj) then return end -- (the sticker deck row re-lays itself)
  if not building or ready[color] or not inList(COLORS, color) or not isDeckCard(obj) then return end
  local sign = sideSign(color)
  local p = obj.getPosition()
  -- Dropped in the middle or on someone else's side: bring it back to your deck.
  if seatAt(p) ~= color then obj.setPosition({ x = worldX(color, -1), y = p.y, z = sign * DECK_TOP_Z }) end
  Wait.frames(function() layoutDeck(color, false) end, 2)
end

-- Cards dropped on each other must not merge into a pile while deck building
-- (the cube in the middle still takes cards back).
function tryObjectEnterContainer(container, obj)
  if isStickerSheet(obj) then return stickerMayEnter(container, obj) end
  if not isDeckCard(obj) then return true end
  -- A drafted card never goes into a bag: TTS deletes whatever enters an infinite bag (the
  -- EDH counter bags along the table's end), and an open corner black hole empties itself.
  -- Only a basic land may go back into a land bag while deck building.
  if container.type ~= "Deck" and container.type ~= "Card" then
    return building and cardInfo(obj).basic == true and (container.getGMNotes() or ""):find("^basic%-bag") ~= nil
  end
  -- During a game a player's own card never merges into the cube parked at the table's edge.
  if playing and container.getGUID() == cubeGuid then
    local route = routeOf(obj.getGUID())
    return route == nil or route == "cube"
  end
  if not building then return true end
  -- Booster Tutor picks go back into the cube when Next game starts the deck editor.
  if container.getGUID() == cubeGuid then return true end
  local owner = seatAt(obj.getPosition())
  if owner == nil then return true end
  return ready[owner] == true -- ready players' piles are grouped on purpose
end

-- ---------------------------------------------------------------- game test bot
-- "!gametest [n]" (or gameTest(n)) during a game: a bot takes each seat in
-- turn and checks the deck it saved in the deck editor came through (every
-- card of owned[color].main in its library, hand or on its side of the table,
-- nobody else's card in its library, the library face down, the sideboard
-- pile holding owned[color].side, 7 cards in hand at the start, a life
-- counter), then drags n cards (default 3) from hand onto its battlefield the
-- way a player does (pick up, move, drop), draws one with the Draw button's
-- function and untaps. It does not play Magic. While it runs, every event
-- handler is wrapped so a Lua error from TTS's own events is caught too; the
-- report goes to chat as counts and PASS / FAIL lines only (no card names:
-- hands stay private).

GAME_TEST_PLAY_D = 7     -- the bot drops cards this far from the middle line...
GAME_TEST_PLAY_U = -10   -- ...from this owner-relative x rightward
GAME_TEST_STEP = 2.6
GAME_TEST_COLS = 8       -- spots per row (u -10 .. 8.2), three rows toward the hand
GAME_TEST_SETTLE = 1.5   -- seconds TTS gets to settle the moves before the checks
GAME_TEST_HANDLERS = { "onObjectPickUp", "onObjectDrop", "onObjectSpawn", "onObjectLeaveContainer",
  "onObjectEnterContainer", "onObjectStateChange", "tryObjectEnterContainer", "onObjectEnterZone",
  "onObjectLeaveZone", "onPlayerAction" }

local gameTestErrors = nil  -- "where: error" lines while a test runs
gameTestReport = nil        -- the last report's lines (read by tests and draft-duel-live)

local function testCall(where, fn, ...)
  local ok, err = pcall(fn, ...)
  if not ok and gameTestErrors then table.insert(gameTestErrors, where .. ": " .. tostring(err)) end
  return ok
end

-- Wraps every event handler so its errors are recorded instead of lost; returns the undo.
local function catchHandlerErrors()
  local saved = {}
  for _, name in ipairs(GAME_TEST_HANDLERS) do
    local original = _G[name]
    if type(original) == "function" then
      saved[name] = original
      _G[name] = function(...)
        local ok, result = pcall(original, ...)
        if ok then return result end
        if gameTestErrors then table.insert(gameTestErrors, name .. ": " .. tostring(result)) end
        if name == "tryObjectEnterContainer" then return true end
        return nil
      end
    end
  end
  return function()
    for name, original in pairs(saved) do _G[name] = original end
  end
end

local function guidSet(list)
  local set = {}
  for _, g in ipairs(list or {}) do set[g] = true end
  return set
end

-- Where each of the seat's main-deck cards is now: library, hand, its side of the table, or missing;
-- foreign counts cards in its library that are not its deck's.
local function deckCensus(color)
  local mine = guidSet(owned[color] and owned[color].main)
  local census = { library = 0, hand = 0, table = 0, missing = 0, foreign = 0 }
  local seen = {}
  local lib = findLibrary(color)
  if lib and lib.type == "Deck" then
    for _, entry in ipairs(lib.getObjects()) do
      if mine[entry.guid] then
        census.library = census.library + 1
        seen[entry.guid] = true
      else
        census.foreign = census.foreign + 1
      end
    end
  elseif lib and lib.type == "Card" then
    if mine[lib.getGUID()] then
      census.library = 1
      seen[lib.getGUID()] = true
    else
      census.foreign = 1
    end
  end
  for _, pile in ipairs(unPiles(color)) do -- Attraction / Contraption deck, scrapyard: on its side of the table
    for _, entry in ipairs(pile.getObjects()) do
      if mine[entry.guid] and not seen[entry.guid] then
        census.table = census.table + 1
        seen[entry.guid] = true
      end
    end
  end
  for _, o in ipairs(Player[color].getHandObjects() or {}) do
    if mine[o.getGUID()] and not seen[o.getGUID()] then
      census.hand = census.hand + 1
      seen[o.getGUID()] = true
    end
  end
  for g in pairs(mine) do
    if not seen[g] then
      local o = getObjectFromGUID(g)
      if o and seatAt(o.getPosition()) == color then
        census.table = census.table + 1
      else
        census.missing = census.missing + 1
      end
    end
  end
  return census, lib
end

local function sideboardCount(color)
  local guid = piles[color] and piles[color].sideboard
  local pile = guid and getObjectFromGUID(guid) or nil
  if pile == nil then return 0 end
  if pile.type == "Deck" then return pile.getQuantity() end
  return 1
end

local function lifeCounter(color)
  for _, o in ipairs(getObjects()) do
    if o.type == "Counter" and o.getName() == color .. " life" then return o end
  end
  return nil
end

local function handCards(color)
  local out = {}
  for _, o in ipairs(Player[color].getHandObjects() or {}) do
    if o.type == "Card" then table.insert(out, o) end
  end
  return out
end

-- Checks the seat's deck as dealt; returns the failures and a counts line.
local function checkDeck(color, census, lib, atStart)
  local fails = {}
  local deckSize = #(owned[color] and owned[color].main or {})
  if deckSize < MIN_DECK and not bots[color] then table.insert(fails, "deck has " .. deckSize .. " cards") end
  if lib == nil then table.insert(fails, "no library found") end
  if census.missing > 0 then table.insert(fails, census.missing .. " deck cards missing") end
  if census.foreign > 0 then table.insert(fails, census.foreign .. " cards in the library are not this deck's") end
  if lib and lib.type == "Deck" then
    local z = lib.getRotation().z % 360
    if math.abs(z - 180) > 10 then table.insert(fails, "library is face up") end
  end
  local sideWanted = #(owned[color] and owned[color].side or {})
  local sideHave = sideboardCount(color)
  if sideHave ~= sideWanted then table.insert(fails, "sideboard pile holds " .. sideHave .. " of " .. sideWanted) end
  if atStart and census.hand ~= 7 then table.insert(fails, census.hand .. " cards in the opening hand") end
  if lifeCounter(color) == nil then table.insert(fails, "no life counter") end
  local counts = string.format("deck %d = library %d + hand %d + table %d, sideboard %d", deckSize,
    census.library, census.hand, census.table, sideHave)
  return fails, counts
end

-- A free card-sized spot on the seat's battlefield, row by row from GAME_TEST_PLAY_U / _D.
-- (Seen in TTS: a card dropped onto another card merges with it into a pile, like a player's would.)
local function freeSpot(color, card)
  for row = 0, 2 do
    for col = 0, GAME_TEST_COLS - 1 do
      local p = seatPoint(color, GAME_TEST_PLAY_U + col * GAME_TEST_STEP, GAME_TEST_PLAY_D + row * (L.h + 0.6),
        L.feltY + 1)
      if spotIsFree(p.x, p.z, card) then return p end
    end
  end
  return nil
end

-- Plays up to n cards from the seat's hand like a player dragging them: pick up, move, drop.
local function dragIntoPlay(color, n)
  local played = {}
  for i, card in ipairs(handCards(color)) do
    if i > n then break end
    local spot = freeSpot(color, card)
    if spot == nil then break end
    testCall("pick up", onObjectPickUp, color, card)
    card.setRotation({ x = 0, y = seatYaw(color), z = 0 })
    card.setPosition(spot)
    testCall("drop", onObjectDrop, color, card)
    table.insert(played, card.getGUID())
  end
  return played
end

-- The checks once the moves have settled.
local function checkPlayed(color, r)
  local fails = {}
  for _, g in ipairs(r.played) do
    local o = getObjectFromGUID(g)
    if o == nil then
      table.insert(fails, "a played card vanished (merged into a pile?)")
    elseif seatAt(o.getPosition()) ~= color or inSomeHand(o) then
      table.insert(fails, "a played card is not on the battlefield")
    elseif o.getLock() then
      table.insert(fails, "a played card is locked")
    end
  end
  local census = deckCensus(color)
  local drew = r.library > 0 and 1 or 0
  if census.hand ~= r.hand - #r.played + drew then
    table.insert(fails, string.format("hand has %d after playing %d and drawing %d (expected %d)", census.hand,
      #r.played, drew, r.hand - #r.played + drew))
  end
  if census.library ~= r.library - drew then
    table.insert(fails, string.format("library has %d after drawing %d (expected %d)", census.library, drew,
      r.library - drew))
  end
  if census.missing > 0 then table.insert(fails, census.missing .. " deck cards missing after playing") end
  return fails
end

-- Runs the bot for every seat in the game, then reports (and calls onDone(lines) if given).
function gameTest(n, onDone)
  n = n or 3
  if not playing or L == nil then
    gameTestReport = { "Game test: start a game first (Ready to play)." }
    printToAll(gameTestReport[1], { 1, 0.8, 0.3 })
    if onDone then onDone(gameTestReport) end
    return
  end
  gameTestErrors = {}
  local restore = catchHandlerErrors()
  local results = {}
  for _, color in ipairs(PLAY) do
    local census, lib = deckCensus(color)
    -- The opening hand is only checked before anything has left it.
    local atStart = census.table == 0 and census.library + census.hand == #(owned[color] and owned[color].main or {})
      and not (mulligans and mulligans[color])
    local fails, counts = checkDeck(color, census, lib, atStart)
    local played = dragIntoPlay(color, n)
    testCall("draw", drawCard, color)
    testCall("untap", untapAll, color)
    results[color] = { fails = fails, counts = counts, played = played, hand = census.hand, library = census.library }
  end
  Wait.time(function()
    local lines, allPass = {}, true
    for _, color in ipairs(PLAY) do
      local r = results[color]
      for _, f in ipairs(checkPlayed(color, r)) do table.insert(r.fails, f) end
      local ok = #r.fails == 0
      allPass = allPass and ok
      table.insert(lines, string.format("%s %s: %s; dragged %d into play, drew 1%s", ok and "PASS" or "FAIL", color,
        r.counts, #r.played, ok and "" or (" -- " .. table.concat(r.fails, "; "))))
    end
    restore()
    local errors = gameTestErrors
    gameTestErrors = nil
    for _, e in ipairs(errors) do table.insert(lines, "LUA ERROR " .. e) end
    local passed = allPass and #errors == 0
    table.insert(lines, 1, string.format("Game test (game %d): %s, %d Lua errors", gameNumber or 1,
      passed and "every seat PASS" or "FAILED", #errors))
    gameTestReport = lines
    for i, line in ipairs(lines) do
      local color = { 1, 0.7, 0.4 }
      if line:find("^PASS") or (i == 1 and passed) then color = { 0.5, 1, 0.5 } elseif i == 1 then color = { 1, 0.4, 0.4 } end
      printToAll(line, color)
    end
    if onDone then onDone(lines) end
  end, GAME_TEST_SETTLE)
end

-- ---------------------------------------------------------------- events

function onResetView(player)
  frameCamera(player.color)
end

function onPlayerChangeColor(color)
  Wait.frames(function() frameCamera(color) end, 5)
end

-- The 1v1 save drafts pick-from-5 (DraftCore); more seats run the queue draft.
function newDraft(first)
  if PLAYERS > 2 then
    local set = boosterSet()
    return QueueDraft.new({ colors = DRAFT_ORDER, packSize = set and set.pack or DRAFT.pack, picksPerTurn = DRAFT.picks,
                            syncRounds = DRAFT.sync, cpus = CPU_SEATS })
  end
  return DraftCore.new({ colors = COLORS, picksPerPlayer = 48, firstStarter = first })
end

function onStartClicked(player)
  if draft == nil then return end
  if draft.started then return end
  if not inList(COLORS, player.color) and not player.host then
    say(player.color, "Sit at " .. SEAT_NAMES .. " to start the draft.")
    return
  end
  if cube == nil then
    -- The save carries no cube deck (its sheets made loading hang): bring it now.
    broadcastToAll("Bringing out " .. (cubeName(cubeKey) or "the cube") .. "...", { 0.6, 0.85, 1 })
    spawnCube(function() onStartClicked(player) end)
    return
  end
  -- Measure now: onLoad's delayed layout may not have run yet (seen in TTS), and the
  -- cube has settled onto the table by the time anyone presses Start.
  computeLayout()
  local first = COLORS[math.random(1, #COLORS)]
  local needed = #DRAFT_ORDER * newDraft(first).picksPerPlayer
  if PLAYERS > 2 and not boosterSet() and cube.getQuantity() < needed then
    broadcastToAll("The " .. (cubeName(cubeKey) or "cube") .. " has " .. cube.getQuantity() .. " cards; this draft deals "
      .. needed .. ". Choose a bigger cube.", { 1, 0.3, 0.3 })
    return
  end
  local seated, empty = {}, {}
  for _, color in ipairs(COLORS) do
    table.insert(Player[color].seated and seated or empty, color)
  end
  bots, botColors = {}, {}
  restoreUnState(nil) -- no sticker sheets opened yet
  if DRAFT.order then
    -- The eight-player pod: only the players who sat down take part; CPUs fill
    -- every other place, with the players spread evenly round the pod.
    if #seated == 0 then
      broadcastToAll("Sit at " .. SEAT_NAMES .. " to start the draft.", { 1, 0.8, 0.3 })
      return
    end
    setPod(QueueDraft.pod(seated, #DRAFT.order))
    if #empty > 0 then
      broadcastToAll(table.concat(empty, ", ") .. (#empty == 1 and " is" or " are")
        .. " empty and sitting out: CPUs take the other places in the pod.", { 1, 0.8, 0.3 })
    end
  else
    for _, color in ipairs(empty) do
      bots[color] = true
      broadcastToAll(color .. " seat is empty, so a bot will draft random cards for it.", { 1, 0.8, 0.3 })
    end
  end
  for _, color in ipairs(CPU_SEATS) do bots[color] = true end
  draft = newDraft(first)
  cube.shuffle()
  if #CPU_SEATS > 0 then
    broadcastToAll("Drafting " .. draftLabel() .. " with " .. #DRAFT_ORDER .. " drafters ("
      .. #CPU_SEATS .. " CPUs between the players: " .. table.concat(DRAFT_ORDER, ", ") .. "). Everyone opens a pack of "
      .. draft.packSize .. " and takes " .. draft.picksPerTurn .. " card at a time; pass left for pack 1, right for "
      .. "pack 2, left for pack 3. The next pack opens when everyone has finished the last one.", { 0.6, 0.85, 1 })
  elseif PLAYERS > 2 then
    broadcastToAll("Drafting " .. draftLabel() .. ". Everyone opens a pack of "
      .. draft.packSize .. ": take " .. draft.picksPerTurn .. " cards, then it joins the next player's queue "
      .. "(left in rounds 1 and 3, right in round 2). Packs passed to you wait face-down beside yours.",
      { 0.6, 0.85, 1 })
  else
    broadcastToAll("Drafting " .. draftLabel() .. ". " .. first
      .. " starts pack 1. Starting player alternates every pack.", { 0.6, 0.85, 1 })
  end
  for _, color in ipairs(COLORS) do frameCamera(color) end
  runActions(draft:start())
end

function onSave()
  if draft == nil then return "" end
  local botList = {}
  for color in pairs(bots) do table.insert(botList, color) end
  return JSON.encode({ draft = draft:serialize(), bots = botList, botColors = botColors,
                       ready = ready, piles = piles, playing = playing, firstPlayer = firstPlayer,
                       booster = booster, owned = owned, tutored = tutored, gameNumber = gameNumber,
                       mats = mats, cubeKey = cubeKey, cubeGuid = cubeGuid, boards = boards,
                       looks = looks, mulligans = mulligans, bottomOwed = bottomOwed, un = unState() })
end

function onLoad(saved)
  math.randomseed(os.time())
  pickable, laidOut = {}, {} -- buttons are not saved: layoutPacks puts them back

  local data = nil
  if saved and saved ~= "" then
    local ok, decoded = pcall(function() return JSON.decode(saved) end)
    if ok then data = decoded end
  end
  if data and data.draft then
    if data.draft.kind == "queue" then
      draft = QueueDraft.restore(data.draft)
      setPod(draft.colors) -- who sat down at Start Draft
    else
      draft = DraftCore.restore(data.draft)
    end
    bots = {}
    for _, color in ipairs(data.bots or {}) do bots[color] = true end
    botColors = data.botColors or {}
    ready = data.ready or {}
    piles = data.piles or {}
    playing = data.playing == true
    firstPlayer = data.firstPlayer
    booster = data.booster
    owned = data.owned or {}
    tutored = data.tutored or {}
    gameNumber = data.gameNumber or 1
    mats = data.mats or {}
    cubeKey = data.cubeKey
    cubeGuid = data.cubeGuid or CUBE_GUID
    boards = data.boards or {}
    looks = data.looks or {}
    mulligans = data.mulligans or {}
    bottomOwed = data.bottomOwed or {}
    restoreUnState(data.un)
  else
    draft = newDraft(nil)
  end
  if PLAYERS > 2 then UI.setAttribute("statusPanel", "width", "1180") end -- four seats' pick counts
  if CUBES_JSON then CUBES = JSON.decode(CUBES_JSON) or {} end
  if cubeKey == nil and CUBES[1] then cubeKey = CUBES[1].key end -- a fresh save starts on the first cube
  cube = getObjectFromGUID(cubeGuid)
  if cube then cube.interactable = false end

  BASIC_LANDS = {}
  if BASIC_LANDS_JSON then BASIC_LANDS = JSON.decode(BASIC_LANDS_JSON) or {} end
  if MATS_JSON then MATS = JSON.decode(MATS_JSON) or {} end
  loadZones()

  Wait.frames(function()
    computeLayout()
    placeZones()
    -- Playmats are saved with the table; interactable is not, so reapply it.
    for color, m in pairs(mats) do
      local tile = getObjectFromGUID(m.guid)
      if tile then
        fitPlaymat(tile, color)
        -- Also heals a save made while a mat covered the cards.
        whenMatLoaded(m.guid, function() liftOntoPlaymat(color) end)
      else
        mats[color] = nil
      end
    end
    updateMatButtons()
    refreshBoards()
    for _, color in ipairs(COLORS) do placeDice(color) end
    -- Buttons, menus and visibility are not kept across a reload: reapply them.
    layoutPacks(true)
    for _, color in ipairs(PLAY) do
      for _, id in ipairs(draft.picks[color]) do
        local card = getObjectFromGUID(id)
        if card then
          card.setInvisibleTo(othersThan(color))
          card.setLock(false)
        end
      end
    end
    if playing then
      layoutBooster()
      addPlayMenus()
      layoutLooks()
      updateUI()
      for _, color in ipairs(COLORS) do frameCamera(color) end
    elseif draft.finished then
      startDeckBuilding(false)
    else
      updateUI()
      for _, color in ipairs(COLORS) do frameCamera(color) end
      if draft.started then promptPicker() end
    end
  end, 10)
end

-- ---------------------------------------------------------------- four players
-- The four-player save (SEATS_JSON with four seats, as at the MTG EDH table:
-- White and Red along the -z edge, Green and Blue along the +z edge) gives each
-- seat a quarter of the table, about 44 wide, centred SEAT_X from the middle.
-- Everything above works in owner-relative u / d, so only the sizes that must
-- fit the narrower quarter change here. Draft: the 16-card pack in two rows of
-- 8, the queued packs as face-down stacks to the owner's right, the 12 x 4 pick
-- grid behind. Deck editor: deck columns left of the seat's centre, sideboard
-- right of it. The 38-wide playmat and its zone board come from the builder
-- (SEATS_JSON mat_w, ZONES_JSON).
if PLAYERS > 2 then
  PACK_SCALE = 1.1
  PACK_GAP = 0.35
  PACK_COLS = 8
  PACK_ROW_Z = 3.3
  PACK_ROW_STEP = 4.4      -- a card (3.37 deep at 1.1x) plus its Draft button below it
  PICK_GRID_Z = 11.6
  DRAFT_CAMERA_Z = 10
  CAMERA_DISTANCE = 27
  AREAS.main.u0 = -15.8    -- 9 columns: u -15.8 .. -0.2
  SIDE_SPLIT_U = 1.6
  AREAS.side.u0 = 3.4      -- 9 columns: u 3.4 .. 15.8
  BUILD_CAMERA_DISTANCE = 32
  TOKEN_U_MAX = 20.5
  CUBE_PARK_X = 42.5       -- the left end of the middle line, clear of the booster row and the mats
end
