-- BotDrafter: how CPU seats pick in the eight-player booster draft.
-- No Tabletop Simulator API in here, so it can be unit tested outside the game.
--
-- A CPU takes its first RANDOM_PICKS (2) cards at random; the color identity of
-- those picks becomes its colors. If they gave it fewer than two colors (an
-- artifact, a colorless land), its next colored picks add colors until it has
-- two. From then on it prefers cards inside its colors:
--   on-color colored card  weight ON_COLOR   (3)
--   colorless card / land  weight COLORLESS  (2; lands use their color identity)
--   off-color, colors open weight OPEN       (1: still fits within two colors)
--   off-color              weight 0
-- and picks at random by weight, so CPUs stay in their lane without all taking
-- the same card. If nothing in the pack scores, it takes any card at random.
-- Colors are strings of WUBRG letters ("" = colorless), from the cards' GMNotes.
--
-- A Magic set ranked from 17lands (its cards' GMNotes carry "pick", the card's
-- place in the set's stack rank: 1 = best, near 0 = worst; see ratings.py)
-- is drafted by the stack instead: a CPU takes the card worth most, worth being
-- its pick score times a color factor (RANKED; picks 1-2 ignore colors, so it
-- opens on the best card in the pack):
--   on-color 1, colorless 0.8, off-color but colors open 0.6, off-color 0.2
-- so it stays in its lane but still takes a bomb over an on-color filler.
-- Ties go at random. A pack with no scored card falls back to the weights above.
--
-- Before any of that, a bot never passes the Power Nine, Sol Ring or Mana Crypt
-- (MUST_TAKE, best first): if its pack holds one it takes it, even on picks 1-2,
-- and only passes one when the pack holds two (it takes the better). The card
-- still counts toward its colors like any other pick.

BotDrafter = {}

BotDrafter.MUST_TAKE = {
  "Black Lotus", "Ancestral Recall", "Time Walk", "Mox Sapphire", "Mox Jet", "Mox Ruby", "Mox Pearl",
  "Mox Emerald", "Timetwister", "Mana Crypt", "Sol Ring",
}

-- Index of the best MUST_TAKE card among names (the pack's card names, in order), or nil.
function BotDrafter.mustTake(names)
  for _, wanted in ipairs(BotDrafter.MUST_TAKE) do
    for i, name in ipairs(names) do
      if name == wanted then return i end
    end
  end
  return nil
end

BotDrafter.RANDOM_PICKS = 2
BotDrafter.TARGET_COLORS = 2
BotDrafter.ON_COLOR = 3
BotDrafter.COLORLESS = 2
BotDrafter.OPEN = 1
BotDrafter.RANKED = { [3] = 1, [2] = 0.8, [1] = 0.6, [0] = 0.2 } -- color weight -> factor on a pick score

local ORDER = "WUBRG"

local function letters(colors)
  local set = {}
  for c in (colors or ""):gmatch("[WUBRG]") do set[c] = true end
  return set
end

local function asString(set)
  local out = ""
  for i = 1, #ORDER do
    local c = ORDER:sub(i, i)
    if set[c] then out = out .. c end
  end
  return out
end

-- The colors a CPU follows after taking a card of cardColors as its pickNumber-th pick.
function BotDrafter.colorsAfter(current, pickNumber, cardColors)
  local set = letters(current)
  local card = letters(cardColors)
  if pickNumber <= BotDrafter.RANDOM_PICKS then
    for c in pairs(card) do set[c] = true end
    return asString(set)
  end
  if #(current or "") >= BotDrafter.TARGET_COLORS then return current end
  local union = {}
  for c in pairs(set) do union[c] = true end
  for c in pairs(card) do union[c] = true end
  if #asString(union) <= BotDrafter.TARGET_COLORS then return asString(union) end
  return asString(set)
end

-- How much a CPU following botColors wants a card of cardColors on its pickNumber-th pick.
function BotDrafter.weight(botColors, pickNumber, cardColors)
  if pickNumber <= BotDrafter.RANDOM_PICKS then return 1 end
  local card = letters(cardColors)
  local mine = letters(botColors)
  if next(card) == nil then return BotDrafter.COLORLESS end
  local inside = true
  local union = {}
  for c in pairs(mine) do union[c] = true end
  for c in pairs(card) do
    if not mine[c] then inside = false end
    union[c] = true
  end
  if inside then return BotDrafter.ON_COLOR end
  if #(botColors or "") < BotDrafter.TARGET_COLORS and #asString(union) <= BotDrafter.TARGET_COLORS then
    return BotDrafter.OPEN
  end
  return 0
end

-- What a card with pick score pick (17lands stack rank, nil = unranked) and
-- colors cardColors is worth to a CPU following botColors on its pickNumber-th pick.
function BotDrafter.value(botColors, pickNumber, cardColors, pick)
  if pick == nil then return 0 end
  if pickNumber <= BotDrafter.RANDOM_PICKS then return pick end
  return pick * BotDrafter.RANKED[BotDrafter.weight(botColors, pickNumber, cardColors)]
end

-- Index of the card to take. cards: { colorString, ... } (the pack, in order);
-- picks: { pickScore or false, ... } for a ranked set (nil otherwise);
-- random(n) returns 1..n (math.random in game, a fixed sequence in tests).
function BotDrafter.choose(botColors, pickNumber, cards, random, picks)
  random = random or math.random
  if picks then
    local best, ties = 0, {}
    for i, colors in ipairs(cards) do
      local v = BotDrafter.value(botColors, pickNumber, colors, picks[i] or nil)
      if v > best then
        best, ties = v, { i }
      elseif v == best and v > 0 then
        ties[#ties + 1] = i
      end
    end
    if #ties > 0 then return ties[#ties == 1 and 1 or random(#ties)] end
  end
  local total = 0
  local weights = {}
  for i, colors in ipairs(cards) do
    weights[i] = BotDrafter.weight(botColors, pickNumber, colors)
    total = total + weights[i]
  end
  if #cards == 0 then return nil end
  if total == 0 then return random(#cards) end
  local roll = random(total)
  for i, w in ipairs(weights) do
    roll = roll - w
    if roll <= 0 then return i end
  end
  return #cards
end
