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

local function logging()
  local _, kind = IsInInstance()
  if kind == "party" and not LoggingCombat() then
    C_CVar.SetCVar("advancedCombatLogging", "1")
    LoggingCombat(true)
  end
end

for _, ev in ipairs({ "PLAYER_ENTERING_WORLD", "PLAYER_EQUIPMENT_CHANGED", "BAG_UPDATE_DELAYED", "PLAYER_LOGOUT", "ZONE_CHANGED_NEW_AREA" }) do
  f:RegisterEvent(ev)
end
f:SetScript("OnEvent", function(_, ev)
  if ev == "PLAYER_ENTERING_WORLD" or ev == "ZONE_CHANGED_NEW_AREA" then logging() end
  if not InCombatLockdown() then scan() end
end)
