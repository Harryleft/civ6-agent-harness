"""Victory output reports game facts without assigning strategic scores."""

from civ_api import lua as lq
from civ_api import narrate_map, narrate_victory_progress


def test_empty_victory_data():
    assert narrate_victory_progress(lq.VictoryProgress(players=[])) == "No victory data available."


def map_tile(yields, **changes):
    return lq.TileInfo(**(dict(x=1,y=2,terrain="TERRAIN_PLAINS",feature=None,resource=None,
                              is_hills=False,is_river=False,is_coastal=False,improvement=None,
                              owner_id=-1,yields=yields) | changes))


def test_map_yields_keep_fractional_and_negative_values():
    text=narrate_map([map_tile((4.75,2.5,-0.75,0.125,-0.5,0.000000123456789))])
    assert "{F:4.75 P:2.5 G:-0.75 S:0.125 C:-0.5 Fa:1.23456789e-07}" in text


def test_map_unknown_fog_and_ownership_are_preserved():
    text=narrate_map([map_tile(None,visibility="revealed",owner_id=3,owner_name="Canada")])
    assert "(owned by Canada) [fog]" in text
    assert "{F:" not in text and "no yield block=unknown" in text
    assert narrate_map([])=="No tiles."


def test_city_list_preserves_yields_and_uses_native_starvation_forecast():
    from civ_api import narrate_cities
    from city_fixtures import city_row, frame

    row = city_row()
    row[5], row[9], row[14], row[29] = 1, 2.5, -1, -2
    for forecast in (-1, 4):
        cities, _ = lq.parse_cities_response(frame([row + [forecast]]))
        for compact in (False, True):
            report = narrate_cities(cities, compact=compact)
            assert '2.5' in report and '10.5' in report
            assert 'STAGNANT' not in report and 'food deficit' in report
            assert ('population loss in 4t' in report) == (forecast == 4)
            assert 'will lose population!' not in report


def test_placed_district_and_completed_district_are_distinct():
    from civ_api import narrate_cities
    from city_fixtures import city_row, frame

    cities, _ = lq.parse_cities_response(frame([city_row()]))
    city = cities[0]
    city.districts = ["DISTRICT_SUGUBA@22,28", "DISTRICT_CAMPUS@22,29"]
    city.completed_districts = city.districts[:1]
    for compact in (False, True):
        report = narrate_cities(cities, compact=compact)
        assert "SUGUBA(22,28) [complete]" in report
        assert "CAMPUS(22,29) [completion unconfirmed]" in report


def test_growth_progress_separates_food_surplus_from_modified_storage_rate():
    from civ_api import narrate_cities
    from city_fixtures import city_row, frame

    row = city_row()
    row[14], row[29:32] = 1, [11, 62.328125, 76]
    for multiplier, expected in [(1.296875, '+14.265625'), (None, 'unknown')]:
        cities, _ = lq.parse_cities_response(frame([row + [-1, multiplier]]))
        for compact in (False, True):
            report = narrate_cities(cities, compact=compact)
            assert f'growth food/t {expected}' in report and 'food surplus +11' in report
