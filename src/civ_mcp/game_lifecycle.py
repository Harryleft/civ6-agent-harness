from __future__ import annotations

import asyncio
import glob
import json
import logging
import os
import sys
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from civ_mcp import lua as lq
from civ_mcp.connection import GameConnection, LuaError, LuaStateUnavailable
from civ_mcp.lua._helpers import SENTINEL
from civ_mcp.lua._query_lib import LUA_INT
from civ_mcp.submission import complete_submission, continue_submission, enter_submission, observe_submission

log = logging.getLogger(__name__)
SAVE_CONFIRM_TIMEOUT = 10.0
SAVE_POLL_INTERVAL = 0.2
INFORMATION_POPUPS = (
    "TechCivicCompletedPopup", "NaturalWonderPopup", "NaturalDisasterPopup", "WonderBuiltPopup",
    "EraCompletePopup", "HistoricMoments", "MomentPopup", "ProjectBuiltPopup", "RockBandPopup", "RockBandMoviePopup",
)
_SAVE_REFUSALS = {
    "MCP_SAVE_UNAVAILABLE": "Error: Native save operation or completion event unavailable; no save submitted.",
    "MCP_SAVE_TERMINAL": "Error: GAME_OVER|Saving is unavailable at the confirmed terminal boundary; no save submitted. Keep the last confirmed checkpoint and terminal evidence.",
    "MCP_SAVE_STATE_UNAVAILABLE": "Error: SAVE_STATE_UNAVAILABLE|Native terminal state unavailable; no save submitted.",
    "MCP_SAVE_UI_UNAVAILABLE": "Error: SAVE_UI_UNAVAILABLE|Native popup visibility unavailable; no save submitted.",
}
_filesystem_save_names: list[str] = []


@dataclass(frozen=True)
class NativeTransition:
    status: Literal["confirmed", "not_submitted", "submitted", "unknown"]
    message: str
    submitted: bool | None = None
    code: str | None = None


def _state_index(conn: GameConnection, *names: str) -> int | None:
    for name in names:
        matches = [idx for idx, found in conn.lua_states.items() if found == name]
        if matches:
            return matches[0] if len(matches) == 1 else None
    return None


def _lua_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def clear_save_listing() -> None:
    _filesystem_save_names.clear()


def listed_save_name(index: int) -> str | None:
    return _filesystem_save_names[index - 1] if 1 <= index <= len(_filesystem_save_names) else None


def _path_fingerprint(path):
    try:
        st = path.stat()
        return (st.st_mtime_ns, st.st_size, st.st_ino)
    except FileNotFoundError:
        return None


_CLOSE_REFUSALS = {
    "CONTEXT_UNKNOWN", "IDENTITY_UNKNOWN", "WORLD_UNKNOWN", "QUEUED_UNKNOWN",
    "QUEUED_SESSION", "SESSION_UNKNOWN", "OPEN_SESSION", "DEAL_UNKNOWN",
    "PENDING_DEAL", "SESSION_READ_UNKNOWN", "NATIVE_CLOSE_UNAVAILABLE",
}

# Closing the UI may release a waiting turn. Match the player and world, not
# the turn number, and never invoke Close again to obtain a lost receipt.
_DIPLOMACY_CLOSE = """
local function report(status,detail)
 print("DIPLO_CLEANUP|"..token.."|"..status.."|"..detail)
end
local function scope()
 if ContextPtr:GetID()~="DiplomacyActionView" then return nil,"CONTEXT_UNKNOWN" end
 local me=Game.GetLocalPlayer()
 if not integer(me) or me<0 or me>63 or not Players[me] then return nil,"IDENTITY_UNKNOWN" end
 local civ,seed=PlayerConfigurations[me]:GetCivilizationTypeName(),GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED")
 if type(civ)~="string" or not civ:match("^CIVILIZATION_[A-Z0-9_]+$") or not integer(seed) then return nil,"WORLD_UNKNOWN" end
 return me.."|"..civ.."|"..string.format("%.0f",seed),me
end
local function noPending(me)
 local queued=DiplomacyManager.HasQueuedSession(me)
 if type(queued)~="boolean" then return false,"QUEUED_UNKNOWN" end
 if queued then return false,"QUEUED_SESSION" end
 for o=0,63 do
  if o~=me and Players[o] then
   local sid=DiplomacyManager.FindOpenSessionID(me,o)
   if sid~=nil and (not integer(sid) or sid< -1) then return false,"SESSION_UNKNOWN" end
   if sid and sid>=0 then return false,"OPEN_SESSION" end
   local deal=DealManager.HasPendingDeal(me,o)
   if type(deal)~="boolean" then return false,"DEAL_UNKNOWN" end
   if deal then return false,"PENDING_DEAL" end
  end
 end
 return true
end
local function refuse(detail) report(confirming and "UNKNOWN" or "NOT_SUBMITTED",detail) end
local known,world,me=pcall(scope)
if not known or not world then refuse(known and me or "WORLD_UNKNOWN");return end
local receipt=__civmcp_diplo_close
if confirming then
 if type(receipt)~="table" or receipt.token~=token or receipt.done~=true or receipt.invalid then
  report("UNKNOWN","NATIVE_CALLBACK_NOT_CONFIRMED");return
 end
 if receipt.scope~=world then receipt.invalid=true;report("UNKNOWN","SCOPE_CHANGED");return end
end
local ok,safe,reason=pcall(noPending,me)
if not ok or not safe then refuse(ok and reason or "SESSION_READ_UNKNOWN");return end
if not confirming then
 if type(Close)~="function" then refuse("NATIVE_CLOSE_UNAVAILABLE");return end
 local stable,now=pcall(scope)
 if not stable or now~=world then refuse("WORLD_UNKNOWN");return end
 receipt={token=token,scope=world,done=false}
 __civmcp_diplo_close=receipt
 local called,result=pcall(Close)
 if not called or result==false then report("UNKNOWN","NATIVE_CLOSE_FAILED");return end
 receipt.done=true
end
local okA,safeA=pcall(noPending,me)
local okH,hidden=pcall(function() return ContextPtr:IsHidden() end)
local okP,proc=pcall(UI.IsProcessingMessages)
local okS,now=pcall(scope)
if (okS and now~=world) or __civmcp_diplo_close~=receipt or receipt.token~=token or receipt.scope~=world then
 receipt.invalid=true
end
if okS and not receipt.invalid and receipt.done==true and okA and safeA and okH and hidden==true and okP and proc==false then
 report("CONFIRMED","NATIVE_CLOSE_RETURNED;hidden=true;ui_processing=false")
else report("UNKNOWN","POST_CLOSE_NOT_CONFIRMED") end
"""


