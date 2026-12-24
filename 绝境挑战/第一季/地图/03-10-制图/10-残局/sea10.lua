assert(GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED")==20260410)
local v=PlayersVisibility[0]
for x=30,45 do for y=17,18 do
 local p=Map.GetPlot(x,y)
 if not v:IsRevealed(x,y) then
  v:ChangeVisibilityCount(p:GetIndex(),1)
  v:ChangeVisibilityCount(p:GetIndex(),-1)
 end
end end
