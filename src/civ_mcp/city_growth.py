from civ_mcp.lua._helpers import SENTINEL
from civ_mcp.lua.query_support import json_query_header, read_city_report


def build_query(city_id=None, *, evidence=False):
    if city_id is not None and (type(city_id) is not int or city_id < 0):
        raise ValueError('city_id must be a nonnegative full city ID')
    header = json_query_header(precise_numbers=True)
    return header + f'\nlocal wanted={city_id if city_id is not None else -1}\nlocal evidence={str(evidence).lower()}\n' + r'''
local cities=A();local found=false;local observed={}
local ok,err=pcall(function()
 for _,city in p:GetCities():Members() do
  local id=city:GetID()
  if wanted<0 or id==wanted then
   assert(integer(id) and id>=0 and not observed[id] and city:GetOwner()==me,'OWN_CITY_SCOPE_MISMATCH')
   observed[id]=true;found=true
   local g=city:GetGrowth();local c={city_id=id,name=Locale.Lookup(city:GetName()),owner=me}
   local prefix='city.'..id..'.'
   local function n(key,fn)
    local value=readTyped(prefix..key,fn,'number')
    if value~=NULL then
     if key=='population' and (not integer(value) or value<=0)
      or key=='growth_threshold' and value<=0
      or (key=='turns_until_growth' or key=='turns_until_starvation') and (not integer(value) or value< -1)
     then value=missing(prefix..key) end
    end
    c[key]=value;return value
   end
   n('population',function()return city:GetPopulation()end)
   n('food_yield',function()return city:GetYield(GameInfo.Yields.YIELD_FOOD.Index)end)
   n('food_surplus',function()return g:GetFoodSurplus()end)
   n('food_stored',function()return g:GetFood()end)
   n('growth_threshold',function()return g:GetGrowthThreshold()end)
   n('turns_until_growth',function()return g:GetTurnsUntilGrowth()end)
   n('turns_until_starvation',function()return g:GetTurnsUntilStarvation()end)
   n('housing',function()return g:GetHousing()end)
   n('amenities',function()return g:GetAmenities()end)
   n('amenities_needed',function()return g:GetAmenitiesNeeded()end)
   n('happiness_growth_percent',function()return g:GetHappinessGrowthModifier()end)
   n('happiness_nonfood_yield_percent',function()return g:GetHappinessNonFoodYieldModifier()end)
   n('housing_growth_multiplier',function()return g:GetHousingGrowthModifier()end)
   n('occupation_growth_multiplier',function()return g:GetOccupationGrowthModifier()end)
   n('loyalty_growth_multiplier',function()return g:GetLoyaltyGrowthModifier()end)
   n('other_growth_fraction',function()return g:GetOtherGrowthModifier()end)
   n('overall_growth_multiplier',function()return g:GetOverallGrowthModifier()end)
   c.occupied=readTyped(prefix..'occupied',function()return city:IsOccupied()end,'boolean')
   if c.turns_until_growth~=NULL and c.turns_until_starvation~=NULL and
      c.turns_until_growth>=0 and c.turns_until_starvation>=0 then
    c.turns_until_growth=missing(prefix..'turns_until_growth')
    c.turns_until_starvation=missing(prefix..'turns_until_starvation')
   end
   local function difference(a,b)if type(a)=='number'and type(b)=='number'then return a-b end;return NULL end
   c.derived={food_consumption=difference(c.food_yield,c.food_surplus),
    food_remaining=difference(c.growth_threshold,c.food_stored),
    housing_headroom=difference(c.housing,c.population),amenities_balance=difference(c.amenities,c.amenities_needed)}
   if c.derived.food_consumption~=NULL and c.derived.food_consumption<0 then
    c.derived.food_consumption=missing(prefix..'food_consumption')
   end
   c.derived.growth_food_per_turn=NULL
   if type(c.turns_until_growth)=='number'and c.turns_until_growth>=0 and type(c.food_surplus)=='number'and c.food_surplus>0 and type(c.overall_growth_multiplier)=='number'then
    c.derived.growth_food_per_turn=c.food_surplus*c.overall_growth_multiplier
   elseif type(c.food_surplus)=='number'and c.food_surplus<=0 then c.derived.growth_food_per_turn=c.food_surplus end
   if evidence then
    local function components(group,methods)
     local values={}
     for _,spec in ipairs(methods) do
      local key,method=spec[1],spec[2]
      values[key]=readTyped(prefix..group..'.'..key,function()return g[method](g)end,'number')
     end
     return values
    end
    c.housing_sources=components('housing_sources',{
     {'water','GetHousingFromWater'},{'buildings','GetHousingFromBuildings'},
     {'improvements','GetHousingFromImprovements'},{'districts','GetHousingFromDistricts'},
     {'civics','GetHousingFromCivics'},{'great_people','GetHousingFromGreatPeople'},
     {'starting_era','GetHousingFromStartingEra'},{'great_works','GetHousingFromGreatWorks'}})
    c.amenity_sources=components('amenity_sources',{
     {'luxuries','GetAmenitiesFromLuxuries'},{'entertainment','GetAmenitiesFromEntertainment'},
     {'civics','GetAmenitiesFromCivics'},{'great_people','GetAmenitiesFromGreatPeople'},
     {'city_states','GetAmenitiesFromCityStates'},{'religion','GetAmenitiesFromReligion'},
     {'national_parks','GetAmenitiesFromNationalParks'},{'starting_era','GetAmenitiesFromStartingEra'},
     {'improvements','GetAmenitiesFromImprovements'},{'governors','GetAmenitiesFromGovernors'},
     {'districts','GetAmenitiesFromDistricts'},{'natural_wonders','GetAmenitiesFromNaturalWonders'},
     {'traits','GetAmenitiesFromTraits'}})
    c.amenity_losses=components('amenity_losses',{
     {'war_weariness','GetAmenitiesLostFromWarWeariness'},{'bankruptcy','GetAmenitiesLostFromBankruptcy'}})
    c.source_basis='native CitySupport components; housing/amenity units, loss getters retain native sign; no complete additive reconciliation implied'
    c.yield_tooltips={}
    for _,kind in ipairs({'FOOD','PRODUCTION','GOLD','SCIENCE','CULTURE','FAITH'})do
     c.yield_tooltips[kind]=read('city.'..id..'.tooltip.'..kind,function()return city:GetYieldToolTip(GameInfo.Yields['YIELD_'..kind].Index)end)
    end
    c.housing_advice=read('city.'..id..'.housing_advice',function()return city:GetHousingAdvice()end)
    c.amenity_advice=read('city.'..id..'.amenity_advice',function()return city:GetAmenityAdvice()end)
   end
   cities[#cities+1]=c
  end
 end
 for _,city in p:GetCities():Members() do
  local id=city:GetID()
  if wanted<0 or id==wanted then
   assert(observed[id] and city:GetOwner()==me,'Owned cities changed during growth scan')
   observed[id]=nil
  end
 end
 assert(next(observed)==nil,'Owned city disappeared during growth scan')
end)
table.sort(cities,function(a,b)return a.city_id<b.city_id end)
local stable=queryWorldStable()
local valid=ok and stable and (wanted<0 or found)
local result={schema_version=1,status=valid and (#unknown==0 and 'ready'or 'partial')or 'unknown',
 identity={player_id=me or NULL,turn=turn or NULL,seed=seed or NULL,civilization=civ or NULL},cities=valid and cities or NULL,
 unknown_fields=unknown,scope='current owned cities; one InGame read, not atomic'}
if not ok then result.error=tostring(err)elseif not stable then result.error='World identity incomplete or changed during read'elseif wanted>=0 and not found then result.error='Owned city ID not found'end
print('PUBLIC_REPORT|'..encode(result))
''' + f'print({SENTINEL!r})'