class DiplomacyViewCleanup:
    def __init__(self) -> None:
        self.token: str | None = None
        self._scope_invalid = False
        self.journal_id: int | None = None

    def invalidate_scope(self) -> None:
        if self.pending:
            self._scope_invalid = True

    @property
    def pending(self) -> bool:
        return self.token is not None

    def _retire(self, status: Literal["confirmed", "not_submitted"], message: str) -> NativeTransition:
        complete_submission(self.journal_id)
        self.token = None
        return NativeTransition(status, message)

    async def close(self, conn: GameConnection, *, journal_id: int | None = None) -> NativeTransition:
        if self._scope_invalid:
            return NativeTransition("unknown", "Diplomacy UI cleanup unknown: world changed; only explicit protected replacement can retire this attempt.")
        confirming = self.pending
        if confirming:
            observe_submission(self.journal_id)
        token = self.token or uuid.uuid4().hex
        source = (f'-- DIPLOMACY_NATIVE_CLOSE\nlocal token, confirming = {json.dumps(token)}, {str(confirming).lower()}\n'
                  + LUA_INT + _DIPLOMACY_CLOSE + f'\nprint("{SENTINEL}")')
        if not confirming:
            if journal_id is None:
                self.journal_id = enter_submission()
            else:
                continue_submission(journal_id)
                self.journal_id = journal_id
        self.token = token
        try:
            lines = await conn.execute_in_named_state("DiplomacyActionView", source)
        except LuaStateUnavailable as exc:
            msg = f"Diplomacy UI cleanup: {exc}"
            return NativeTransition("unknown", msg) if confirming else self._retire("not_submitted", msg)
        except (OSError, TimeoutError, LuaError) as exc:
            return NativeTransition("unknown", f"Diplomacy UI cleanup unknown: {exc}; no callback was replayed.")
        rows = [line.split("|") for line in lines if line.startswith("DIPLO_CLEANUP|")]
        if len(rows) != 1 or len(rows[0]) != 4 or rows[0][1] != token:
            return NativeTransition("unknown", "Diplomacy UI cleanup unknown: no valid native receipt; no callback was replayed.")
        _, _, status, detail = rows[0]
        if status == "CONFIRMED" and detail == "NATIVE_CLOSE_RETURNED;hidden=true;ui_processing=false":
            return self._retire("confirmed", f"Diplomacy UI cleanup confirmed: {detail}")
        if status == "NOT_SUBMITTED" and not confirming and detail in _CLOSE_REFUSALS:
            return self._retire("not_submitted", f"Diplomacy UI cleanup not submitted: {detail}; inspect pending diplomacy/trades.")
        return NativeTransition("unknown", f"Diplomacy UI cleanup unknown: {detail}; use dismiss_popup only to confirm this callback, or explicit recovery.")


@dataclass
class PopupAttempt:
    token: str | None = None
    context: str = "InGame"
    scope_invalid: bool = False
    journal_id: int | None = None

    def arm(self, context: str) -> str:
        self.context, self.token, self.scope_invalid = context, uuid.uuid4().hex, False
        return self.token

    async def confirm(self, conn: GameConnection) -> dict | None:
        observe_submission(self.journal_id)
        if self.token is None or self.scope_invalid:
            return None
        token = self.token
        source = (
            f'-- POPUP_RECEIPT_READ\nlocal r = __civmcpPopupReceipt\nif r and r.token == "{token}" then local st = r.status\n'
            f'  if st == "callback_returned" then local ok, h = pcall(function() return ContextPtr:GetID() == {json.dumps(self.context)} and ContextPtr:IsHidden() == true end); if ok and h then st = "closed" end\n'
            f'  elseif st == "batch_waiting" then local ok, cl = pcall(function() for _, n in ipairs(r.controls) do local c = ContextPtr:LookUpControl("/InGame/" .. n); if not c or c:IsHidden() ~= true then return false end end; return true end); if ok and cl then st = "batch_dismissed" end end\n'
            f'  if st then print("POPUP_RECEIPT|" .. r.token .. "|" .. st) end end\nprint("{SENTINEL}")'
        )
        try:
            async with asyncio.timeout(5.0):
                if self.context == "InGame":
                    lines = await conn.execute_write(source)
                else:
                    if (index := _state_index(conn, self.context)) is None:
                        return None
                    lines = await conn.execute_in_state(index, source)
        except (OSError, TimeoutError, LuaError):
            return None
        rows = [line.split("|") for line in lines if line.startswith("POPUP_RECEIPT|")]
        submitted = {"closed": True, "hidden_before": False, "batch_dismissed": True,
                     "batch_returned": None, "callback_returned": True, "batch_waiting": True}
        if len(rows) != 1 or len(rows[0]) != 3 or rows[0][1] != token or rows[0][2] not in submitted:
            return None
        return {"request_id": token, "context": self.context, "status": rows[0][2], "submitted": submitted[rows[0][2]]}


async def visible_information_popups(conn: GameConnection) -> list[str] | None:
    names = ", ".join(json.dumps(n) for n in INFORMATION_POPUPS)
    lines = await conn.execute_write(
        f'-- INFORMATION_POPUPS\nlocal known = true\n'
        f'for _, name in ipairs({{{names}}}) do local ok, vis = pcall(function() local c = ContextPtr:LookUpControl("/InGame/" .. name); if c == nil then return false end; local hidden = c:IsHidden(); assert(type(hidden)=="boolean"); return not hidden end); '
        f'if not ok then known = false elseif vis then print("INFORMATION_POPUPS|VISIBLE|" .. name) end end\n'
        f'print(known and "INFORMATION_POPUPS|DONE" or "INFORMATION_POPUPS|UNKNOWN"); print("{lq.SENTINEL}")'
    )
    if lines and lines[-1] == lq.SENTINEL:
        lines = lines[:-1]
    if not lines or lines[-1] != "INFORMATION_POPUPS|DONE":
        return None
    visible = []
    for line in lines[:-1]:
        if not line.startswith("INFORMATION_POPUPS|VISIBLE|"):
            return None
        name = line.split("|", 2)[2]
        if name not in INFORMATION_POPUPS or name in visible:
            return None
        visible.append(name)
    return visible


