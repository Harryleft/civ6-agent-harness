"""Shared wire support is exercised in the actual Lua 5.1 query readers."""

from test_city_growth import GrowthConn, read as read_growth


def test_lost_final_world_witness_returns_unknown_instead_of_mixed_city_facts():
    change = "city.GetPopulation=function()Game.GetLocalPlayer=function()error('lost world')end;return 12 end"
    result = read_growth(GrowthConn(change))
    assert result["status"] == "unknown" and result["cities"] is None
    assert result["error"] == "World identity incomplete or changed during read"


def test_city_reports_cannot_use_a_neighbouring_id_after_lua_rounding():
    import pytest
    from test_city_workforce import WorkforceConn, read as read_workforce

    # In Lua 5.1 these two distinct integers compare equal.
    for fixture, read in ((GrowthConn, read_growth), (WorkforceConn, read_workforce)):
        conn = fixture("city.GetID=function()return 9007199254740992 end")
        with pytest.raises(ValueError, match="city_id"):
            read(conn, 9007199254740993)
        assert conn.calls == 0
        upper = fixture("city.GetID=function()return 9007199254740991 end")
        assert read(upper, 9007199254740991)["status"] == "ready"
