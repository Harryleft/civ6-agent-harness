from civ_mcp.lua._helpers import native_integer
import re

from civ_mcp.lua.models import CongressReviewFact, CongressVoteEvidence


BALLOT_REVIEW_LUA = """
local function ballotInteger(value, lo, hi)
    return type(value)=="number" and value>=lo and value<=hi and value==math.floor(value)
end
local function reviewTarget(targetType, raw)
    if targetType=="PlayerType" then
        local player = tonumber(raw)
        if ballotInteger(player,0,63) then return "P:"..player end
    elseif type(raw)=="string" and raw:match("^[%w_%-]+$") then
        return "K:"..raw
    end
end
local function congressFavor(owner)
    local ok, favor = pcall(function()
        if UI.IsGameCoreBusy()~=false then return nil end
        return Players[owner]:GetFavor()
    end)
    if ok and ballotInteger(favor,0,2147483647) then return favor end
end
local function winningRule(row)
    local definition = GameInfo.Resolutions[row.Type]
    local target = reviewTarget(row.TargetType,row.ChosenThing)
    if not definition or not target or type(row.ChosenOption)~="string"
        or definition.Effect1Description==definition.Effect2Description then return nil end
    local option = row.ChosenOption==definition.Effect1Description and 1
        or (row.ChosenOption==definition.Effect2Description and 2 or nil)
    if option then return {option=option,target=target} end
end
local function borderRuleInstance(owner)
    local ok, instance = pcall(function()
        local instances = GameEffects.GetModifiers()
        assert(type(instances)=="table")
        local found=false
        for _, id in pairs(instances) do
            local definition=GameEffects.GetModifierDefinition(id)
            assert(type(definition)=="table" and type(definition.Id)=="string")
            if definition.Id=="NO_CULTURE_BORDER_EXPANSION" then
                local active=GameEffects.GetModifierActive(id)
                assert(type(active)=="boolean")
                if active then
                    local player=GameEffects.GetObjectsPlayerId(GameEffects.GetModifierOwner(id))
                    assert(ballotInteger(player,0,63))
                    if player==owner then
                        assert(found==false and ballotInteger(id,0,2147483647))
                        found=id
                    end
                end
            end
        end
        return found
    end)
    if ok then return instance end
end
local function activeRules(wc, owner)
    local ok, active, turns = pcall(function()
        local data, meeting = wc:GetResolutions(owner), wc:GetMeetingStatus()
        assert(type(data)=="table" and type(meeting)=="table" and ballotInteger(meeting.TurnsLeft,0,2147483646))
        local rows, seen = {}, {}
        for key, row in pairs(data) do
            if key~="Stage" then
                assert(type(row)=="table" and ballotInteger(row.Type,-2147483648,4294967295))
                local id = tostring(row.Type)
                assert(not seen[id]); seen[id]=true
                if row.IsNew==true or row.IsNew==1 then rows[id]=winningRule(row) end
            end
        end
        return rows, meeting.TurnsLeft+1
    end)
    if ok then return active, turns end
end
-- Request Aid can omit Sender from GetReview. Match only a unique
-- self-request in the original agenda, including disabled alternatives.
local function aidRequests(proposals)
    local requests = {}
    for _, proposal in ipairs(proposals) do
        local p = proposal.data
        if p.TypeName=="WC_EMERGENCY_REQUEST_AID" and p.Target>=0 then
            local unique = requests[p.Target]==nil and p.Sender==p.Target
            requests[p.Target] = unique and ballotInteger(p.EmergencyType,-2147483648,2147483647)
                and p.EmergencyType or false
        end
    end
    return requests
end
local function ballotReview(wc, owner, baseline, requests)
    local ok, review = pcall(function() return wc:GetReview(owner) end)
    if not ok or type(review)~="table" then return {} end
    local function localVote(votes, proposal, targetType)
        assert(type(votes)=="table","Missing player selections")
        local found = false
        local playerField = proposal and "PlayerType" or "PlayerID"
        for _, vote in pairs(votes) do
            local player = tonumber(vote[playerField])
            assert(ballotInteger(player,0,63))
            if player==owner then
                assert(found==false)
                local count = vote.Votes
                assert(ballotInteger(count,proposal and -2147483647 or 0,2147483647))
                local option = vote.OptionChosen
                if proposal then option = count>0 and 1 or (count<0 and 2 or 0) end
                -- During voting GetReview may already contain a local slot with no votes.
                -- A zero baseline proves a later positive count changed, never a final vote.
                if baseline and not proposal and count==0 then
                    option=0
                else
                    assert(ballotInteger(option,proposal and 0 or 1,2),
                        "Invalid vote option "..tostring(option).." for count "..count)
                end
                found = {option=option,count=math.abs(count),
                    target=not proposal and reviewTarget(targetType,vote.ResolutionTarget) or nil}
            end
        end
        return found
    end
    local knownRes, resolutions, rules = pcall(function()
        assert(type(review.Resolutions)=="table","Resolution review unavailable")
        local rows, winners = {}, {}
        for key, row in pairs(review.Resolutions) do
            if key~="Stage" then
                assert(type(row)=="table" and ballotInteger(row.Type,-2147483648,4294967295))
                -- GetReview uses a database index. GetResolutions and our requests use the hash.
                local definition=GameInfo.Resolutions[row.Type]
                assert(definition and ballotInteger(definition.Hash,-2147483648,4294967295),"Unknown review resolution")
                assert(row.Type==definition.Index or row.Type==definition.Hash,"Resolution identity mismatch")
                local id = tostring(definition.Hash)
                assert(rows[id]==nil,"Duplicate review resolution")
                rows[id] = localVote(row.PlayerSelections,false,row.TargetType)
                winners[id] = winningRule(row) or false
            end
        end
        return rows, winners
    end)
    local knownProp, proposals = pcall(function()
        assert(type(review.Discussions)=="table")
        local rows = {}
        for _, category in pairs(review.Discussions) do
            assert(type(category)=="table" and type(category.ProposalsOfType)=="table")
            for _, row in pairs(category.ProposalsOfType) do
                assert(type(row)=="table" and type(row.TypeName)=="string" and row.TypeName~=""
                    and (row.Sender==nil or ballotInteger(row.Sender,-1,63)))
                local target,sender=row.Target,row.Sender
                if row.TargetPlayer~=nil then
                    assert(target==nil or target==row.TargetPlayer)
                    target=row.TargetPlayer
                    -- Generic competitions omit the -1 sender in the results.
                    if sender==nil and target==-1 then sender=-1 end
                    if row.TypeName=="WC_EMERGENCY_REQUEST_AID" and sender==nil
                        and requests[target] and requests[target]==row.EmergencyType then
                        sender=target
                    end
                end
                assert(ballotInteger(target,-1,63))
                local id = row.TypeName .. "_" .. target .. "_" .. (sender~=nil and sender or "NONE")
                assert(rows[id]==nil)
                rows[id] = localVote(row.PlayerVotes,true)
            end
        end
        return rows
    end)
    return {resolution=knownRes and resolutions or nil,proposal=knownProp and proposals or nil,
        rules=knownRes and rules or nil, resolutionError=not knownRes and tostring(resolutions) or nil}
end
local function recordBallot(q, prior, item)
    local kind, key = item.pref.kind, item.pref.key
    local before
    if prior[kind] then before = prior[kind][key] or false end
    q.ballots[#q.ballots+1] = {kind=kind,key=key,option=item.pref.o,count=item.count,before=before,
        target=item.targetKey,ruleType=item.ruleType,metrics=congressMetricSample(item.ruleType,q.owner)}
end
local function printBallotReview(wc, owner)
    if wc:IsInSession()~=false or congressStage(Game.GetCurrentTurnSegment(),false)~="NONE"
        or type(__civmcp_wc_ballots)~="table" then return end
    local turn, civ, seed = Game.GetCurrentGameTurn(), PlayerConfigurations[owner]:GetCivilizationTypeName(),
        GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED")
    local active, turns = activeRules(wc,owner)
    local border
    for _, q in pairs(__civmcp_wc_ballots) do
        if q.borderBefore~=nil then border=borderRuleInstance(owner); break end
    end
    if Game.GetLocalPlayer()~=owner or Game.GetCurrentGameTurn()~=turn
        or PlayerConfigurations[owner]:GetCivilizationTypeName()~=civ
        or GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED")~=seed
        or wc:IsInSession()~=false or congressStage(Game.GetCurrentTurnSegment(),false)~="NONE" then return end
    local records, slots, requests = {}, {}, {}
    for _, stage in ipairs({"STAGE1","STAGE2"}) do
        local q = __civmcp_wc_ballots[stage]
        if q and q.owner==owner and q.civ==civ and q.seed==seed and turn>=q.turn and turn<=q.turn+1 then
            records[#records+1] = {stage=stage,request=q}
            for target, emergency in pairs(q.aidRequests or {}) do
                requests[target] = requests[target]==nil and emergency or false
            end
            for _, ballot in ipairs(q.ballots) do
                local key = ballot.kind .. "|" .. ballot.key
                slots[key] = (slots[key] or 0) + 1
            end
        end
    end
    local current = ballotReview(wc,owner,false,requests)
    for _, record in ipairs(records) do
        local q = record.request
        if q.favorCost~=nil then
            print("WC_DEBIT|"..q.token.."|"..record.stage.."|"..q.favorCost.."|"
                ..(q.favorBefore or "?").."|"..(q.favorAfter or "?"))
        end
        for _, ballot in ipairs(q.ballots) do
            local key = ballot.kind .. "|" .. ballot.key
            local observed = current[ballot.kind] and current[ballot.kind][ballot.key]
            local option, count = "?", "?"
            if slots[key]==1 and observed and ballot.before~=nil and (ballot.before==false
                or observed.option~=ballot.before.option or observed.count~=ballot.before.count) then
                option, count = observed.option, observed.count
            end
            print("WC_BALLOT|"..record.request.token.."|"..record.stage.."|"..ballot.kind.."|"..ballot.key.."|"
                ..ballot.option.."|"..ballot.count.."|"..option.."|"..count)
            if ballot.kind=="resolution" then
                local target = "?"
                if slots[key]==1 and observed and observed.target and ballot.before~=nil
                    and (ballot.before==false or ballot.before.count==0 or (ballot.before.target and
                        (observed.target~=ballot.before.target or observed.option~=ballot.before.option
                            or observed.count~=ballot.before.count))) then
                    target=observed.target
                end
                print("WC_TARGET|"..q.token.."|"..record.stage.."|"..ballot.key.."|"
                    ..(ballot.target or "?").."|"..target)
                local rule = active and active[ballot.key]
                local winner = current.rules and current.rules[ballot.key]
                local before = q.priorRules and q.priorRules[ballot.key]
                if slots[key]==1 and rule and winner and rule.option==winner.option and rule.target==winner.target
                    and q.priorRules and (before==nil or (before and
                        (before.option~=winner.option or before.target~=winner.target))) then
                    print("WC_RULE|"..q.token.."|"..record.stage.."|"..ballot.key.."|"
                        ..rule.option.."|"..rule.target.."|"..turns)
                    printCongressMetrics(q,record.stage,ballot,rule,owner,function()
                        return Game.GetLocalPlayer()==owner and Game.GetCurrentGameTurn()==turn
                            and PlayerConfigurations[owner]:GetCivilizationTypeName()==civ
                            and GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED")==seed
                            and wc:IsInSession()==false and congressStage(Game.GetCurrentTurnSegment(),false)=="NONE"
                    end)
                    if ballot.ruleType=="WC_RES_BORDER_CONTROL" and rule.option==2 and rule.target=="P:"..owner then
                        local instance="?"
                        if type(border)=="number" and q.borderBefore~=nil and border~=q.borderBefore then instance=border end
                        print("WC_EFFECT|"..q.token.."|"..record.stage.."|"..ballot.key.."|"..instance)
                    end
                else
                    print("WC_RULE|"..q.token.."|"..record.stage.."|"..ballot.key.."|?|?|?")
                end
            end
        end
    end
end
"""