def _native_popup_close(name: str, token: str) -> str:
    cb = "OnClose" if name == "TechCivicCompletedPopup" else "Close"
    fb = "" if name == "TechCivicCompletedPopup" else '; if type(callback) ~= "function" then callback = OnClose end'
    return (
        f'local expected = {json.dumps(name)}\nlocal receipt = {{token={json.dumps(token)}}}\n__civmcpPopupReceipt = receipt\n'
        'local okID, id = pcall(function() return ContextPtr:GetID() end); if not okID or id ~= expected then print("POPUP_UNKNOWN|" .. expected .. "|context mismatch"); return end\n'
        'local okH, hidden = pcall(function() return ContextPtr:IsHidden() end); if not okH or type(hidden) ~= "boolean" then print("POPUP_UNKNOWN|" .. expected .. "|visibility unavailable"); return end\n'
        'if hidden then receipt.status = "hidden_before"; print("POPUP_HIDDEN|" .. expected); return end\n'
        f'local callback = {cb}{fb}; if type(callback) ~= "function" then print("POPUP_UNKNOWN|" .. expected .. "|native callback unavailable"); return end\n'
        'local ok, err = pcall(callback); if not ok then print("POPUP_UNKNOWN|" .. expected .. "|native callback failed: " .. tostring(err)); return end\n'
        'receipt.status = "callback_returned"; local v, nowHidden = pcall(function() return ContextPtr:IsHidden() end)\n'
        'if v and nowHidden == true then receipt.status = "closed"; print("POPUP_CLOSED|" .. expected) elseif v and nowHidden == false then print("POPUP_VISIBLE|" .. expected) '
        f'else print("POPUP_UNKNOWN|" .. expected .. "|visibility unavailable") end\nprint("{lq.SENTINEL}")'
    )


