"""Pure helpers (no database): turn simulation output and population rows into table rows. Unit-tested."""
from __future__ import annotations
import json
import re

SECTORS = ['Oil', 'Gold, large-scale & other mining', 'Gold, small-scale', 'Government', 'Education & health',
           'Industry & construction', 'Trade, transport & hospitality', 'Agriculture & fishing', 'Other services',
           'No earner (pension, transfers)']
GROUP = {'public_administration': 'Government', 'education_health': 'Education & health', 'agriculture': 'Agriculture & fishing',
         'manufacturing': 'Industry & construction', 'construction': 'Industry & construction', 'utilities': 'Industry & construction',
         'retail': 'Trade, transport & hospitality', 'transport': 'Trade, transport & hospitality',
         'hospitality': 'Trade, transport & hospitality', 'administrative_services': 'Other services',
         'other_services': 'Other services', 'household_employer': 'Other services'}
SCENARIO_LABELS = {'no_oil': 'No oil', 'oil_balanced': 'Oil money, half saved', 'oil_spend_more': 'Oil money, most spent',
                   'oil_balanced_solar': 'Oil money, half saved + rooftop solar',
                   'oil_balanced_solar_battery': 'Oil money, half saved + rooftop solar + home batteries'}

AREA_COLS = ['period', 'level', 'area_id', 'district', 'resort', 'households', 'persons', 'income_pp_month',
             'median_hh_income', 'median_inc_pp', 'poverty_pct', 'avg_hh_size', 'kwh_month', 'oil_pct', 'gold_pct',
             'gov_pct', 'no_grid_pct', 'persons_poor_pct', 'unemployment_pct', 'airco_pct', 'car_pct', 'solar_pct']
SECTOR_COLS = ['period', 'area_id', 'sector_group', 'households']
BIN_COLS = ['period', 'area_id', 'bin_from', 'households', 'poor_households']
HOURLY_COLS = ['period', 'month', 'day_type', 'district', 'hour', 'electricity_mwh', 'solar_mwh', 'grid_mwh', 'battery_mwh', 'home_asleep', 'home_awake', 'travel', 'work',
               'school', 'out', 'away_gold_camp', 'car_trips', 'moped_trips', 'bus_passenger_trips']

DAY_COLS = ['date', 'hour', 'day_type', 'district', 'electricity_mwh', 'solar_mwh', 'grid_mwh', 'battery_mwh', 'home_asleep', 'home_awake',
            'travel', 'work', 'school', 'out', 'away_gold_camp', 'car_trips', 'moped_trips', 'bus_passenger_trips']

# official OCHA COD admin-2 names -> census resort names used by the population
COD_NAME = {('Brokopondo', 'Brownsweg'): 'Bronsweg', ('Brokopondo', 'Centrum'): 'Brokopondo Centrum',
            ('Brokopondo', 'Marechallkreek'): 'Marschalkreek', ('Marowijne', 'Moengo Tapu'): 'Moengotapoe',
            ('Marowijne', 'Wanhatti'): 'Wanhati', ('Nickerie', 'Oostelijke Polders'): 'Oostelijke polder',
            ('Nickerie', 'Westelijke Polders'): 'Westelijk polder', ('Para', 'Bigi Poika'): 'Bigi poika',
            ('Paramaribo', 'Tammenga'): 'Tamenga', ('Paramaribo', 'Weg Naar Zee'): 'Weg naar Zee',
            ('Saramacca', 'Calcutta'): 'Calcuta', ('Saramacca', 'Wayambo'): 'Wayamboweg',
            ('Wanica', 'De Nieuwe Grond'): 'De nieuwe grond'}


def parse_years(spec: str) -> list[int]:
    """'2027-2035' -> [2027, ..., 2035]; '2030' -> [2030]."""
    m = re.fullmatch(r'\s*(\d{4})\s*(?:-\s*(\d{4}))?\s*', spec or '')
    if not m:
        raise ValueError(f'bad years spec: {spec!r}')
    a, b = int(m.group(1)), int(m.group(2) or m.group(1))
    if b < a or a < 2027 or b > 2035:
        raise ValueError(f'years must be within 2027-2035: {spec!r}')
    return list(range(a, b + 1))


def period_sort_key(period: str) -> tuple[int, str]:
    """Baseline first, then years in order."""
    return (0, '') if period == 'Baseline' else (1, period)


def progress_fraction(periods_done: int, years: list[int]) -> float:
    """Share of the run done: the baseline plus one step per simulated year."""
    total = len(years) + 1
    return round(min(1.0, max(0.0, periods_done / total)), 3)


def sector_group(sector: str | None, mining_subsector: str | None) -> str:
    if sector == 'mining':
        sub = mining_subsector or ''
        if sub.startswith('oil'):
            return 'Oil'
        return 'Gold, small-scale' if sub == 'small_scale_gold' else 'Gold, large-scale & other mining'
    if not sector:
        return 'No earner (pension, transfers)'
    return GROUP.get(sector, 'Other services')


def resort_key(district: str, cod_name: str) -> str:
    return f'{district}/{COD_NAME.get((district, cod_name), cod_name)}'


def rows(records: list[dict], cols: list[str], run_id: int) -> list[tuple]:
    """Order dict records as table tuples with run_id first; missing keys become NULL."""
    return [(run_id, *[r.get(c) for c in cols]) for r in records]


def parse_progress_line(line: str) -> dict | None:
    """One JSON line written by sim.py --progress; None for blank or broken (half-written) lines."""
    line = line.strip()
    if not line:
        return None
    try:
        d = json.loads(line)
    except json.JSONDecodeError:
        return None
    return d if isinstance(d, dict) and 'kind' in d and 'scenario' in d else None


def hourly_rows(records: list[dict], period: str, run_id: int) -> list[tuple]:
    return rows([{'month': 0, **r, 'period': period} for r in records], HOURLY_COLS, run_id)   # month 0 = the whole year


def solar_rows(hh_ids: list[int], year: int, run_id: int) -> list[tuple]:
    """Households that put panels on their roof in `year` (2026 = panels they already had)."""
    return [(run_id, int(h), int(year)) for h in hh_ids]
