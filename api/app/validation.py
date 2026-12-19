import re

SCENARIOS = {'no_oil': 'No oil', 'oil_balanced': 'Oil money, half saved', 'oil_spend_more': 'Oil money, most spent',
             'oil_balanced_solar': 'Oil money, half saved + rooftop solar',
             'oil_balanced_solar_battery': 'Oil money, half saved + rooftop solar + home batteries'}
HOURS = ('off', 'sample', 'full')
METRICS = ('households', 'persons', 'income_pp_month', 'median_hh_income', 'median_inc_pp', 'poverty_pct', 'avg_hh_size',
           'kwh_month', 'oil_pct', 'gold_pct', 'gov_pct', 'no_grid_pct', 'persons_poor_pct', 'unemployment_pct', 'airco_pct', 'car_pct', 'solar_pct')
DAY_TYPES = ('weekday', 'sunday')


def valid_years(spec: str) -> bool:
    m = re.fullmatch(r'(\d{4})(?:-(\d{4}))?', spec or '')
    if not m:
        return False
    a, b = int(m.group(1)), int(m.group(2) or m.group(1))
    return 2027 <= a <= b <= 2035


def valid_period(p: str) -> bool:
    return p == 'Baseline' or bool(re.fullmatch(r'20(2[7-9]|3[0-5])', p or ''))
