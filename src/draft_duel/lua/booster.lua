-- Booster: opens a play booster from a Magic set (the eight-player save's set formats).
-- No Tabletop Simulator API in here, so it can be unit tested outside the game.
--
-- A set's deck holds one copy of each card; its cards' GMNotes give rarity,
-- land and basic. A pack is 14 cards (Booster.SIZE), like a play booster's
-- playable cards:
--   1 rare or mythic (mythic MYTHIC_CHANCE of the time, 1 in 8)
--   2 wildcards       (any rarity, WILDCARD weights)
--   3 uncommons
--   7 commons         (the 7th stands in for the special-guest / List slot)
--   1 land            (one of the set's basics or common lands: those only come in this slot,
--                      or a set with many common lands opens packs of lands)
-- No card appears twice in one pack; a rarity the set lacks is filled from the
-- rest of the set, so a pack always has SIZE cards (sets smaller than that excepted).
-- The pack lists the rare first and the land last, like opening one.
--
-- A "classic" pack (sets from before play boosters, such as Beta) is 15 cards:
-- 1 rare (or mythic, as above), 3 uncommons and 11 commons; no land slot, so
-- the set's basics never come in it.

Booster = {}

Booster.SIZE = 14
Booster.MYTHIC_CHANCE = 8      -- 1 in this many rare slots is a mythic (when the set has mythics)
Booster.WILDCARD = { { "common", 42 }, { "uncommon", 42 }, { "rare", 14 }, { "mythic", 2 } }

-- Pools of card indices by slot from infos (one { rarity, land, basic } per card, in deck order).
function Booster.pools(infos)
  local pools = { common = {}, uncommon = {}, rare = {}, mythic = {}, land = {}, all = {} }
  for i, info in ipairs(infos) do
    table.insert(pools.all, i)
    local landSlot = info.basic or (info.land and info.rarity == "common")
    if landSlot then
      table.insert(pools.land, i)
    elseif pools[info.rarity] then
      table.insert(pools[info.rarity], i)
    end
  end
  return pools
end

-- rng(m) returns a whole number 1..m (math.random in the game).
local function weighted(choices, rng)
  local total = 0
  for _, c in ipairs(choices) do total = total + c[2] end
  local roll = rng(total)
  for _, c in ipairs(choices) do
    roll = roll - c[2]
    if roll <= 0 then return c[1] end
  end
  return choices[#choices][1]
end

-- A random index from pool not already taken (nil if every card in it is taken).
local function draw(pool, taken, rng)
  local free = {}
  for _, i in ipairs(pool) do
    if not taken[i] then table.insert(free, i) end
  end
  if #free == 0 then return nil end
  local i = free[rng(#free)]
  taken[i] = true
  return i
end

Booster.CLASSIC_SIZE = 15

-- The card indices of one pack (kind "play", the default, or "classic"), rare first, land last.
function Booster.open(pools, rng, kind)
  local taken, pack = {}, {}
  local function add(pool)
    local i = draw(pool, taken, rng) or draw(pools.all, taken, rng)
    if i then table.insert(pack, i) end
  end
  local rare = pools.rare
  if #pools.mythic > 0 and (#rare == 0 or rng(Booster.MYTHIC_CHANCE) == 1) then rare = pools.mythic end
  add(rare)
  if kind == "classic" then
    for _ = 1, 3 do add(pools.uncommon) end
    for _ = 1, 11 do add(pools.common) end
    return pack
  end
  for _ = 1, 2 do
    local rarity = weighted(Booster.WILDCARD, rng)
    add(#pools[rarity] > 0 and pools[rarity] or pools.common)
  end
  for _ = 1, 3 do add(pools.uncommon) end
  for _ = 1, 7 do add(pools.common) end
  add(#pools.land > 0 and pools.land or pools.common)
  return pack
end