def parse_ballot_review(lines: list[str], tokens: set[str]) -> list[CongressVoteEvidence]:
    ballots: dict[tuple[str, ...], CongressVoteEvidence] = {}
    conflicting: set[tuple[str, ...]] = set()
    for line in lines:
        fields = line.split("|")
        if len(fields) < 5 or fields[0] != "WC_BALLOT" or fields[1] not in tokens:
            continue
        _, token, stage, kind, key = fields[:5]
        if stage not in {"STAGE1", "STAGE2"} or kind not in {"resolution", "proposal"} or not key:
            continue
        slot = token, stage, kind, key
        if len(fields) != 9 or slot in ballots:
            conflicting.add(slot)
            continue
        try:
            option, count, seen_option, seen_count = fields[5:]
            expected = (native_integer(option, minimum=1, maximum=2), native_integer(count, minimum=1, maximum=2147483647))
            observed = None if (seen_option, seen_count) == ("?", "?") else (
                native_integer(seen_option, minimum=0 if kind == "proposal" else 1, maximum=2),
                native_integer(seen_count, minimum=0, maximum=2147483647),
            )
        except ValueError:
            conflicting.add(slot)
            continue
        result = "UNKNOWN" if observed is None else "RECORDED" if observed == expected else "MISMATCH"
        ballots[slot] = CongressVoteEvidence(stage, kind, key, expected, observed, result)
    return [evidence for slot, evidence in ballots.items() if slot not in conflicting]