def brief(data):
    def num(v):
        return 'unknown' if v is None else str(v)
    lines=[f"City growth: {data['status']} | {data.get('identity')}"]
    for c in data.get('cities') or []:
        d=c['derived']
        lines += [f"{c['name']} [id:{c['city_id']}] pop {num(c['population'])}; native growth {num(c['turns_until_growth'])}t, starvation {num(c['turns_until_starvation'])}t (-1 = not currently predicted; null = unknown).",
            f"  Food: yield {num(c['food_yield'])}, consumption {num(d['food_consumption'])} (yield-surplus), surplus {num(c['food_surplus'])}; stored {num(c['food_stored'])}/{num(c['growth_threshold'])}; effective growth food/t {num(d['growth_food_per_turn'])} (UI progress calculation; native turns take precedence).",
            f"  Housing {num(c['housing'])}, headroom {num(d['housing_headroom'])}; amenities {num(c['amenities'])}, needed {num(c['amenities_needed'])}, balance {num(d['amenities_balance'])}.",
            f"  Native growth: overall x{num(c['overall_growth_multiplier'])}; housing x{num(c['housing_growth_multiplier'])}; loyalty x{num(c['loyalty_growth_multiplier'])}; occupation x{num(c['occupation_growth_multiplier'])}, occupied {c['occupied']}; happiness {num(c['happiness_growth_percent'])}%; other fraction {num(c['other_growth_fraction'])}.",
            f"  Native happiness non-food yield adjustment: {num(c['happiness_nonfood_yield_percent'])}% (not the entire city yield modifier)."]
    if data.get('error'):lines.append(data['error'])
    if data.get('unknown_fields'):lines.append('Unknown: '+', '.join(data['unknown_fields']))
    lines.append('Components are not a universal product; no action recommendation. --view structured retains fields; --view evidence adds housing/amenity source components, six native yield tooltips and advice.')
    return '\n'.join(lines)


async def read_context(game, city_id=None, view='brief'):
    return await read_city_report(game, city_id, view, build=build_query, brief=brief, payload_key="cities")
