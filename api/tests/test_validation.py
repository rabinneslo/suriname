import pytest
from app.validation import valid_years, valid_period


@pytest.mark.parametrize('spec,ok', [('2027-2035', True), ('2030', True), ('2027-2027', True), ('2026-2030', False),
                                     ('2030-2028', False), ('2027-2036', False), ('', False), ("2027'; --", False)])
def test_valid_years(spec, ok):
    assert valid_years(spec) is ok


@pytest.mark.parametrize('p,ok', [('Baseline', True), ('2027', True), ('2035', True), ('2026', False), ('2036', False),
                                  ('baseline', False), ('2030 OR 1=1', False)])
def test_valid_period(p, ok):
    assert valid_period(p) is ok


def test_households_tile_thinning():
    from app.main import households_every
    assert households_every(14) == 1 and households_every(13) == 1
    assert households_every(12) == 2 and households_every(8) == 32 and households_every(3) == 128