async def dismiss_popup_result(
    conn: GameConnection, diplomacy_cleanup: DiplomacyViewCleanup | None = None, attempt: PopupAttempt | None = None,
) -> NativeTransition:
    from civ_mcp.lua.unit_transforms import build_stale_promotion_cleanup
    from . import game_launcher

    dismissed, attempt, cleanup = [], attempt or PopupAttempt(), diplomacy_cleanup or DiplomacyViewCleanup()
    cleanup_result = None
    checks = [
        'do local me = Game.GetLocalPlayer(); local reviewType = EndTurnBlockingTypes.ENDTURN_BLOCKING_WORLD_CONGRESS_LOOK; local review, sessionPending = {}, false\n'
        'for _, nid in ipairs(NotificationManager.GetList(me) or {}) do local entry = NotificationManager.Find(me, nid)\n'
        'if entry and not entry:IsDismissed() then local blocking = entry:GetEndTurnBlocking()\n'
        'if reviewType and blocking == reviewType then table.insert(review, nid)\n'
        'elseif blocking == EndTurnBlockingTypes.ENDTURN_BLOCKING_WORLD_CONGRESS_SESSION or blocking == EndTurnBlockingTypes.ENDTURN_BLOCKING_WORLD_CONGRESS_SPECIAL_SESSION then sessionPending = true end end end\n'
        'if #review > 0 then if UI.RequestPlayerOperation(me, PlayerOperations.WORLD_CONGRESS_LOOKED_AT_AVAILABLE, {}) ~= false then local dismissed = 0\n'
        'for _, nid in ipairs(review) do local entry = NotificationManager.Find(me, nid); if entry and not entry:IsDismissed() then NotificationManager.Dismiss(me, nid) end; entry = NotificationManager.Find(me, nid); if not entry or entry:IsDismissed() then dismissed = dismissed + 1 end end\n'
        'if dismissed > 0 then print("DISMISSED|WorldCongressResults"); if not sessionPending then for _, name in ipairs({"WorldCongressIntro", "WorldCongressPopup"}) do local popup = ContextPtr:LookUpControl("/InGame/" .. name); if popup then popup:SetHide(true) end end end end end end end',
        build_stale_promotion_cleanup(),
        *(
            f'do local c = ContextPtr:LookUpControl("/InGame/{name}") if c and not c:IsHidden() then '
            f'pcall(function() UIManager:DequeuePopup(c) end) pcall(function() Input.PopContext() end) c:SetHide(true) '
            f'if c:IsHidden() == true then print("DISMISSED|{name}") else table.insert(receipt.controls, "{name}"); print("POPUP_BATCH_WAITING") end end end'
            for name in ("InGamePopup", "GenericPopup", "PopupDialog", "BoostUnlockedPopup", "GreatWorkShowcase")
        ),
        'do local dv = ContextPtr:LookUpControl("/InGame/DiplomacyActionView") if dv then print("DIPLOMACY_VIEW_PRESENT") end if dv and not dv:IsHidden() then print("PENDING|DiplomacyActionView") end end',
        'do local ddv = ContextPtr:LookUpControl("/InGame/DiplomacyDealView") if ddv and not ddv:IsHidden() then print("PENDING|DiplomacyDealView") end end',
        # Firaxis closes queued movies in their own context and restores the lens
        # only after the last movie. The fallback is for an orphaned camera.
        f"""
if UI.GetInterfaceMode() == InterfaceModeTypes.CINEMATIC then
    local readable, orphaned = pcall(function()
        for _, name in ipairs({{{", ".join(map(json.dumps, INFORMATION_POPUPS))}}}) do
            local control = ContextPtr:LookUpControl("/InGame/" .. name)
            if control and control:IsHidden() ~= true then return false end
        end
        return true
    end)
    if readable and orphaned then
        pcall(function() UI.ClearTemporaryPlotVisibility("NaturalDisaster") end)
        pcall(function() UI.ClearTemporaryPlotVisibility("NaturalWonder") end)
        pcall(function() Events.StopAllCameraAnimations() end)
        pcall(function() UILens.RestoreActiveLens() end)
        UI.SetInterfaceMode(InterfaceModeTypes.SELECTION)
        print("DISMISSED|cinematic_camera")
    end
end""",
    ]
    deal_visible = pending_promotion = dialogue_visible = diplomacy_view_present = False
    try:
        token = attempt.arm("InGame")
        lua = (
            f'local receipt = {{token={json.dumps(token)}, controls={{}}}}\n__civmcpPopupReceipt = receipt\nlocal writeLine, dismissed = print, false\n'
            'local function print(line) if string.sub(line, 1, 10) == "DISMISSED|" then dismissed = true end; writeLine(line) end\n'
            + "\n".join(checks) + f'\nreceipt.status = #receipt.controls > 0 and "batch_waiting" or (dismissed and "batch_dismissed" or "batch_returned")\nprint("{lq.SENTINEL}")'
        )
        attempt.journal_id = enter_submission()
        for line in await conn.execute_write(lua):
            if line.startswith("DISMISSED|"):
                dismissed.append(line.split("|", 1)[1])
            elif line == "DIPLOMACY_VIEW_PRESENT":
                diplomacy_view_present = True
            elif line == "POPUP_BATCH_WAITING":
                return NativeTransition("unknown", "An information overlay still reports visible after its close request.")
            elif line.startswith("PENDING|"):
                deal_visible |= "DiplomacyDealView" in line
                dialogue_visible |= "DiplomacyActionView" in line
                pending_promotion |= "UnitPromotion" in line
    except ConnectionError:
        raise
    except Exception as e:
        log.debug("Phase 1 dismiss failed: %s", e)
        return NativeTransition("unknown", f"Popup dismissal batch incomplete: {e}; outcome unknown.")

    def overlay_note():
        # A stale panel and a genuinely pending response look identical here.
        notes = []
        if dialogue_visible:
            notes.append("Diplomacy view observed. Check diplomacy pending for current choices.")
        if deal_visible:
            notes.append("Deal view observed. Check trade pending for a current offer.")
        return " ".join(notes)

    if diplomacy_view_present or dialogue_visible or cleanup.pending:
        cleanup_result = await cleanup.close(conn)
        if cleanup_result.status == "unknown":
            return NativeTransition("unknown", f"{cleanup_result.message} {overlay_note()}".strip())

    unknown = None
    try:
        async with asyncio.timeout(15.0):
            if (visible := await visible_information_popups(conn)) is None:
                unknown = "Information popup visibility unavailable; outcome unknown."
            elif visible:
                if any(name not in conn.lua_states.values() for name in visible):
                    await conn.rediscover_states(timeout=5.0)
                for name in visible:
                    if (index := _state_index(conn, name)) is None:
                        unknown = f"Popup still visible: {name}; native state unavailable or ambiguous; outcome unknown."; break
                    for _ in range(20):
                        continue_submission(attempt.journal_id)
                        lines = await conn.execute_in_state(index, _native_popup_close(name, attempt.arm(name)), timeout=3.0)
                        if f"POPUP_CLOSED|{name}" in lines:
                            dismissed.append(name); break
                        if f"POPUP_HIDDEN|{name}" in lines:
                            break
                        if f"POPUP_VISIBLE|{name}" not in lines:
                            unknown = f"Popup {name}: native close not confirmed; outcome unknown."; break
                    else:
                        unknown = f"Popup still visible: {name}; native information queue remains; outcome unknown."
                    if unknown:
                        break
    except (ConnectionError, TimeoutError, LuaError) as exc:
        unknown = f"Information popup close incomplete: {exc}; outcome unknown."

    uncertain = unknown is not None
    if cleanup_result is not None and cleanup_result.status == "confirmed":
        dismissed.append("DiplomacyActionView (native Close)")
        dialogue_visible = False
    elif cleanup_result is not None:
        uncertain |= cleanup_result.status == "unknown"
        unknown = f"{unknown} {cleanup_result.message}" if unknown else cleanup_result.message
    if pending_promotion:
        unknown = (f"{unknown} " if unknown else "") + "Promotion notification retained: a choice remains or eligibility is unavailable; use get_unit_promotions."

    lua_token = attempt.token
    if sys.platform == "win32":
        enter_submission(external=True)
        attempt.token = None
    dismissed.extend(await game_launcher.dismiss_crash_dialogs())
    attempt.token = lua_token

    notes = [line for line in (unknown, overlay_note()) if line]
    if dismissed:
        headline = f"Dismissed: {', '.join(dismissed)}"
        message = ". ".join([headline, " ".join(notes)]) if notes else headline
        return NativeTransition("unknown" if uncertain else "confirmed", message)
    if notes:
        return NativeTransition("unknown" if uncertain else "not_submitted", " ".join(notes))
    return NativeTransition("confirmed", "No popups to dismiss.")


async def dismiss_popup(conn: GameConnection, diplomacy_cleanup: DiplomacyViewCleanup | None = None) -> str:
    return (await dismiss_popup_result(conn, diplomacy_cleanup)).message


