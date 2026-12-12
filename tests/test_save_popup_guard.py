"""真实 Lua 验证动画期间保存零提交，关闭后不遗留保存门禁。"""
import asyncio

import pytest

from civ_api import game_lifecycle
from civ_api import GameState
from test_terminal_boundary_lua import SaveBoundaryConn, save_environment


def active_conn(directory):
    conn = SaveBoundaryConn(directory)
    conn.lua.execute('''
winner=nil
ContextPtr.LookUpControl=function(_,path)
 return {IsHidden=function() return path~="/InGame/"..tostring(visible_popup) end}
end
''')
    return conn


@pytest.mark.parametrize("popup", game_lifecycle.INFORMATION_POPUPS)
def test_information_popup_refuses_before_listener_or_file_and_can_save_after_close(save_environment, popup):
    conn = active_conn(save_environment)
    conn.lua.globals().visible_popup = popup
    state = GameState(conn)
    result = asyncio.run(state.save_game("popup_checkpoint"))
    assert "SAVE_POPUP_BLOCKED" in result and popup in result
    assert "no save submitted" in result
    assert result.outcome["status"] == "not_submitted"
    assert result.outcome["data"]["submitted"] is False
    assert result.outcome["data"]["next_command"] == "popup dismiss"
    assert not state.save_pending
    assert conn.lua.globals().save_requests == conn.lua.globals().save_adds == 0
    assert not (save_environment / "popup_checkpoint.Civ6Save").exists()
    conn.lua.globals().visible_popup = None
    assert asyncio.run(state.save_game("popup_checkpoint")).startswith("Saved:")
    assert conn.lua.globals().save_requests == 1
    assert not state.save_pending
