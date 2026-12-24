assert(GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED")==20260410)
local tm=Game.GetTradeManager()
for _,c in Players[0]:GetCities():Members() do
 for _,d in Players[4]:GetCities():Members() do
  local path=tm:GetTradeRoutePath(0,c:GetID(),4,d:GetID())
  print("path",Locale.Lookup(c:GetName()),Locale.Lookup(d:GetName()),path and #path)
 end
end