async def save_game_result(conn: GameConnection, name: str) -> NativeTransition:
    from civ_mcp import checkpoints

    if error := _validate_save_name(name):
        return NativeTransition("not_submitted", error)
    name = name.removesuffix(".Civ6Save")
    if checkpoints.is_original_baseline_name(name):
        return NativeTransition("not_submitted", "Error: An original baseline cannot be overwritten.")
    try:
        path = checkpoints.check_overwrite_target(name)
        before = _path_fingerprint(path)
    except (ValueError, OSError) as exc:
        return NativeTransition("not_submitted", f"Error: Save path unavailable; no save submitted: {exc}", submitted=False, code="SAVE_PATH_UNAVAILABLE")
    token, popup_names = uuid.uuid4().hex, ", ".join(json.dumps(n) for n in INFORMATION_POPUPS)
    code = (
        f'local prior = __civmcpSaveCompletion; if prior and not prior.done then print("MCP_SAVE_PENDING"); print("{lq.SENTINEL}"); return; end;\n'
        'local stateOK, terminal = pcall(function() local w = Game.GetWinningTeam(); '
        'assert(w == nil or type(w) == "number" and w == w and math.abs(w) < math.huge and w == math.floor(w)); '
        'if w ~= nil and w >= 0 then return true; end; local a = Players[Game.GetLocalPlayer()]:IsAlive(); assert(type(a) == "boolean"); return not a; end);\n'
        f'if not stateOK then print("MCP_SAVE_STATE_UNAVAILABLE"); print("{lq.SENTINEL}"); return; end;\nif terminal then print("MCP_SAVE_TERMINAL"); print("{lq.SENTINEL}"); return; end;\n'
        f'local uiKnown, blockingPopup = pcall(function() for _, nm in ipairs({{{popup_names}}}) do '
        'local c = ContextPtr:LookUpControl("/InGame/" .. nm); if c ~= nil then local h = c:IsHidden(); assert(type(h) == "boolean"); if not h then return nm; end; end; end; '
        'local m = UI.GetInterfaceMode(); assert(type(m) == "number" and type(InterfaceModeTypes.CINEMATIC) == "number"); if m == InterfaceModeTypes.CINEMATIC then return "cinematic_camera"; end; end);\n'
        f'if not uiKnown then print("MCP_SAVE_UI_UNAVAILABLE"); print("{lq.SENTINEL}"); return; end;\n'
        f'if blockingPopup then print("MCP_SAVE_POPUP_BLOCKED"); print("MCP_SAVE_POPUP|" .. blockingPopup); print("{lq.SENTINEL}"); return; end;\n'
        'local available = pcall(function() assert(type(Network.SaveGame) == "function" and SaveLocations.LOCAL_STORAGE ~= nil and SaveTypes.SINGLE_PLAYER ~= nil and '
        'type(Events.SaveComplete.Add) == "function" and type(Events.SaveComplete.Remove) == "function"); end);\n'
        f'if not available then print("MCP_SAVE_UNAVAILABLE"); print("{lq.SENTINEL}"); return; end;\n'
        'if prior and prior.handler then pcall(function() Events.SaveComplete.Remove(prior.handler); end); end;\n'
        f'local q = {{token="{token}", done=false}}; __civmcpSaveCompletion = q; q.handler = function() if __civmcpSaveCompletion == q then q.done = true; end; Events.SaveComplete.Remove(q.handler); end;\n'
        f'if not pcall(function() Events.SaveComplete.Add(q.handler); end) then pcall(function() Events.SaveComplete.Remove(q.handler); end); __civmcpSaveCompletion = nil; print("MCP_SAVE_UNAVAILABLE"); print("{lq.SENTINEL}"); return; end;\n'
        f'local gf = {{}}; gf.Name = "{_lua_escape(name)}"; gf.Location = SaveLocations.LOCAL_STORAGE; gf.Type = SaveTypes.SINGLE_PLAYER; gf.IsAutosave = false; gf.IsQuicksave = false;\n'
        f'local ok, result = pcall(function() return Network.SaveGame(gf); end); print("MCP_SAVE|" .. tostring(ok and result ~= false)); if not ok then print("MCP_SAVE_ERROR|" .. tostring(result)); end; print("{lq.SENTINEL}");'
    )
    status = f'-- MCP_SAVE_COMPLETION_STATUS\nlocal q = __civmcpSaveCompletion; print("MCP_SAVE_COMPLETE|" .. tostring(q and q.token == "{token}" and q.done == true)); print("{lq.SENTINEL}");'
    try:
        previous = checkpoints.disarm_checkpoint(name)
    except OSError as exc:
        return NativeTransition("not_submitted", f"Error: CHECKPOINT_RECORD_UNWRITABLE|Cannot retire the previous checkpoint record: {exc}. No save was submitted. Run save list. Restore access to the checkpoint registry before retrying this name.",
                                submitted=False, code="CHECKPOINT_RECORD_UNWRITABLE")
    deadline, submitted = asyncio.get_running_loop().time() + SAVE_CONFIRM_TIMEOUT, None
    try:
        async with asyncio.timeout(SAVE_CONFIRM_TIMEOUT - min(0.5, SAVE_CONFIRM_TIMEOUT / 4)):
            lines = []
            try:
                enter_submission()
                lines = await conn.execute_write(code)
            except (OSError, TimeoutError, LuaError):
                pass
            statuses = [r for r in lines if r.startswith(("MCP_SAVE_", "MCP_SAVE|")) and not r.startswith("MCP_SAVE_POPUP|")]
            submitted = True if statuses == ["MCP_SAVE|true"] else None
            refusal = statuses[0] if len(statuses) == 1 else None
            if (refusal in _SAVE_REFUSALS or refusal == "MCP_SAVE_POPUP_BLOCKED") and previous:
                try:
                    checkpoints.restore_unsubmitted_checkpoint(previous)
                except OSError as exc:
                    return NativeTransition("not_submitted", f"Error: CHECKPOINT_RECORD_UNWRITABLE|Native save was refused before submission, and the previous checkpoint record could not be restored: {exc}. Run save list.",
                                            submitted=False, code="CHECKPOINT_RECORD_UNWRITABLE")
            if refusal == "MCP_SAVE_PENDING":
                return NativeTransition("unknown", "ERR:OUTCOME_UNKNOWN|Earlier native save completion is unresolved; no new save submitted. Run save list.", submitted=False, code="OUTCOME_UNKNOWN")
            if refusal == "MCP_SAVE_POPUP_BLOCKED":
                popup = next((r.split("|", 1)[1] for r in lines if r.startswith("MCP_SAVE_POPUP|")), "information popup")
                return NativeTransition("not_submitted", f"Error: SAVE_POPUP_BLOCKED|{popup}; dismiss_popup before saving; no save submitted.",
                                        submitted=False, code="SAVE_POPUP_BLOCKED")
            if refusal in _SAVE_REFUSALS:
                return NativeTransition("not_submitted", _SAVE_REFUSALS[refusal])
            while True:
                current = _path_fingerprint(path)
                if current and current != before and current[1] > 0:
                    try:
                        observed = await conn.execute_write(status)
                    except (OSError, TimeoutError, LuaError):
                        observed = []
                    if observed == ["MCP_SAVE_COMPLETE|true"] and _path_fingerprint(path) == current:
                        try:
                            checkpoints.mark_complete(name)
                        except ValueError as exc:
                            return NativeTransition("unknown", f"ERR:OUTCOME_UNKNOWN|Save {name!r} digest could not be confirmed: {exc}. Run save list for verified recovery choices.", submitted=submitted, code="OUTCOME_UNKNOWN")
                        return NativeTransition("confirmed", f"Saved: {name}; native completion and file confirmed ({current[1]} bytes).", submitted=True)
                await asyncio.sleep(SAVE_POLL_INTERVAL)
    except (TimeoutError, OSError):
        return NativeTransition(
            "unknown", f"ERR:OUTCOME_UNKNOWN|Save {name!r}: " + ("the native request was accepted." if submitted else "the original submission is unverified.")
            + " A fresh nonempty file and native completion were not both confirmed. Run save list to find a verified recovery checkpoint. Keep the original request and its evidence.",
            submitted=submitted, code="OUTCOME_UNKNOWN",
        )
    finally:
        if (remaining := deadline - asyncio.get_running_loop().time()) > 0:
            cleanup = f'-- MCP_SAVE_COMPLETION_CLEANUP\nlocal q = __civmcpSaveCompletion; if q and q.token == "{token}" and q.handler then pcall(function() Events.SaveComplete.Remove(q.handler); end); q.handler = nil; end; print("{lq.SENTINEL}");'
            try:
                async with asyncio.timeout(remaining):
                    await conn.execute_write(cleanup, timeout=remaining)
            except (OSError, TimeoutError, LuaError):
                log.warning("Save completion listener cleanup could not be confirmed")


