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
--
-- A "slots" pack (the Un-sets) lists its slots: { { "rare", 1 }, { "common", 8 },
-- { "contraption", 2 }, { "land", 1 }, ... }. "rare" is a rare or mythic as above,
-- "land" a basic (common lands come in the common slots), "contraption" / "attraction" one of the cards with
-- that slot (GMNotes slot), of a rarity weighted like a wildcard. Those cards only
-- come in their own slot.
--
-- Variants: cards sharing a group (GMNotes group: Unstable's "3a".."3d", Unfinity's
-- Attractions with different lights) are one booster card. Only the group's first
-- card is in the pools; once drawn, one of the group is chosen at random.
-- Sticker sheets (slot "sticker") are never in a pack: Booster.sticker draws one.

Booster = {}

Booster.SIZE = 14
Booster.MYTHIC_CHANCE = 8      -- 1 in this many rare slots is a mythic (when the set has mythics)
Booster.WILDCARD = { { "common", 42 }, { "uncommon", 42 }, { "rare", 14 }, { "mythic", 2 } }

-- Pools of card indices by slot from infos (one { rarity, land, basic } per card, in deck order).
function Booster.pools(infos)
  local pools = { common = {}, uncommon = {}, rare = {}, mythic = {}, land = {}, all = {},
                  contraption = {}, attraction = {}, sticker = {}, variants = {}, rarity = {},
                  basic = {}, commonAll = {} } -- basic / commonAll: a "slots" pack's land and common slots
  local firstOf = {} -- variant group -> its first card
  for i, info in ipairs(infos) do
    local group = info.group
    if group and group ~= 0 and firstOf[group] then
      table.insert(pools.variants[firstOf[group]], i)
    elseif info.slot == "sticker" then
      table.insert(pools.sticker, i)
    else
      if group and group ~= 0 then
        firstOf[group] = i
        pools.variants[i] = { i }
      end
      pools.rarity[i] = info.rarity
      local landSlot = info.basic or (info.land and info.rarity == "common")
      if info.slot and pools[info.slot] then
        table.insert(pools[info.slot], i) -- Contraptions / Attractions: only in their own slot
      else
        table.insert(pools.all, i)
        if landSlot then
          table.insert(pools.land, i)
        elseif pools[info.rarity] then
          table.insert(pools[info.rarity], i)
        end
        if info.basic then
          table.insert(pools.basic, i)
        elseif info.rarity == "common" then
          table.insert(pools.commonAll, i) -- common lands too: an Un-set's land slot is a basic
        end
      end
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

-- The cards of a slot pool (Contraptions, Attractions) of one rarity, weighted like a wildcard
-- (the whole pool when it has none of that rarity).
local function ofRarity(pools, pool, rng)
  local rarity = weighted(Booster.WILDCARD, rng)
  local out = {}
  for _, i in ipairs(pool) do
    if pools.rarity[i] == rarity then table.insert(out, i) end
  end
  return #out > 0 and out or pool
end

-- A variant group's first card stands for the group: one of its cards at random.
local function variantOf(pools, i, rng)
  local group = pools.variants and pools.variants[i]
  if group == nil or #group < 2 then return i end
  return group[rng(#group)]
end

-- The card indices of one pack (kind "play", the default, "classic", or "slots" with its
-- slots list), rare first, land last.
function Booster.open(pools, rng, kind, slots)
  local taken, pack = {}, {}
  local function add(pool, fallback)
    local i = draw(pool, taken, rng) or draw(fallback or pools.all, taken, rng)
    if i then table.insert(pack, i) end
  end
  local function addRare()
    local rare = pools.rare
    if #pools.mythic > 0 and (#rare == 0 or rng(Booster.MYTHIC_CHANCE) == 1) then rare = pools.mythic end
    add(rare)
  end
  local function finish()
    for k, i in ipairs(pack) do pack[k] = variantOf(pools, i, rng) end
    return pack
  end
  if kind == "slots" and slots then
    for _, slot in ipairs(slots) do
      local name, count = slot[1], slot[2] or 1
      for _ = 1, count do
        if name == "rare" then
          addRare()
        elseif name == "land" then
          add(#pools.basic > 0 and pools.basic or pools.land)
        elseif name == "common" then
          add(pools.commonAll)
        elseif name == "contraption" or name == "attraction" then
          local pool = pools[name] or {}
          add(#pool > 0 and ofRarity(pools, pool, rng) or pools.common, #pool > 0 and pool or nil)
        else
          add(pools[name] or pools.common)
        end
      end
    end
    return finish()
  end
  addRare()
  if kind == "classic" then
    for _ = 1, 3 do add(pools.uncommon) end
    for _ = 1, 11 do add(pools.common) end
    return finish()
  end
  for _ = 1, 2 do
    local rarity = weighted(Booster.WILDCARD, rng)
    add(#pools[rarity] > 0 and pools[rarity] or pools.common)
  end
  for _ = 1, 3 do add(pools.uncommon) end
  for _ = 1, 7 do add(pools.common) end
  add(#pools.land > 0 and pools.land or pools.common)
  return finish()
end

-- One sticker sheet's index (Unfinity: every pack holds one), or nil for a set without them.
function Booster.sticker(pools, rng)
  if pools.sticker == nil or #pools.sticker == 0 then return nil end
  return pools.sticker[rng(#pools.sticker)]
end
