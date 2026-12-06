MPlusCoachDB = MPlusCoachDB or {}
local f = CreateFrame("Frame")

local function scan()
  local name, realm = UnitFullName("player")
  if not name then return end
  realm = realm or GetNormalizedRealmName() or ""
  local items = {}
  local function add(link, where)
    if not link then return end
    local id, _, _, equipLoc = C_Item.GetItemInfoInstant(link)
    if not id or not equipLoc or equipLoc == "" or equipLoc == "INVTYPE_NON_EQUIP_IGNORE" or equipLoc == "INVTYPE_BAG" then return end
    local ilvl = C_Item.GetDetailedItemLevelInfo(link) or 0
    local iname = C_Item.GetItemInfo(link) or ""
    items[#items + 1] = table.concat({ where, equipLoc, id, ilvl, (iname:gsub("[|\"\\]", "")) }, "|")
  end
  for slot = 1, 17 do add(GetInventoryItemLink("player", slot), "E") end
  for bag = 0, 5 do
    for slot = 1, C_Container.GetContainerNumSlots(bag) do
      add(C_Container.GetContainerItemLink(bag, slot), "B")
    end
  end
  MPlusCoachDB[name .. "-" .. realm] = { time = time(), items = items }
end

-- Обмен аксессуарами с группой: если у других игроков тоже стоит M+ Coach, аддоны вне боя
-- передают друг другу надетые аксессуары и аксессуары в сумках. Программа видит их после /reload.
local PREFIX = "MPCoach"
C_ChatInfo.RegisterAddonMessagePrefix(PREFIX)
local lastSend = 0

local function trinkets()
  local out = {}
  local function add(link, where)
    if not link or #out >= 12 then return end
    local id, _, _, equipLoc = C_Item.GetItemInfoInstant(link)
    if id and equipLoc == "INVTYPE_TRINKET" then
      out[#out + 1] = where .. "," .. id .. "," .. (C_Item.GetDetailedItemLevelInfo(link) or 0)
    end
  end
  add(GetInventoryItemLink("player", 13), "E")
  add(GetInventoryItemLink("player", 14), "E")
  for bag = 0, 5 do
    for slot = 1, C_Container.GetContainerNumSlots(bag) do
      add(C_Container.GetContainerItemLink(bag, slot), "B")
    end
  end
  return table.concat(out, ";")
end

local function share(force)
  if InCombatLockdown() or not IsInGroup() then return end
  if not force and GetTime() - lastSend < 30 then return end
  lastSend = GetTime()
  local chan = IsInGroup(LE_PARTY_CATEGORY_INSTANCE) and "INSTANCE_CHAT" or "PARTY"
  pcall(C_ChatInfo.SendAddonMessage, PREFIX, "T1:" .. trinkets(), chan)
end

local function receive(msg, sender)
  if not sender or msg:sub(1, 3) ~= "T1:" then return end
  local me = UnitName("player")
  if sender == me or sender:match("^" .. me .. "%-") then return end
  if not sender:find("-", 1, true) then sender = sender .. "-" .. (GetNormalizedRealmName() or "") end
  local items = {}
  for where, id, ilvl in msg:sub(4):gmatch("([EB]),(%d+),(%d+)") do
    local iname = C_Item.GetItemInfo(tonumber(id)) or ""
    items[#items + 1] = table.concat({ where, "INVTYPE_TRINKET", id, ilvl, (iname:gsub("[|\"\\]", "")) }, "|")
  end
  MPlusCoachDB[sender] = { time = time(), items = items, party = true }
end

local function logging()
  local _, kind = IsInInstance()
  if kind == "party" and not LoggingCombat() then
    C_CVar.SetCVar("advancedCombatLogging", "1")
    LoggingCombat(true)
  end
end

for _, ev in ipairs({ "PLAYER_ENTERING_WORLD", "PLAYER_EQUIPMENT_CHANGED", "BAG_UPDATE_DELAYED", "PLAYER_LOGOUT", "ZONE_CHANGED_NEW_AREA", "GROUP_ROSTER_UPDATE", "CHAT_MSG_ADDON" }) do
  f:RegisterEvent(ev)
end
f:SetScript("OnEvent", function(_, ev, ...)
  if ev == "CHAT_MSG_ADDON" then
    local prefix, msg, _, sender = ...
    if prefix == PREFIX then receive(msg, sender) end
    return
  end
  if ev == "PLAYER_ENTERING_WORLD" or ev == "ZONE_CHANGED_NEW_AREA" then logging() end
  if not InCombatLockdown() then
    scan()
    share(ev == "GROUP_ROSTER_UPDATE" or ev == "PLAYER_ENTERING_WORLD")
  end
end)