async def save_game(conn: GameConnection, name: str) -> str:
    return (await save_game_result(conn, name)).message


async def list_saves(conn: GameConnection) -> str:
    _filesystem_save_names.clear()
    result = _list_saves_filesystem()
    if "No saves found" not in result:
        return result
    lua_result = await _list_saves_lua(conn)
    return lua_result if lua_result is not None else result + " Native enumeration unavailable; this is not a complete native save listing."


async def _list_saves_lua(conn: GameConnection) -> str | None:
    try:
        await conn.execute_write(
            'if not ExposedMembers then ExposedMembers = {} end; ExposedMembers.MCPSaveList = nil; ExposedMembers.MCPSaveQueryDone = false; '
            'local function OnResults(fl, qid) ExposedMembers.MCPSaveList = fl; ExposedMembers.MCPSaveQueryDone = true; UI.CloseFileListQuery(qid); LuaEvents.FileListQueryResults.Remove(OnResults); end; '
            'LuaEvents.FileListQueryResults.Add(OnResults); local opts = SaveLocationOptions.NORMAL + SaveLocationOptions.AUTOSAVE + SaveLocationOptions.QUICKSAVE + SaveLocationOptions.LOAD_METADATA; '
            f'UI.QuerySaveGameList(SaveLocations.LOCAL_STORAGE, SaveTypes.SINGLE_PLAYER, opts); print("QUERY_SENT"); print("{lq.SENTINEL}")'
        )
        for _ in range(20):
            await asyncio.sleep(0.25)
            rows = await conn.execute_write(
                'if ExposedMembers.MCPSaveQueryDone then local fl = ExposedMembers.MCPSaveList; '
                'if fl and #fl > 0 then print("COUNT|" .. #fl); for i, s in ipairs(fl) do if i <= 20 then print("SAVE|" .. i .. "|" .. tostring(s.Name)) end end '
                f'else print("EMPTY") end else print("PENDING") end; print("{lq.SENTINEL}")'
            )
            if "EMPTY" in rows and not any(r.startswith(("COUNT|", "SAVE|")) for r in rows):
                return "No saves found on filesystem or native enumeration."
            if any(r.startswith("COUNT|") or r == "EMPTY" for r in rows):
                if not (results := [r for r in rows if r.startswith("SAVE|")]):
                    return None
                lines_out, names = ["Available saves (use load_save with the index number):"], []
                for idx, r in enumerate(results, 1):
                    parts = r.split("|", 2)
                    if len(parts) != 3 or int(parts[1]) != idx or _validate_save_name(parts[2]):
                        return None
                    name = parts[2].removesuffix(".Civ6Save")
                    names.append(name)
                    lines_out.append(f"  {idx}. {name}")
                counts = [int(r.partition("|")[2]) for r in rows if r.startswith("COUNT|")]
                if len(counts) != 1 or counts[0] < len(names):
                    return None
                if counts[0] > len(names):
                    lines_out.append(f"Coverage: shown {len(names)} of {counts[0]}; truncated=true; native query omitted older entries.")
                _filesystem_save_names[:] = names
                return "\n".join(lines_out)
    except ConnectionError:
        raise
    except Exception:
        pass
    return None


def _list_saves_filesystem() -> str:
    from .game_launcher import SAVE_DIR

    all_saves = sorted(((os.path.getmtime(f), os.path.basename(f)) for d in (SAVE_DIR, os.path.dirname(SAVE_DIR)) for f in glob.glob(os.path.join(d, "*.Civ6Save"))), reverse=True)
    _filesystem_save_names.clear()
    if not all_saves:
        return "No saves found on filesystem."
    lines = ["Available saves (filesystem scan, sorted by date):"]
    for i, (_mtime, name) in enumerate(all_saves[:25], 1):
        stripped = name.replace(".Civ6Save", "")
        _filesystem_save_names.append(stripped)
        lines.append(f"  {i}. {stripped}")
    if len(all_saves) > 25:
        lines.append(f"Coverage: shown 25 of {len(all_saves)}; truncated=true; older files omitted. Use an explicit confirmed name for historical save loading.")
    return "\n".join(lines)


def _validate_save_name(save_name: str) -> str | None:
    if not isinstance(save_name, str) or not save_name.strip():
        return "Error: save name must be a non-empty filename."
    stem = save_name.removesuffix(".Civ6Save")
    if stem in ("", ".", ".."):
        return "Error: save name must include a filename stem."
    if stem.endswith(".Civ6Save"):
        return "Error: save name must use at most one .Civ6Save suffix."
    if len(save_name) > 255 or any(c in "/\\" for c in save_name):
        return "Error: save name contains an unsupported path or control character."
    if any(ord(c) < 32 or ord(c) == 127 for c in save_name):
        return "Error: save name contains an unsupported control character."
    return None