def _target_key(value: str) -> str | None:
    if re.fullmatch(r"K:[A-Za-z0-9_-]+", value):
        return value
    if value.startswith("P:"):
        return "P:" + str(native_integer(value[2:], minimum=0, maximum=63))
    if value == "?":
        return None
    raise ValueError("Malformed Congress target key")


def parse_review_facts(lines: list[str], tokens: set[str]) -> list[CongressReviewFact]:
    facts = {}
    seen = set()
    for line in lines:
        tag, *parts = line.split("|")
        if tag not in {"WC_TARGET", "WC_DEBIT", "WC_RULE", "WC_EFFECT"} or len(parts) < 3:
            continue
        token, stage, *fields = parts
        if token not in tokens or stage not in {"STAGE1", "STAGE2"}:
            continue
        key = "" if tag == "WC_DEBIT" else fields.pop(0)
        slot = tag, token, stage, key
        if slot in seen:
            facts.pop(slot, None)
            continue
        seen.add(slot)
        try:
            if tag == "WC_TARGET":
                expected, observed = map(_target_key, fields)
                status = "UNKNOWN" if None in (expected, observed) else "MATCH" if observed == expected else "MISMATCH"
                details = {"expected": expected, "observed": observed}
            elif tag == "WC_DEBIT":
                cost, before, after = fields
                cost = native_integer(cost, minimum=0, maximum=2147483647)
                before, after = (None if value == "?" else native_integer(value, minimum=0, maximum=2147483647)
                                 for value in (before, after))
                debit = None if None in (before, after) else before - after
                status = "UNKNOWN" if debit is None else "MATCH" if debit == cost else "MISMATCH"
                details = {"planned": cost, "before": before, "after": after, "observed_debit": debit}
            elif tag == "WC_RULE":
                option, target, turns = fields
                if (option, target, turns) == ("?", "?", "?"):
                    status, details = "UNKNOWN", {}
                else:
                    target_key = _target_key(target)
                    if not target_key:
                        raise ValueError("Active rule lacks a target")
                    status = "ACTIVE"
                    details = {"option": native_integer(option, minimum=1, maximum=2), "target": target_key,
                               "turns": native_integer(turns, minimum=1, maximum=2147483647)}
            else:
                instance, = fields
                if instance == "?":
                    status, details = "UNKNOWN", {}
                else:
                    status = "OBSERVED"
                    details = {"modifier": "NO_CULTURE_BORDER_EXPANSION",
                               "instance": native_integer(instance, minimum=0, maximum=2147483647)}
        except (ValueError, TypeError):
            continue
        facts[slot] = CongressReviewFact(stage, tag.removeprefix("WC_").lower(), key, status, details)
    return [
        fact for (tag, token, stage, key), fact in facts.items()
        if tag != "WC_EFFECT" or (
            (rule := facts.get(("WC_RULE", token, stage, key))) is not None and rule.status == "ACTIVE")
    ]
