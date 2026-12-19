import json
import pytest
from worker.transform import (AREA_COLS, SECTORS, parse_progress_line, parse_years, period_sort_key,
                              progress_fraction, resort_key, rows, sector_group, hourly_rows, HOURLY_COLS,
                              solar_rows, SCENARIO_LABELS)


def test_parse_years_range_and_single():
    assert parse_years('2027-2030') == [2027, 2028, 2029, 2030]
    assert parse_years('2031') == [2031]


@pytest.mark.parametrize('bad', ['', '2030-2027', '2026-2030', '2027-2040', 'abc', '2027;DROP'])
def test_parse_years_rejects_bad_input(bad):
    with pytest.raises(ValueError):
        parse_years(bad)


def test_period_order_puts_baseline_first():
    assert sorted(['2029', 'Baseline', '2027'], key=period_sort_key) == ['Baseline', '2027', '2029']


def test_progress_fraction_counts_baseline_and_years():
    years = list(range(2027, 2036))
    assert progress_fraction(0, years) == 0
    assert progress_fraction(1, years) == 0.1
    assert progress_fraction(10, years) == 1.0
    assert progress_fraction(99, years) == 1.0


@pytest.mark.parametrize('sector,sub,expected', [
    ('mining', 'oil_state_company', 'Oil'),
    ('mining', 'oil_private_contractor', 'Oil'),
    ('mining', 'small_scale_gold', 'Gold, small-scale'),
    ('mining', 'large_scale_gold', 'Gold, large-scale & other mining'),
    ('public_administration', None, 'Government'),
    (None, None, 'No earner (pension, transfers)'),
    ('something_new', None, 'Other services'),
])
def test_sector_group(sector, sub, expected):
    assert sector_group(sector, sub) == expected
    assert expected in SECTORS


def test_resort_key_maps_official_names_to_census_names():
    assert resort_key('Paramaribo', 'Tammenga') == 'Paramaribo/Tamenga'
    assert resort_key('Brokopondo', 'Centrum') == 'Brokopondo/Brokopondo Centrum'
    assert resort_key('Paramaribo', 'Centrum') == 'Paramaribo/Centrum'


def test_rows_orders_columns_and_fills_missing_with_none():
    r = rows([{'period': 'Baseline', 'area_id': 'Suriname', 'households': 5}], AREA_COLS, 7)
    assert r[0][0] == 7
    assert r[0][1 + AREA_COLS.index('households')] == 5
    assert r[0][1 + AREA_COLS.index('median_inc_pp')] is None
    assert len(r[0]) == len(AREA_COLS) + 1


def test_hourly_rows_add_period():
    r = hourly_rows([{'day_type': 'weekday', 'district': 'Para', 'hour': 7, 'car_trips': 12.5}], '2030', 3)
    assert r[0][:6] == (3, '2030', 0, 'weekday', 'Para', 7)   # month 0: the whole year
    assert r[0][1 + HOURLY_COLS.index('car_trips')] == 12.5


def test_parse_progress_line_handles_partial_and_valid_lines():
    assert parse_progress_line('') is None
    assert parse_progress_line('{"kind": "period", "scen') is None
    assert parse_progress_line('[1,2]') is None
    d = parse_progress_line(json.dumps({'scenario': 'no_oil', 'kind': 'period', 'period': '2027'}))
    assert d['period'] == '2027'


def test_solar_rows_and_columns():
    assert solar_rows([5, 7], 2030, 3) == [(3, 5, 2030), (3, 7, 2030)]
    assert 'solar_pct' in AREA_COLS and {'solar_mwh', 'grid_mwh'} <= set(HOURLY_COLS)
    assert 'oil_balanced_solar' in SCENARIO_LABELS and 'oil_balanced_solar_battery' in SCENARIO_LABELS
    assert 'battery_mwh' in HOURLY_COLS