async def is_in_frontend(conn: GameConnection, *, timeout: float = 5.0) -> bool | None:
    try:
        async with asyncio.timeout(timeout):
            while True:
                try:
                    await conn.rediscover_states(timeout=timeout)
                    if (index := _state_index(conn, "MainMenu", "InGame")) is None:
                        return None
                    lines = await conn.execute_in_state(
                        index,
                        f'-- MCP_FRONTEND_STATUS\nlocal ok, value = pcall(function() return UI.IsInFrontEnd(); end);\n'
                        f'if not ok or type(value) ~= "boolean" then print("MCP_FRONTEND|UNKNOWN"); else print("MCP_FRONTEND|" .. tostring(value)); end;\nprint("{lq.SENTINEL}");',
                        timeout=timeout,
                    )
                    break
                except OSError:
                    await asyncio.sleep(0.2)
    except (TimeoutError, LuaError):
        return None
    facts = [line for line in lines if line.startswith("MCP_FRONTEND|")]
    return True if facts == ["MCP_FRONTEND|true"] else False if facts == ["MCP_FRONTEND|false"] else None


async def return_to_main_menu_result(conn: GameConnection, *, timeout: float = 30.0) -> NativeTransition:
    attempted = False
    submitted = None
    try:
        async with asyncio.timeout(min(timeout, 30.0)):
            frontend = await is_in_frontend(conn)
            if frontend is True:
                return NativeTransition("confirmed", "Main menu confirmed.", submitted=False)
            if frontend is None:
                return NativeTransition("not_submitted", "Error: Native frontend state unavailable; no exit sent.")
            if (index := _state_index(conn, "InGame")) is None:
                return NativeTransition("not_submitted", "Error: InGame Lua state unavailable; no exit sent.")
            code = (
                '-- MCP_MENU_EXIT:\nlocal ok, fe = pcall(function() return UI.IsInFrontEnd(); end); '
                f'if not ok or type(fe) ~= "boolean" then print("MCP_MENU_EXIT|UNAVAILABLE"); print("{lq.SENTINEL}"); return; end; '
                f'if fe then print("MCP_MENU_EXIT|ALREADY"); print("{lq.SENTINEL}"); return; end; '
                f'if not Events or not Events.ExitToMainMenu then print("MCP_MENU_EXIT|UNAVAILABLE"); print("{lq.SENTINEL}"); return; end; '
                f'print(pcall(function() Events.ExitToMainMenu(); end) and "MCP_MENU_EXIT|SUBMITTED" or "MCP_MENU_EXIT|UNKNOWN"); print("{lq.SENTINEL}");'
            )
            enter_submission()
            attempted = True
            try:
                lines = await conn.execute_in_state(index, code, timeout=5.0)
            except (OSError, TimeoutError, LuaError):
                lines = []
            if lines == ["MCP_MENU_EXIT|UNAVAILABLE"]:
                return NativeTransition("not_submitted", "Error: Native exit unavailable; no exit sent.")
            if lines == ["MCP_MENU_EXIT|SUBMITTED"]:
                submitted = True
            elif lines == ["MCP_MENU_EXIT|ALREADY"]:
                submitted = False
            while True:
                if await is_in_frontend(conn) is True:
                    return NativeTransition("confirmed", "Main menu confirmed.", submitted=submitted)
                await asyncio.sleep(0.2)
    except TimeoutError:
        if not attempted:
            return NativeTransition("not_submitted", "Error: Native frontend discovery timed out; no exit sent.")
    return NativeTransition("unknown", "ERR:OUTCOME_UNKNOWN|Return to main menu was attempted once but not confirmed; do not resend. Use explicit restart_and_load for fault recovery.", submitted=submitted)


async def return_to_main_menu(conn: GameConnection, *, timeout: float = 30.0) -> str:
    return (await return_to_main_menu_result(conn, timeout=timeout)).message


async def load_save_from_frontend_result(
    conn: GameConnection, save_name: str, *, verify_target: Callable[[], bool] | None = None,
) -> NativeTransition:
    if error := _validate_save_name(save_name):
        return NativeTransition("not_submitted", error)
    if (main_menu_index := _state_index(conn, "MainMenu")) is None:
        return NativeTransition("not_submitted", "Error: MainMenu Lua state is unavailable; refusing UI automation fallback.")

    save_filename, token = save_name.removesuffix(".Civ6Save") + ".Civ6Save", uuid.uuid4().hex
    wanted_json = json.dumps(save_filename, ensure_ascii=False)
    query = (
        f'-- MCP_SAVE_QUERY_START\nlocal wanted = {wanted_json};\nlocal q = {{token="{token}", name=wanted, done=false, count=0}}; __civmcpSaveQuery = q;\n'
        'local function onResults(files, queryID)\n  if __civmcpSaveQuery ~= q then pcall(function() LuaEvents.FileListQueryResults.Remove(onResults); end); return; end;\n'
        '  if q.id == nil or q.id ~= queryID or q.done then return; end;\n  local count, save = 0, nil; for _, e in ipairs(files or {}) do if e.Name == wanted and not e.IsDirectory then count = count + 1; save = e; end; end;\n'
        '  q.count, q.save, q.done = count, save, true; UI.CloseFileListQuery(queryID); LuaEvents.FileListQueryResults.Remove(onResults);\nend;\n'
        'LuaEvents.FileListQueryResults.Add(onResults);\nq.id = UI.QuerySaveGameList(SaveLocations.LOCAL_STORAGE, SaveTypes.SINGLE_PLAYER, '
        f'SaveLocationOptions.NORMAL + SaveLocationOptions.AUTOSAVE + SaveLocationOptions.QUICKSAVE + SaveLocationOptions.LOAD_METADATA, SaveFileTypes.GAME_STATE);\nprint("MCP_SAVE_QUERY_STARTED"); print("{lq.SENTINEL}");'
    )
    status = (
        f'-- MCP_SAVE_QUERY_STATUS\nlocal q = __civmcpSaveQuery; if not q or q.token ~= "{token}" or not q.done then print("MCP_SAVE_QUERY|PENDING"); '
        'elseif q.count == 0 then print("MCP_SAVE_QUERY|MISSING"); elseif q.count ~= 1 then print("MCP_SAVE_QUERY|AMBIGUOUS"); '
        f'else print("MCP_SAVE_QUERY|READY"); end; print("{lq.SENTINEL}");'
    )
    query_errors = {"MCP_SAVE_QUERY|MISSING": f"Error: Save {save_filename!r} not found in the native list; no load sent.",
                    "MCP_SAVE_QUERY|AMBIGUOUS": f"Error: Save {save_filename!r} is ambiguous; no load sent."}
    try:
        async with asyncio.timeout(10):
            await conn.execute_in_state(main_menu_index, query)
            while True:
                lines = await conn.execute_in_state(main_menu_index, status)
                if lines == ["MCP_SAVE_QUERY|READY"]:
                    break
                if len(lines) == 1 and lines[0] in query_errors:
                    return NativeTransition("not_submitted", query_errors[lines[0]])
                if len(lines) > 1:
                    return NativeTransition("not_submitted", "Error: Conflicting native save metadata; no load sent.")
                await asyncio.sleep(0.2)
    except (OSError, TimeoutError, LuaError) as exc:
        return NativeTransition("not_submitted", f"Error: Native save metadata unavailable; no load sent: {exc}")

    if verify_target is not None and not verify_target():
        return NativeTransition("not_submitted", "Error: Checkpoint file or run changed before native load; no load sent.")

    code = (
        f'local frontendOK, frontend = pcall(function() return UI.IsInFrontEnd(); end);\n'
        f'if not frontendOK or type(frontend) ~= "boolean" or frontend ~= true then print("MCP_FRONTEND_NOT_READY|" .. (frontendOK and tostring(frontend) or "UNKNOWN")); print("{lq.SENTINEL}"); return; end;\n'
        f'local q = __civmcpSaveQuery; if not q or q.token ~= "{token}" or not q.done or q.count ~= 1 or q.name ~= {wanted_json} then print("MCP_FRONTEND_LOAD|false"); print("{lq.SENTINEL}"); return; end;\n'
        'local loadGame = q.save; __civmcpSaveQuery = nil; local autoOK = pcall(function() Automation.SetAutoStartEnabled(true); end);\n'
        'local loadOK, loadRes = pcall(function() return Network.LoadGame(loadGame, ServerType.SERVER_TYPE_NONE); end);\n'
        f'print("MCP_FRONTEND_AUTOSTART|" .. tostring(autoOK)); print("MCP_FRONTEND_LOAD|" .. tostring(loadOK and loadRes ~= false));\n'
        f'if not loadOK then print("MCP_FRONTEND_ERROR|" .. tostring(loadRes)); end; print("{lq.SENTINEL}");'
    )
    try:
        enter_submission()
        lines = await conn.execute_in_state(main_menu_index, code, timeout=5.0)
    except (ConnectionError, OSError, TimeoutError, LuaError) as exc:
        return NativeTransition("unknown", f"ERR:OUTCOME_UNKNOWN|FrontEnd load for {save_name!r} may have been submitted; FireTuner disconnected: {exc}")

    if len(lines) == 1 and lines[0].startswith("MCP_FRONTEND_NOT_READY|") and lines[0].split("|", 1)[1]:
        return NativeTransition("not_submitted", "Error: Native frontend is not confirmed in the load context; no load sent.")
    if any(line.startswith("MCP_FRONTEND_ERROR|") for line in lines):
        return NativeTransition("unknown", f"ERR:OUTCOME_UNKNOWN|Native load for {save_name!r} raised after invocation; it may have been submitted. Do not replay: {lines!r}")
    if lines in (["MCP_FRONTEND_LOAD|false"], ["MCP_FRONTEND_AUTOSTART|true", "MCP_FRONTEND_LOAD|false"], ["MCP_FRONTEND_AUTOSTART|false", "MCP_FRONTEND_LOAD|false"]):
        return NativeTransition("not_submitted", f"Error: Civ VI rejected save {save_name!r}: {lines!r}")
    if lines == ["MCP_FRONTEND_AUTOSTART|false", "MCP_FRONTEND_LOAD|true"]:
        return NativeTransition("unknown", "ERR:OUTCOME_UNKNOWN|save loading began but Civ VI auto-start was unavailable; refusing UI automation fallback.")
    if lines != ["MCP_FRONTEND_AUTOSTART|true", "MCP_FRONTEND_LOAD|true"]:
        return NativeTransition("unknown", f"ERR:OUTCOME_UNKNOWN|FrontEnd load returned no confirmation: {lines!r}")
    return NativeTransition("submitted", f"Loading save {save_name}; Civ VI will complete Continue Game through its native FrontEnd automation.")


async def load_save_from_frontend(conn: GameConnection, save_name: str) -> str:
    return (await load_save_from_frontend_result(conn, save_name)).message


async def load_game_save(conn: GameConnection, save_name: str) -> str:
    if error := _validate_save_name(save_name):
        return error
    frontend = await is_in_frontend(conn)
    if frontend is False:
        return "Error: a game is already loaded; return to the main menu before calling load_game_save. No GUI fallback was attempted."
    if frontend is None:
        return "Error: Native frontend state unavailable; no load sent."
    return await load_save_from_frontend(conn, save_name)


async def execute_lua(conn: GameConnection, code: str, context: str = "gamecore") -> str:
    if "\x00" in code:
        return "Error: Embedded NUL in Lua command; no command submitted."
    if context not in {"ingame", "gamecore", "mainmenu"}:
        if not context.isdecimal():
            return "Error: Unknown Lua context; no command submitted."
        try:
            index = int(context)
        except ValueError:
            return "Error: Invalid Lua context index; no command submitted."
    enter_submission()
    if context == "gamecore":
        lines = await conn.execute_read(code)
    elif context == "ingame":
        lines = await conn.execute_write(code)
    elif context == "mainmenu":
        lines = await conn.execute_in_named_state("MainMenu", code)
    else:
        lines = await conn.execute_in_state(index, code)
    return "\n".join(lines) if lines else "(no output)"
