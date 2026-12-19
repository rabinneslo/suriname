"""Suriname household simulation v2 (Polars): oil money from 2028, yearly economy + hourly household life, 2026-2035.

Usage:
  python3 -I sim.py SYNTH_DIR OUT_DIR [--hours sample|full|off] [--scenarios a,b] [--years 2027-2035] [--seed 1]

Layers
  * Yearly economic loop (same rules as v1 simulate.py): oil revenue -> spending rule -> jobs, wages, transfers,
    prices (Dutch disease), household growth and migration, airco/car adoption.
  * Hourly layer, run inside every simulated year on that year's households: every person's hour-by-hour activity
    (home asleep / home awake / travelling / work / school / out), trips by car, moped and minibus, and each
    household's electricity use per hour (base load, lights and appliances when people are awake at home, airco
    when people are home and it is hot). Each household's hours add up to its yearly electricity use.
    --hours sample: 1 weekday, 1 Saturday and 1 Sunday per month (864 hours a year), weighted to the full year.
    --hours full:   all 8,760 hours of every year (about 10-15 minutes per scenario on 4 cores).
  * Electricity (power.py): household kWh calibrated to EBS's residential sales; rooftop solar netted hour by hour;
    system peak = households + business load + losses against firm capacity; what panels do to EBS's bills, the state's
    cost and, under cost-recovery tariffs, everyone else's price (scenario oil_balanced_solar: higher incomes buy panels).

Outputs per scenario folder: areas.json, sectors.json, income_bins.json (map format, periods Baseline, 2027..2035),
hourly_district.parquet (one row per simulated day, hour and district), hourly_profile.json (typical weekday and
Sunday per district and year, for the map). Top level: national.csv (yearly), hourly_national.csv (yearly hourly
checks: peak load, AM peak trips).
Money: SRD per month in 2026 prices (real). Numbers marked GUESS are assumptions to replace with data.
"""
import sys, os, json, argparse, time, datetime as dt
import numpy as np, polars as pl
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # -I leaves the script's folder off sys.path
import power as P
import demography as D
import budget as B

ap = argparse.ArgumentParser()
ap.add_argument('src'); ap.add_argument('out')
ap.add_argument('--hours', default='sample', choices=['sample', 'full', 'off'])
ap.add_argument('--scenarios', default='no_oil,oil_balanced,oil_spend_more,oil_balanced_solar')
ap.add_argument('--battery-mode', default='grid', choices=P.BATTERY_MODES, help='how home batteries are used (see power.py)')
ap.add_argument('--tariff', default='decree_115', choices=P.TARIFF_DESIGNS, help='how rooftop solar is billed (see power.py)')
ap.add_argument('--years', default='2027-2035')
ap.add_argument('--seed', type=int, default=1)
ap.add_argument('--demography', default='on', choices=['on', 'off'], help='people age, are born, die, leave home and emigrate (demography.py); off: households grow by district weights')
ap.add_argument('--progress', default='', help='append JSON lines per scenario and year here (used by the worker for live updates)')
A = ap.parse_args()
y0, y1 = map(int, A.years.split('-')); YEARS = list(range(y0, y1 + 1))

# ------------------------------------------------------------------------------------------------ economy inputs
SRD_PER_USD_2026 = 41.0          # implied in Staatsbegroting 2026
NONOIL_GDP_2026 = 200e9          # SRD/yr. GUESS from budget resources ~58 bn = 27.4% of GDP (IMF 2025 Art. IV)
OIL_REV_USD = {2027: 0, 2028: 0.30, 2029: 0.90, 2030: 1.20, 2031: 1.40, 2032: 1.40, 2033: 1.40, 2034: 1.40, 2035: 1.40}  # USD bn. GUESS path to ~1.4 bn plateau
OIL_LOCAL_JOBS = {2027: 600, 2028: 1500}   # shore base, Staatsolie, contractors. GUESS; 1,500 after 2028
NONOIL_REAL_WAGE_GROWTH = 0.010  # GUESS (IMF: non-oil growth 2-3%/yr)
HH_GROWTH = dict(Paramaribo=0.006, Wanica=0.034, Commewijne=0.035, Para=0.036, Saramacca=0.032,
                 Nickerie=0.003, Coronie=0.0, Marowijne=0.015, Brokopondo=0.005, Sipaliwini=0.0)   # census 2012-24, GUESS where missing
TRADABLE_SHARE_CPI = 0.6; DUTCH_KAPPA = 0.6; TRADABLE_EMPLOY_ELAST = 0.8                          # GUESS
WAGE_TIGHTNESS = 0.15; UNEMP_FLOOR = 0.5; FOREIGN_SHARE = 0.25; MAX_SECTOR_GROWTH = 0.25          # GUESS
EXPORT_SECTORS = {'agriculture': 0.6, 'manufacturing': 0.4, 'mining_gold': 1.0}
LOCAL_SERVICE_SECTORS = ['retail', 'hospitality', 'transport', 'other_services', 'administrative_services']
LOCAL_SPEND_SHARE = 0.45; LABOUR_SHARE = dict(investment=0.35, services=0.5)                     # GUESS
GRID_KG_CO2_PER_KWH = 0.45; KG_CO2_PER_LITRE = 2.4                                                # GUESS
TAX_RECYCLE = 1.0                  # share of the extra tax revenue the state spends like oil money. GUESS
FUND_REAL_RETURN = 0.03; DEBT_INTEREST = 0.07                                                     # GUESS
USES = dict(investment=0.40, gov_jobs=0.125, gov_wages=0.125, aov=0.10, child=0.075, social=0.075, power=0.10)
SCENARIOS = {
    'no_oil': dict(label='No oil (counterfactual)', oil=False),
    'oil_balanced': dict(label='Oil money, half saved', oil=True, save=0.50, debt=0.15, spend=0.35, uses=USES),
    'oil_spend_more': dict(label='Oil money, most spent', oil=True, save=0.15, debt=0.05, spend=0.80, uses=USES),
    # as oil_balanced, plus rooftop solar bought by owner-occupiers with higher incomes (uptake rules in power.py)
    'oil_balanced_solar': dict(label='Oil money, half saved + rooftop solar', oil=True, save=0.50, debt=0.15, spend=0.35, uses=USES, solar=True),
    # the same, and every new solar household also gets a home battery that is emptied in the evening (power.py)
    'oil_balanced_solar_battery': dict(label='Oil money, half saved + rooftop solar + home batteries', oil=True, save=0.50, debt=0.15,
                                       spend=0.35, uses=USES, solar=True, battery=True),
}

# ------------------------------------------------------------------------------------------------ hourly inputs
COMMUTE_MIN = dict(Paramaribo=20, Wanica=28, Commewijne=30, Para=35, Saramacca=30, Nickerie=15, Coronie=15,
                   Marowijne=20, Brokopondo=20, Sipaliwini=10)     # GUESS, mean 24 min in the traffic model
WORK_START = dict(gov=7.0, private=7.5)                            # government 07:00-14:30, private 07:30-16:30. GUESS
SHIFT_SECTORS = {'hospitality': 0.5, 'education_health': 0.2, 'transport': 0.3, 'mining_oil': 0.5}   # share on shifts. GUESS
WEEKEND_WORK = {'Sat': dict(retail=0.7, hospitality=0.7, transport=0.5, other_services=0.4, household_employer=0.4,
                            agriculture=0.6, mining_gold=0.9, mining_oil=0.5, default=0.1),
                'Sun': dict(hospitality=0.5, education_health=0.25, transport=0.25, mining_gold=0.9, mining_oil=0.5, default=0.04)}
ATTEND = 0.92                                                     # weekday share of workers at work. GUESS (traffic model)
SCHOOL_ENROL = 0.92; SCHOOL_HOURS = (7, 13)                       # GUESS; school year Oct-Jul, holiday Aug-Sep
SCHOOL_HOLIDAY_MONTHS = {8, 9}


def easter(y):
    a = y % 19; b, c = divmod(y, 100); d, e = divmod(b, 4); g = (8 * b + 13) // 25
    h = (19 * a + b - d - g + 15) % 30; j, k = divmod(c, 4); m = (a + 11 * h) // 319
    r = (2 * e + 2 * j - k - h + m + 32) % 7; n = (h - m + r + 90) // 25; p = (h - m + r + n + 19) % 32
    return dt.date(y, n, p)


def holidays(y):
    """public holidays that fall on a fixed date or follow Easter (New Year, Day of Liberation and Innovation, Good
    Friday, Easter Monday, Labour Day, Keti Koti, Indigenous People's Day, Day of the Maroons, Independence Day,
    Christmas). Holi, Eid and Divali follow other calendars and are left out for now."""
    e = easter(y)
    return {dt.date(y, 1, 1), dt.date(y, 2, 25), e - dt.timedelta(2), e + dt.timedelta(1), dt.date(y, 5, 1), dt.date(y, 7, 1),
            dt.date(y, 8, 9), dt.date(y, 10, 10), dt.date(y, 11, 25), dt.date(y, 12, 25), dt.date(y, 12, 26)}


def day_type(d):
    """weekday, saturday or sunday; a public holiday counts as a Sunday"""
    if d.weekday() == 6 or d in holidays(d.year): return 'sunday'
    return 'saturday' if d.weekday() == 5 else 'weekday'
ERRAND_P = dict(worker=0.3, other=0.45)                           # GUESS share making a shopping/errand trip a day
SSG_AWAY = 0.75                                                   # small-scale gold workers away at the camps. GUESS
# electricity (kW) GUESS, then scaled per household to its yearly kWh
KW_BASE = 0.22; KW_AWAKE = 0.10; KW_EVENING = 0.25; KW_AIRCO_NIGHT = 0.9; KW_AIRCO_DAY = 0.6
HEAT = {1: 0.85, 2: 0.9, 3: 0.95, 4: 0.95, 5: 0.9, 6: 0.9, 7: 0.95, 8: 1.1, 9: 1.2, 10: 1.2, 11: 1.1, 12: 0.9}   # GUESS: hottest in the long dry season

DISTRICTS = ['Paramaribo', 'Wanica', 'Commewijne', 'Nickerie', 'Para', 'Saramacca', 'Sipaliwini', 'Marowijne', 'Brokopondo', 'Coronie']
GROUP = {'public_administration': 'Government', 'education_health': 'Education & health', 'agriculture': 'Agriculture & fishing',
         'manufacturing': 'Industry & construction', 'construction': 'Industry & construction', 'utilities': 'Industry & construction',
         'retail': 'Trade, transport & hospitality', 'transport': 'Trade, transport & hospitality', 'hospitality': 'Trade, transport & hospitality',
         'administrative_services': 'Other services', 'other_services': 'Other services', 'household_employer': 'Other services'}
SECTORS = ['Oil', 'Gold, large-scale & other mining', 'Gold, small-scale', 'Government', 'Education & health', 'Industry & construction',
           'Trade, transport & hospitality', 'Agriculture & fishing', 'Other services', 'No earner (pension, transfers)']
BINS = [0, 2000, 4000, 6000, 8000, 10000, 12500, 15000, 20000, 25000, 30000, 40000]
ACTS = ['home_asleep', 'home_awake', 'travel', 'work', 'school', 'out', 'away_gold_camp']

# ------------------------------------------------------------------------------------------------ data
H0 = pl.read_csv(os.path.join(A.src, 'households.csv'), infer_schema_length=20000).sort('hh_id')
P0 = (pl.read_csv(os.path.join(A.src, 'persons.csv'), infer_schema_length=20000)
      .filter(pl.col('living_quarters') == 'private_household'))
hix = dict(zip(H0['hh_id'].to_list(), range(H0.height)))
P0 = P0.with_columns(pl.col('hh_id').replace_strict(hix, return_dtype=pl.Int64).alias('h'),
                     pl.when(pl.col('mining_subsector').cast(pl.Utf8).str.starts_with('oil')).then(pl.lit('mining_oil'))
                       .when(pl.col('sector') == 'mining').then(pl.lit('mining_gold'))
                       .otherwise(pl.col('sector').fill_null('')).alias('sec'),
                     (pl.col('employment_position') == 'employee_government').fill_null(False).alias('gov'),
                     pl.col('employment_position').is_in(['employee_government', 'employee_parastatal']).fill_null(False).alias('govany'),
                     (pl.col('mining_subsector') == 'small_scale_gold').fill_null(False).alias('ssg'))
DEMOG = A.demography == 'on'
N_REAL, SINK = H0.height, -1
if DEMOG:   # empty rows for babies and new households (weight 0 until used)
    H0, P0, N_REAL, SINK = D.add_slots(H0, P0)
nH, nP = H0.height, P0.height
hcol = lambda c: H0[c].to_numpy()
pcol = lambda c: P0[c].to_numpy()

def logit_fit(x, y):
    X = np.c_[np.ones_like(x), x]; b = np.zeros(2)
    for _ in range(25):
        p = 1 / (1 + np.exp(-X @ b)); W = p * (1 - p)
        b += np.linalg.solve(X.T @ (X * W[:, None]) + 1e-6 * np.eye(2), X.T @ (y - p))
    return b

def wmedian(df, val, by):
    """Weighted median of `val` (weights w) per group, in Polars."""
    s = df.sort(by + [val]).with_columns(pl.col('w').cum_sum().over(by).alias('_c'), pl.col('w').sum().over(by).alias('_t'))
    return s.filter(pl.col('_c') >= pl.col('_t') / 2).group_by(by).agg(pl.col(val).first().alias(val + '_med'))

# ------------------------------------------------------------------------------------------------ hourly layer
from numba import njit

@njit(cache=True)
def _blk(act, trips, dep, tv, s, length, code):
    e = s + length; back = e % 24.0; d = dep % 24.0
    for k in range(24):
        h = k + 0.5
        if (h >= s and h < e) or (h + 24 >= s and h + 24 < e):
            act[k] = code
        elif (h >= d and h < d + tv) or (h >= back and h < back + tv):
            act[k] = 2
    trips[int(d) % 24] += 1; trips[int(back) % 24] += 1

@njit(cache=True)
def day_kernel(seed, dtype, school_on, heat, hstart, order, pdist, pw, emp, gov, p_att, shift_p, shift_draw, commute,
               student, wake, sleep, age, away, mode, air, scale, hdist, hw,
               kw_base, kw_awake, kw_evening, kw_air_night, kw_air_day, err_worker, err_other,
               kwp, sol, ongrid, bat, bat_kw, bat_eff, bat_from, bat_to, bat_grid,
               hh_kw, hh_imp, hh_exp, hh_imp0, hh_exp0, dist_kw, dist_act, dist_trips, dist_grid, dist_solar, dist_bat):
    """One day for all households. dtype 0 weekday, 1 Saturday, 2 Sunday. Adds into the dist_* arrays.
    Rooftop solar (kwp kWp, sol = kW per kWp by hour) is netted hour by hour: hh_imp / hh_exp are the day's kWh from and
    to the grid; dist_grid is the grid households' net load, dist_solar the panels' output.
    Home batteries (bat kWh; bat_kw kW; bat_eff round trip) start the day empty, store the panels' surplus and give it
    back from hour bat_from: with bat_grid evenly over the hours up to bat_to, also into the grid; otherwise only to
    cover the house's own use, until empty. hh_imp0 / hh_exp0: the same day
    without the battery; dist_bat: battery output (discharge minus charge)."""
    np.random.seed(seed)
    act = np.zeros(24, np.int64); trips = np.zeros(24, np.int64)
    awake_c = np.zeros(24); any_c = np.zeros(24)
    nH = len(hstart) - 1
    for h in range(nH):
        awake_c[:] = 0.0; any_c[:] = 0.0
        for j in range(hstart[h], hstart[h + 1]):
            i = order[j]
            for k in range(24):
                hr = k + 0.5
                act[k] = 1 if (hr >= wake[i] and hr < sleep[i]) else 0
                trips[k] = 0
            if away[i]:
                for k in range(24): act[k] = 6
            else:
                works = emp[i] and (np.random.random() < p_att[i])
                if works:
                    if shift_draw[i] < shift_p[i]:
                        st = 15.0 if shift_draw[i] < shift_p[i] / 2 else 23.0
                    else:
                        st = (7.0 if gov[i] else 7.5) + 0.25 * np.random.standard_normal()
                    ln = 7.5 if gov[i] else 9.0
                    _blk(act, trips, st - commute[i], commute[i], st, ln, 3)
                if school_on and student[i]:
                    c = min(commute[i], 0.4)
                    _blk(act, trips, 7.0 - c, c, 7.0, 6.0, 4)
                if age[i] >= 12:
                    p = (err_worker if works else err_other) * (1.3 if dtype == 1 else 1.0)
                    if np.random.random() < p:
                        r = np.random.random()
                        if works: t0 = 17.5 + 2 * r
                        elif r < 0.6: t0 = 9 + 5 * r
                        else: t0 = 15.5 + 3 * (r - 0.6) / 0.4
                        if act[min(int(t0), 23)] <= 1:
                            _blk(act, trips, t0, 0.25, t0 + 0.25, 1.25, 5)
            pd_ = pdist[i]; w_ = pw[i]; m_ = mode[i]
            for k in range(24):
                a = act[k]
                if a == 1: awake_c[k] += 1
                if a <= 1: any_c[k] += 1
                dist_act[pd_, k, a] += w_
                if trips[k] > 0: dist_trips[pd_, k, m_] += w_ * trips[k]
        tot = 0.0; hd = hdist[h]; imp = 0.0; exp = 0.0; imp0 = 0.0; exp0 = 0.0; soc = 0.0
        for k in range(24):
            hr = k + 0.5
            ev = 1.0 if (hr >= 18 and hr < 23) else 0.0
            nt = 1.0 if (hr >= 22 or hr < 6) else 0.0
            hot = 1.0 if (hr >= 13 and hr < 22) else 0.0
            kw = kw_base + kw_awake * min(awake_c[k], 4.0) + (kw_evening * ev if awake_c[k] > 0 else 0.0)
            if air[h] > 0:
                kw += heat * ((kw_air_night * nt if any_c[k] > 0 else 0.0) + (kw_air_day * hot if awake_c[k] > 0 else 0.0))
            kw *= scale[h]
            tot += kw
            dist_kw[hd, k] += kw * hw[h]
            if ongrid[h] > 0:
                gen = kwp[h] * sol[k]; net = kw - gen
                if net > 0: imp0 += net
                else: exp0 -= net
                b = 0.0
                if bat[h] > 0:
                    if bat_grid and k >= bat_from and k < bat_to:  # programme: spread over the window, export allowed
                        b = min(bat_kw, soc / (bat_to - k)); soc -= b
                    elif net < 0:                                  # store the surplus
                        c = min(-net, bat_kw, (bat[h] - soc) / bat_eff)
                        soc += c * bat_eff; b = -c
                    elif not bat_grid and k >= bat_from:           # own use only, until empty
                        b = min(net, bat_kw, soc); soc -= b
                    net += -b
                if net > 0: imp += net
                else: exp -= net
                dist_grid[hd, k] += net * hw[h]
                dist_solar[hd, k] += gen * hw[h]
                dist_bat[hd, k] += b * hw[h]
        hh_kw[h] = tot; hh_imp[h] = imp; hh_exp[h] = exp; hh_imp0[h] = imp0; hh_exp0[h] = exp0

def year_days(year, mode):
    """(date, weight) pairs: every day, or 1 weekday + Saturday + Sunday per month weighted to the month."""
    if mode == 'full':
        d0 = dt.date(year, 1, 1)
        return [(d0 + dt.timedelta(k), 1.0) for k in range((dt.date(year + 1, 1, 1) - d0).days)]
    out = []
    for m in range(1, 13):
        days = [dt.date(year, m, d) for d in range(1, 32) if _ok(year, m, d)]
        wk = [d for d in days if d.weekday() < 5]; sa = [d for d in days if d.weekday() == 5]; su = [d for d in days if d.weekday() == 6]
        out += [(wk[len(wk) // 2], float(len(wk))), (sa[len(sa) // 2], float(len(sa))), (su[len(su) // 2], float(len(su)))]
    return out
def _ok(y, m, d):
    try: dt.date(y, m, d); return True
    except ValueError: return False

class Hourly:
    """Person schedules and household electricity, hour by hour. State comes from the economic loop each year."""
    def __init__(self, rng):
        self.rng = rng
        age = pcol('age'); self.age = age
        dist = pcol('district')
        self.commute = np.array([COMMUTE_MIN.get(d, 20) for d in dist]) * np.exp(0.5 * rng.standard_normal(nP) - 0.125) / 60
        self.enrol_draw = rng.random(nP)
        self.student = (age >= 4) & (age <= 17) & (self.enrol_draw < SCHOOL_ENROL)
        self.wake = np.clip(5.5 + 0.7 * rng.standard_normal(nP), 4, 9)          # GUESS
        self.sleep = np.clip(22.5 + 0.8 * rng.standard_normal(nP), 20.5, 25)    # GUESS
        self.shift_draw = rng.random(nP); self.away_draw = rng.random(nP); self.hh_draw = rng.random(nH)

    def prepare(self, st):
        """Per-year person attributes that do not change from day to day."""
        sec = st['sec']; n = len(sec); hrs = np.arange(24) + 0.5
        if 'age' in st:   # people grow older (demography)
            self.age = st['age']; self.student = (self.age >= 4) & (self.age <= 17) & (self.enrol_draw < SCHOOL_ENROL)
        u, inv = np.unique(sec.astype(str), return_inverse=True)
        lut = lambda tab, dflt: np.array([tab.get(x, dflt) for x in u])[inv]
        self.p_att = {'Wk': np.full(n, ATTEND), 'Sat': lut(WEEKEND_WORK['Sat'], WEEKEND_WORK['Sat']['default']),
                      'Sun': lut(WEEKEND_WORK['Sun'], WEEKEND_WORK['Sun']['default'])}
        self.shift_p = lut(SHIFT_SECTORS, 0.0)
        self.base_act = ((hrs[None, :] >= self.wake[:, None]) & (hrs[None, :] < self.sleep[:, None])).astype(np.int8)
        ph = st['ph']; o = np.lexsort((np.arange(n), ph)); rank = np.empty(n, np.int64)
        rank[o] = np.arange(n) - np.searchsorted(ph[o], ph[o])
        adult = self.age >= 18
        self.drive = adult & (st['ncar'][ph] > rank)
        self.moped = ~self.drive & st['moped'][ph] & (self.age >= 16)
        self.bus = ~self.drive & ~self.moped & (self.commute > 0.25)
        # school run by car: 55% of car households drive their pupils (one car trip per household, GUESS from traffic model)
        first_pupil = np.zeros(n, bool); sp = np.where(self.student)[0]
        _, fi = np.unique(ph[sp], return_index=True); first_pupil[sp[fi]] = True
        self.school_car = first_pupil & (st['ncar'][ph] > 0) & (self.hh_draw[ph] < 0.55)
        self.mode = np.where(self.drive | self.school_car, 0, np.where(self.moped, 1, np.where(self.bus | self.student, 2, 3))).astype(np.int64)
        self.away = st['emp'] & st['ssg'] & (self.away_draw < SSG_AWAY)
        self.st = st
        self.order = np.argsort(ph, kind='stable'); self.hstart = np.searchsorted(ph[self.order], np.arange(nH + 1))

    def day(self, date, scale, hw, hdist, pdist, pw, kwp=None, cloud=1.0, bat=None):
        """One day for every person via the compiled kernel -> household kWh that day (use, from grid, to grid),
        district x hour tallies."""
        st = self.st; dtype = {'weekday': 0, 'saturday': 1, 'sunday': 2}[day_type(date)]
        ND = len(DISTRICTS)
        hh_kw = np.zeros(nH); dist_kw = np.zeros((ND, 24)); dist_act = np.zeros((ND, 24, 7)); dist_trips = np.zeros((ND, 24, 4))
        hh_imp = np.zeros(nH); hh_exp = np.zeros(nH); dist_grid = np.zeros((ND, 24)); dist_solar = np.zeros((ND, 24))
        hh_imp0 = np.zeros(nH); hh_exp0 = np.zeros(nH); dist_bat = np.zeros((ND, 24))
        if kwp is None: kwp = np.zeros(nH)
        if bat is None: bat = np.zeros(nH)
        sol = P.solar_day(date.month, cloud)
        seed = int(self.rng.integers(1 << 30))
        day_kernel(seed, dtype, dtype == 0 and date.month not in SCHOOL_HOLIDAY_MONTHS, HEAT[date.month], self.hstart, self.order,
                   pdist, pw, st['emp'], st['gov'], self.p_att[['Wk', 'Sat', 'Sun'][dtype]], self.shift_p, self.shift_draw, self.commute,
                   self.student, self.wake, self.sleep, self.age, self.away, self.mode, st['air'], scale, hdist, hw,
                   KW_BASE, KW_AWAKE, KW_EVENING, KW_AIRCO_NIGHT, KW_AIRCO_DAY, ERRAND_P['worker'], ERRAND_P['other'],
                   kwp, sol, st['ongrid'], bat, P.BATTERY_KW, P.BATTERY_EFF, P.BATTERY_FROM, P.BATTERY_TO, A.battery_mode == 'grid',
                   hh_kw, hh_imp, hh_exp, hh_imp0, hh_exp0, dist_kw, dist_act, dist_trips, dist_grid, dist_solar, dist_bat)
        return dict(hh_kw=hh_kw, hh_imp=hh_imp, hh_exp=hh_exp, hh_imp0=hh_imp0, hh_exp0=hh_exp0, kw=dist_kw, act=dist_act,
                    trips=dist_trips, grid=dist_grid, solar=dist_solar, bat=dist_bat,
                    dtype=dtype, sol=sol)

    def _block(self, act, trips, who, dep, travel, start, length, code):
        hrs = np.arange(24) + 0.5
        idx = np.where(who)[0]
        if len(idx) == 0: return
        d = (dep[idx] % 24)[:, None]; s = start[idx][:, None]; e = s + length[idx][:, None]; back = e % 24
        tv = travel[idx][:, None]; H = hrs[None, :]
        inside = ((H >= s) & (H < e)) | ((H + 24 >= s) & (H + 24 < e))
        tr = (((H >= d) & (H < d + tv)) | ((H >= back) & (H < back + tv))) & ~inside
        sub = act[idx]; sub[inside] = code; sub[tr] = 2; act[idx] = sub
        np.add.at(trips, (idx, d[:, 0].astype(int) % 24), 1); np.add.at(trips, (idx, back[:, 0].astype(int) % 24), 1)

def run_hourly(HL, st, year, mode, hh_dist_code, w):
    """Simulate the year's days; each household's hours are scaled to add up to its yearly kWh. Returns the district x
    hour table, each household's monthly kWh from and to the grid and from its panels, and the national system load
    per simulated hour."""
    HL.prepare(st)
    pdist = hh_dist_code[st['ph']]; pw = w[st['ph']]
    days = year_days(year, 'sample')
    raw = np.zeros(nH); one = np.ones(nH)
    for d, wt in days:
        raw += wt * HL.day(d, one, w, hh_dist_code, pdist, pw)['hh_kw']
    scale = st['kwh'] * 12 / np.maximum(raw, 1e-9)
    use = days if mode == 'sample' else year_days(year, 'full')
    parts = []; imp = np.zeros(nH); exp = np.zeros(nH); imp0 = np.zeros(nH); exp0 = np.zeros(nH); gen = np.zeros(nH); sysh = []; wsum = 0.0
    crng = np.random.default_rng(A.seed * 1000 + year)        # sunshine: the same days in every scenario
    ND = len(DISTRICTS); dn = np.repeat(np.array(DISTRICTS), 24); hr = np.tile(np.arange(24), ND)
    for d, wt in use:
        r = HL.day(d, scale, w, hh_dist_code, pdist, pw, st['kwp'], P.cloud_factor(crng), st['bat'])
        imp += wt * r['hh_imp']; exp += wt * r['hh_exp']; gen += wt * st['kwp'] * r['sol'].sum(); wsum += wt
        imp0 += wt * r['hh_imp0']; exp0 += wt * r['hh_exp0']
        dtyp = day_type(d)
        c = {'year': np.full(ND * 24, year), 'date': [d] * (ND * 24), 'hour': hr, 'day_type': [dtyp] * (ND * 24),
             'days_represented': np.full(ND * 24, wt), 'district': dn, 'electricity_mwh': r['kw'].ravel() / 1000,
             'solar_mwh': r['solar'].ravel() / 1000, 'grid_mwh': r['grid'].ravel() / 1000, 'battery_mwh': r['bat'].ravel() / 1000}
        for a, nm in enumerate(ACTS): c[nm] = r['act'][:, :, a].ravel()
        for m_, nm in enumerate(('car_trips', 'moped_trips', 'bus_passenger_trips')): c[nm] = r['trips'][:, :, m_].ravel()
        parts.append(pl.DataFrame(c))
        nr = P.nonres_mw(r['dtype'], HEAT[d.month], year)
        res_net = r['grid'].sum(0) / 1000; sol_mw = r['solar'].sum(0) / 1000; bat_mw = r['bat'].sum(0) / 1000
        res_gross = res_net + sol_mw + bat_mw
        sysh += [{'hour': k, 'res_gross_mw': res_gross[k], 'solar_mw': sol_mw[k], 'battery_mw': bat_mw[k], 'nonres_mw': nr[k]} for k in range(24)]
    # the day weights add up to the days of the year: yearly kWh / 12 = an average month
    return pl.concat(parts), dict(imp=imp / 12, exp=exp / 12, imp0=imp0 / 12, exp0=exp0 / 12, gen=gen / 12), sysh

# ------------------------------------------------------------------------------------------------ economic loop
def hourly_profile(hr):
    """Average weekday and Sunday per district, year and hour, weighted by the days each simulated day stands for:
    for the whole year (month 0) and for each month (heat, school holidays and sunshine differ by month)."""
    cols = ['electricity_mwh', 'solar_mwh', 'grid_mwh', 'battery_mwh'] + ACTS + ['car_trips', 'moped_trips', 'bus_passenger_trips']
    cols = [c for c in cols if c in hr.columns]
    h = hr.filter(pl.col('day_type') != 'saturday').with_columns(pl.col('date').cast(pl.Date).dt.month().cast(pl.Int64).alias('month'))
    agg = [(pl.col(c) * pl.col('days_represented')).sum() / pl.col('days_represented').sum() for c in cols]
    year = h.group_by(['year', 'day_type', 'district', 'hour']).agg(agg).with_columns(pl.lit(0, pl.Int64).alias('month'))
    month = h.group_by(['year', 'month', 'day_type', 'district', 'hour']).agg(agg)
    return pl.concat([year, month.select(year.columns)]).sort(['year', 'month', 'day_type', 'district', 'hour'])

def emit(line):
    if not A.progress: return
    with open(A.progress, 'a') as f:
        f.write(json.dumps(line, separators=(',', ':'), default=str) + '\n')

def run(key, sc, base_income_path, want_hours=True):
    rng = np.random.default_rng(A.seed)
    hh_size = hcol('hh_size').astype(float); district = hcol('district').copy(); resort = hcol('resort').copy()
    w = np.ones(nH); w[N_REAL:] = 0.0        # slot households (demography) count once used
    inkind0 = hcol('income_inkind').astype(float); informal0 = hcol('income_informal').astype(float)
    remit0 = hcol('remittances').astype(float)
    base_tr = (hcol('occ_pension') + hcol('property_income')).astype(float)
    n60 = hcol('n_elderly_60plus').copy(); aovh = hcol('aov')
    aov0 = (aovh + 1000 * (aovh > 0) * n60).astype(float)
    other_tr0 = (hcol('koopkracht_supplement') - 1000 * (aovh > 0) * n60 + hcol('fbmmeb') + hcol('fbhh')).astype(float)
    akb0 = hcol('akb').astype(float); kids = hcol('n_children_0_17').copy()
    pov_line = hcol('poverty_line').astype(float)
    pc0 = hcol('income_total') / hh_size
    lnpc0 = np.log1p(pc0)
    pcr = (np.argsort(np.argsort(pc0)) + 1) / nH
    sT = 0.75 - 0.25 * pcr                               # tradable share of spending, poorer buy more imports. GUESS
    b_air = logit_fit(lnpc0, hcol('has_airco').astype(float)); b_car = logit_fit(lnpc0, (hcol('n_car') > 0).astype(float))
    air = hcol('has_airco').astype(bool).copy(); ncar = hcol('n_car').astype(int).copy()
    moped = (hcol('has_scooter') + hcol('has_motorcycle') > 0)
    kwh = hcol('electricity_kwh_month').astype(float).copy(); fuel = hcol('vehicle_fuel_l_month').astype(float).copy()
    nogrid = ~np.isin(hcol('energy_source'), ['grid_EBS', 'grid_government_DEV'])
    # calibration: households on the grid together buy EBS's residential sales (power.py); off-grid use scales the same
    ongrid = np.isin(hcol('energy_source'), P.GRID_SOURCES)
    kwh_cal = P.calibration_factor(kwh, ongrid); kwh *= kwh_cal
    # rooftop solar: panels the census already counts (small, GUESS) in every scenario; new ones only in solar scenarios
    kwp = np.where(ongrid & (hcol('has_solar_panels') > 0), P.KWP_EXISTING, 0.0)
    roof_ok = P.eligible_roof(hcol('tenure'), hcol('dwelling_type'), ongrid)
    solar_draw = np.random.default_rng(A.seed + 7).random(nH)
    solar_year = np.where(kwp > 0, 2026, 0)
    bat = np.zeros(nH)                                                # home battery, kWh
    power_stats = {}
    fuel_new_car = {d: fuel[(district == d) & (ncar > 0)].mean() for d in DISTRICTS}
    social_clients = (hcol('fbhh') > 0) | (hcol('fbmmeb') > 0) | hcol('kkv_eligible').astype(bool)
    emp = pcol('labour_status') == 'employed'; unemp = pcol('labour_status') == 'unemployed'
    earn0 = pcol('earnings').astype(float).copy(); earn = earn0.copy()
    sec = pcol('sec').astype(object).copy(); gov = pcol('gov').copy(); govany = pcol('govany'); ssg = pcol('ssg')
    ph = pcol('h').astype(np.int64).copy(); age = pcol('age').astype(np.int64).copy()
    ssg = ssg.copy(); govany = govany.copy()
    rel = pcol('relation').astype(object).copy(); sex = pcol('sex').astype(object).copy()
    pool_inactive = (pcol('labour_status') == 'inactive') & (age >= 20) & (age < 60)
    secs = sorted(set(sec) - {''}); wage_idx = {s: 1.0 for s in secs}
    sec_earn = {s: earn0[(sec == s) & emp & (earn0 > 0)] for s in secs}
    n0 = {s: int(((sec == s) & emp).sum()) for s in secs}
    unemp0 = unemp.sum(); ssg0 = (ssg & emp).sum()
    fund = debt_repaid = app = 0.0; foreign_jobs = {}; gov_raise = 0.0
    aov_up = child_up = 0.0; informal_idx = 1.0
    social_add = np.zeros(nH); power_add = np.zeros(nH)
    HL = Hourly(np.random.default_rng(A.seed + 100)) if (A.hours != 'off' and want_hours) else None
    hourly = []
    out_rows = {'areas': [], 'sectors': [], 'income_bins': []}; nat_rows = []

    # ---- demography: people age, are born, die, leave home and emigrate (demography.py)
    pl_pc = pov_line / np.maximum(hh_size, 1)                 # poverty line per person, kept per household
    n60h = n60.astype(float)
    AOV_PP = float(aov0.sum() / max(1, n60h[aov0 > 0].sum())) # AOV per person of 60+ (universal)
    AKB_PC = float(akb0.sum() / max(1, kids.sum()))           # child allowance per child
    Dg = D.Demography(dict(age=age, sex=sex, rel=rel, ph=ph, emp=emp, unemp=unemp, earn0=earn0, sec=sec, gov=gov,
                           govany=govany, ssg=ssg, pool_inactive=pool_inactive, w=w), N_REAL, SINK,
                      np.random.default_rng(A.seed + 500)) if DEMOG else None
    demog_year = {}
    WORK_AGE0 = float(((ph != SINK) & (age >= 18) & (age < 65)).sum())

    def people_counts():
        alive = Dg.alive
        size = np.bincount(ph[alive], minlength=nH).astype(float)
        return size, np.bincount(ph[alive & (age < 18)], minlength=nH), np.bincount(ph[alive & (age >= 60)], minlength=nH)

    def demography_step(t):
        """age everyone a year; births, deaths, emigrants, new households; household attributes follow their people"""
        old_size = hh_size.copy()
        new, origin = Dg.step(t)
        if len(new):
            loc = Dg.suburb(len(new), district, resort, origin, w)
            district[new] = district[loc]; resort[new] = resort[loc]
            w[new] = 1.0
            # a young household: no rent, remittances or transfers of its own yet, no airco, car, panels or battery
            for arr in (inkind0, informal0, remit0, base_tr, other_tr0, social_add, power_add, bat, kwp):
                arr[new] = 0.0
            air[new] = False; ncar[new] = 0; moped[new] = False; fuel[new] = 0.0; solar_year[new] = 0
            social_clients[new] = False; roof_ok[new] = False
            nogrid[new] = nogrid[loc]; ongrid[new] = ongrid[loc]
            sT[new] = sT[origin]; lnpc0[new] = lnpc0[origin]; pl_pc[new] = pl_pc[origin]; prev_hh[new] = 0.0
            kwh[new] = kwh[origin] / np.maximum(old_size[origin], 1) * 2.0
            old_size[new] = 2.0
        # retirement at 65 frees a job; a young person in the same district takes it
        retire = np.flatnonzero(Dg.alive & emp & (age == 65) & (rng.random(nP) < 0.5))
        pdist_ = district[ph]
        for d in np.unique(pdist_[retire]):
            r = retire[pdist_[retire] == d]
            pool = np.flatnonzero(Dg.alive & ~emp & (unemp | pool_inactive) & (age >= 18) & (age < 40) & (pdist_ == d))
            k = rng.choice(pool, min(len(r), len(pool)), replace=False) if len(pool) else np.zeros(0, int)
            rr = r[:len(k)]
            emp[k] = True; unemp[k] = False; pool_inactive[k] = False; sec[k] = sec[rr]; gov[k] = gov[rr]
            earn0[k] = earn0[rr] * 0.8                              # starters earn a bit less
            emp[r] = False; earn0[r] = 0.0; sec[r] = ''; gov[r] = False
        # turning 18: most become available for work, some look for it
        adult = np.flatnonzero(Dg.alive & (age == 18))
        pool_inactive[adult] = True
        unemp[adult[rng.random(len(adult)) < 0.1]] = True
        size, kid, old = people_counts()
        gone = (w > 0) & (size == 0)
        w[gone] = 0.0                                          # died out or emigrated together
        hh_size[:] = np.maximum(size, 1)
        kids[:] = kid; n60[:] = old
        aov0[:] = AOV_PP * old; akb0[:] = AKB_PC * kid
        pov_line[:] = pl_pc * hh_size
        ch = (w > 0) & (old_size > 0) & (hh_size != old_size)
        kwh[ch] *= (hh_size[ch] / old_size[ch]) ** 0.4
        live = Dg.alive
        demog_year[t] = {**Dg.stats[t], 'median_age': float(np.median(age[live])),
                         'share_60plus_pct': round(100 * float((age[live] >= 60).mean()), 1),
                         'children_0_17_pct': round(100 * float((age[live] < 18).mean()), 1)}

    def hh_income(PT):
        e = np.bincount(ph, weights=earn, minlength=nH)
        sold = inkind0 * PT; inf = informal0 * informal_idx; rem = remit0 * PT
        tr = aov0 * (1 + aov_up) + akb0 + kids * child_up + other_tr0 + social_add + power_add + base_tr
        return e, sold, inf, rem, tr

    def main_sector():
        me = np.full(nH, 'No earner (pension, transfers)', dtype=object)
        val = earn * emp; o = np.argsort(val); top = np.full(nH, -1); top[ph[o]] = o
        has = top >= 0; has[has] = val[top[has]] > 0
        t = top[has]; s = sec[t]
        me[has] = np.where(s == 'mining_oil', 'Oil', np.where(ssg[t], 'Gold, small-scale', np.where(s == 'mining_gold', 'Gold, large-scale & other mining',
                           np.array([GROUP.get(x, 'Other services') for x in s], dtype=object))))
        return me

    def record(period, PT, PN):
        n_before = {k: len(v) for k, v in out_rows.items()}
        e, sold, inf, rem, tr = hh_income(PT)
        inc = e + sold + inf + rem + tr
        real = inc / (sT * PT + (1 - sT) * PN)
        poor = real < pov_line
        df = pl.DataFrame({'district': district, 'resort': resort, 'w': w, 'size': hh_size, 'inc': real, 'pc': real / hh_size,
                           'poor': poor.astype(float), 'kwh': kwh, 'sg': main_sector().astype(str),
                           'gov': (np.bincount(ph, weights=((gov | govany) & emp), minlength=nH) > 0).astype(float),
                           'nogrid': nogrid.astype(float), 'unemp': np.bincount(ph, weights=unemp, minlength=nH),
                           'lf': np.bincount(ph, weights=unemp | emp, minlength=nH), 'air': air.astype(float), 'car': (ncar > 0).astype(float),
                           'solar': (kwp > 0).astype(float)})
        df = df.with_columns((pl.col('district') + '/' + pl.col('resort')).alias('area_id'), pl.lit('Suriname').alias('nation'),
                             pl.col('pc').map_batches(lambda x: pl.Series(np.array(BINS)[np.searchsorted(BINS, x.to_numpy(), side='right') - 1])).alias('bin'))
        W = pl.col('w')
        aggs = [W.sum().round(0).cast(pl.Int64).alias('households'), (W * pl.col('size')).sum().round(0).cast(pl.Int64).alias('persons'),
                ((W * pl.col('inc')).sum() / (W * pl.col('size')).sum()).round(0).cast(pl.Int64).alias('income_pp_month'),
                ((W * pl.col('poor')).sum() / W.sum() * 100).round(1).alias('poverty_pct'),
                ((W * pl.col('size')).sum() / W.sum()).round(2).alias('avg_hh_size'),
                ((W * pl.col('kwh')).sum() / W.sum()).round(0).cast(pl.Int64).alias('kwh_month'),
                ((W * (pl.col('sg') == 'Oil')).sum() / W.sum() * 100).round(2).alias('oil_pct'),
                ((W * pl.col('sg').str.starts_with('Gold')).sum() / W.sum() * 100).round(2).alias('gold_pct'),
                ((W * pl.col('gov')).sum() / W.sum() * 100).round(1).alias('gov_pct'),
                ((W * pl.col('nogrid')).sum() / W.sum() * 100).round(1).alias('no_grid_pct'),
                ((W * pl.col('poor') * pl.col('size')).sum() / (W * pl.col('size')).sum() * 100).round(1).alias('persons_poor_pct'),
                ((W * pl.col('unemp')).sum() / (W * pl.col('lf')).sum().clip(1) * 100).round(1).alias('unemployment_pct'),
                ((W * pl.col('air')).sum() / W.sum() * 100).round(1).alias('airco_pct'),
                ((W * pl.col('car')).sum() / W.sum() * 100).round(1).alias('car_pct'),
                ((W * pl.col('solar')).sum() / W.sum() * 100).round(2).alias('solar_pct')]
        cols = ['period', 'level', 'area_id', 'district', 'resort', 'households', 'persons', 'income_pp_month', 'median_hh_income', 'median_inc_pp',
                'poverty_pct', 'avg_hh_size', 'kwh_month', 'oil_pct', 'gold_pct', 'gov_pct', 'no_grid_pct', 'persons_poor_pct', 'unemployment_pct', 'airco_pct', 'car_pct', 'solar_pct']
        parts = []
        for level, by, extra in (('resort', ['district', 'resort'], None), ('district', ['district'], 'd'), ('national', ['nation'], 'n')):
            g = df.group_by(by).agg(aggs)
            g = g.join(wmedian(df, 'inc', by), on=by).join(wmedian(df, 'pc', by), on=by)
            g = g.with_columns(pl.col('inc_med').round(0).cast(pl.Int64).alias('median_hh_income'), pl.col('pc_med').round(0).cast(pl.Int64).alias('median_inc_pp'),
                               pl.lit(period).alias('period'), pl.lit(level).alias('level'))
            if level == 'resort': g = g.with_columns((pl.col('district') + '/' + pl.col('resort')).alias('area_id'))
            elif level == 'district': g = g.with_columns(pl.col('district').alias('area_id'), pl.lit('').alias('resort'))
            else: g = g.with_columns(pl.lit('Suriname').alias('area_id'), pl.lit('').alias('district'), pl.lit('').alias('resort'))
            parts.append(g.select(cols).sort('area_id'))
        areas = pl.concat(parts)
        out_rows['areas'] += areas.to_dicts()
        for by in ('area_id', 'district', 'nation'):
            s = df.group_by([by, 'sg']).agg(W.sum().alias('households'))
            full = pl.DataFrame({by: df[by].unique().to_list()}).join(pl.DataFrame({'sg': SECTORS}), how='cross')
            s = full.join(s, on=[by, 'sg'], how='left').fill_null(0)
            out_rows['sectors'] += s.select(pl.lit(period).alias('period'), pl.col(by).alias('area_id'), pl.col('sg').alias('sector_group'),
                                            pl.col('households').round(0).cast(pl.Int64)).sort(['area_id']).to_dicts()
            b = df.group_by([by, 'bin']).agg(W.sum().alias('households'), (W * pl.col('poor')).sum().alias('poor_households'))
            full = pl.DataFrame({by: df[by].unique().to_list()}).join(pl.DataFrame({'bin': BINS}), how='cross')
            b = full.join(b, on=[by, 'bin'], how='left').fill_null(0)
            out_rows['income_bins'] += b.select(pl.lit(period).alias('period'), pl.col(by).alias('area_id'), pl.col('bin').alias('bin_from'),
                                                pl.col('households').round(0).cast(pl.Int64), pl.col('poor_households').round(0).cast(pl.Int64)).sort(['area_id', 'bin_from']).to_dicts()
        nat = areas.filter(pl.col('level') == 'national').to_dicts()[0]
        if want_hours: emit({'scenario': key, 'kind': 'period', 'period': period, **{k: out_rows[k][n_before[k]:] for k in out_rows}})
        return inc, nat, e, sold, inf, rem, tr

    # ---- the state budget: taxes households pay and what the state pays them (budget.py)
    pos = pcol('employment_position').astype(object).copy()
    self_emp = np.isin(pos, ['own_account', 'employer', 'other', 'unpaid_family_worker'])
    budget = B.Budget(); tax_paid = {}
    U_inv = sc.get('uses', {}).get('investment', 0.0)

    def budget_year(year, oil_rev, spend, e, sold, inf, rem, tr):
        inc = e + sold + inf + rem + tr
        tx = B.household_taxes(earn, ~self_emp, ph, nH, inc, fuel)
        bn = lambda v: 12 * float((v * w).sum()) / 1e9
        sub = P.subject_subsidy(kwh) * ongrid
        # the survey's view of each line (scaled to the budget) and what the oil money adds to it (as it is)
        model = {'income_tax': bn(tx['income_tax']), 'vat': bn(tx['vat']), 'fuel_excise': bn(tx['fuel_excise']),
                 'wages': 12 * float(((gov & emp) * earn) @ w[ph]) / 1e9, 'aov': bn(aov0),
                 'child_allowance': bn(akb0), 'social_assistance': bn(other_tr0), 'electricity_subsidy': bn(sub)}
        extra = {'aov': bn(aov0 * aov_up), 'child_allowance': bn(kids * child_up), 'social_assistance': bn(social_add),
                 'electricity_subsidy': bn(power_add)}
        out = budget.year(model, extra, oil_rev, spend, debt_repaid, DEBT_INTEREST)
        inv = round(U_inv * spend / 1e9, 2) if sc['oil'] else 0.0      # oil money spent on public works
        out['budget_oil_investment_srd_bn'] = inv
        out['budget_spending_srd_bn'] = round(out['budget_spending_srd_bn'] + inv, 2)
        out['budget_balance_srd_bn'] = round(out['budget_balance_srd_bn'] - inv, 2)
        out['budget_saved_in_fund_srd_bn'] = round(sc.get('save', 0) * oil_rev / 1e9, 2)
        out['budget_debt_repaid_srd_bn'] = round(sc.get('debt', 0) * oil_rev / 1e9, 2)
        tax_paid[year] = out['budget_taxes_paid_by_households_srd_bn']
        if key == 'no_oil': base_income_path[('tax', year)] = tax_paid[year]
        return out

    def nat_row(year, oil_rev, spend, PT, PN, nat, e, sold, inf, rem, tr):
        pw = w[ph]
        nat_rows.append({'scenario': key, 'scenario_label': sc['label'], 'year': year, 'households': nat['households'], 'persons': nat['persons'],
             'income_pp_month': nat['income_pp_month'], 'median_inc_pp': nat['median_inc_pp'], 'median_hh_income': nat['median_hh_income'],
             'poverty_households_pct': nat['poverty_pct'], 'poverty_persons_pct': nat['persons_poor_pct'], 'unemployment_pct': nat['unemployment_pct'],
             'employed': int(round((emp * pw).sum())), 'construction_workers': int(round(((sec == 'construction') & emp) @ pw)),
             'gov_workers': int(round((gov & emp) @ pw)), 'small_scale_gold_workers': int(round((ssg & emp) @ pw)),
             'foreign_workers_hired': int(sum(foreign_jobs.values()) * (1.0 if DEMOG else w.mean())), **demog_year.get(year, {}), 'gov_pay_rise_pct': round(100 * gov_raise, 1),
             'real_appreciation_pct': round(100 * app, 1), 'tradable_price_idx': round(PT, 3), 'local_price_idx': round(PN, 3),
             'oil_revenue_srd_bn': round(oil_rev / 1e9, 1), 'oil_money_spent_srd_bn': round(spend / 1e9, 1),
             'fund_balance_srd_bn': round(fund / 1e9, 1), 'debt_repaid_srd_bn': round(debt_repaid / 1e9, 1),
             'hh_earnings_srd_bn_yr': round(12 * (e * w).sum() / 1e9, 1), 'hh_informal_inkind_srd_bn_yr': round(12 * ((sold + inf) * w).sum() / 1e9, 1),
             'hh_remittances_srd_bn_yr': round(12 * (rem * w).sum() / 1e9, 2), 'hh_transfers_pensions_srd_bn_yr': round(12 * (tr * w).sum() / 1e9, 1),
             'airco_pct': nat['airco_pct'], 'car_pct': nat['car_pct'],
             'household_electricity_gwh': round(12 * (kwh * w).sum() / 1e6), 'household_fuel_ml': round(12 * (fuel * w).sum() / 1e6, 1),
             'household_co2_kt': round(12 * ((kwh * GRID_KG_CO2_PER_KWH + fuel * KG_CO2_PER_LITRE) * w).sum() / 1e6),
             'small_scale_gold_activity_idx': round(100 * ((ssg & emp) @ pw) / ssg0, 1),
             'solar_households': int(round(((kwp > 0) * w).sum())), 'solar_mwp': round(float((kwp * w).sum()) / 1000, 1),
             'solar_investment_usd_mn': round(float((kwp * w).sum()) * 1000 * P.COST_USD_PER_WP / 1e6, 1),
             'battery_households': int(round(((bat > 0) * w).sum())), 'battery_mwh': round(float((bat * w).sum()) / 1000, 1),
             'battery_investment_usd_mn': round(float((bat * w).sum()) * P.BATTERY_USD_PER_KWH / 1e6, 1),
             **power_stats.get(year, {}), **budget_year(year, oil_rev, spend, e, sold, inf, rem, tr)})
        if want_hours: emit({'scenario': key, 'kind': 'national', 'year': year, 'row': nat_rows[-1]})

    dcode = np.array([DISTRICTS.index(d) for d in district])
    def hourly_year(year):
        if HL is None: return
        st = dict(emp=emp.copy(), sec=sec, gov=(gov | govany), ssg=ssg, ph=ph.copy(), age=age.copy(), air=air.astype(float), kwh=kwh.copy(), ncar=ncar, moped=moped,
                  kwp=kwp.copy(), ongrid=ongrid.astype(float), bat=bat.copy())
        t0 = time.time(); hr_, mon, sysh = run_hourly(HL, st, year, A.hours, np.array([DISTRICTS.index(d) for d in district]), w)
        hourly.append(hr_)
        print(f'  {key} {year} hourly ({A.hours}) {time.time() - t0:.0f}s', flush=True)
        if want_hours:   # every simulated date, hour and district (all 365 days with --hours full): the timeline's real days
            cols = ['date', 'hour', 'day_type', 'district', 'electricity_mwh', 'solar_mwh', 'grid_mwh', 'battery_mwh'] + ACTS + ['car_trips', 'moped_trips', 'bus_passenger_trips']
            days = hr_.select(cols).with_columns(pl.col('date').cast(pl.Utf8), pl.col(pl.Float64).round(1))
            emit({'scenario': key, 'kind': 'days', 'period': 'Baseline' if year == 2026 else str(year), 'rows': days.to_dicts()})
        nonres = P.NONRES_SALES_GWH_2026 * (1 + P.NONRES_GROWTH) ** (year - 2026)
        g = P.grid_summary(sysh)
        effects = {d: P.price_effect(kwh, mon['imp'], mon['exp'], mon['gen'], w, ongrid, nonres, d, kwp=kwp) for d in P.TARIFF_DESIGNS}
        bat_econ = P.battery_economics(mon['imp0'], mon['exp0'], mon['imp'], mon['exp'], bat, w, A.tariff)
        if g.get('battery_peak_relief_mw', 0) > 0:
            bat_econ['battery_usd_per_kw_peak'] = round(float((bat * w).sum()) * P.BATTERY_USD_PER_KWH / (1000 * g['battery_peak_relief_mw']))
            bat_econ['new_plant_usd_per_kw'] = P.NEW_CAPACITY_USD_PER_KW
        main_ = effects[A.tariff]
        power_stats[year] = {**g, 'residential_sales_gwh': round(12 * float((mon['imp'] * w * ongrid).sum()) / 1e6),
                             'nonres_sales_gwh': round(nonres), 'solar_gwh': round(12 * float((mon['gen'] * w).sum()) / 1e6, 1),
                             'solar_exported_gwh': round(12 * float((mon['exp'] * w).sum()) / 1e6, 1),
                             'tariff_design': A.tariff, **{k: v for k, v in main_.items() if k != 'design'}, **bat_econ,
                             **{f'{d}_{k}': effects[d][k] for d in P.TARIFF_DESIGNS if d != A.tariff
                                for k in ('state_cost_change_srd_mn', 'cost_recovery_price_rise_pct', 'median_non_solar_extra_srd_month')}}
        if want_hours:
            prof = hourly_profile(hourly[-1]).with_columns(pl.col(pl.Float64).round(1))
            emit({'scenario': key, 'kind': 'hourly', 'period': 'Baseline' if year == 2026 else str(year), 'rows': prof.to_dicts()})

    PT = PN = 1.0
    inc, nat, e, sold, inf, rem, tr = record('Baseline', PT, PN)
    W0 = w.sum(); hourly_year(2026); nat_row(2026, 0, 0, PT, PN, nat, e, sold, inf, rem, tr)
    if want_hours: emit({'scenario': key, 'kind': 'solar', 'year': 2026, 'hh_ids': H0['hh_id'].to_numpy()[kwp > 0].tolist()})
    prev_inc = (inc * w).sum(); prev_hh = inc.copy()
    if key == 'no_oil': base_income_path[2026] = prev_inc
    for t in YEARS:
        oil_rev = OIL_REV_USD[t] * 1e9 * SRD_PER_USD_2026 if sc['oil'] else 0.0
        spend_new = 0.0; U = sc.get('uses', {})
        if sc['oil']:
            fund = fund * (1 + FUND_REAL_RETURN) + sc['save'] * oil_rev
            debt_repaid += sc['debt'] * oil_rev
            spend_new = sc['spend'] * oil_rev + DEBT_INTEREST * debt_repaid
            # the extra taxes the oil boom brings in (more jobs, higher incomes and spending than without oil, last year)
            # go back the same way as the oil money
            if ('tax', t - 1) in base_income_path and (t - 1) in tax_paid:
                spend_new += TAX_RECYCLE * max(0.0, tax_paid[t - 1] - base_income_path[('tax', t - 1)]) * 1e9
        nonoil_gdp = NONOIL_GDP_2026 * (1 + NONOIL_REAL_WAGE_GROWTH) ** (t - 2026) * (w.sum() / W0)
        app = min(0.25, DUTCH_KAPPA * spend_new / nonoil_gdp)
        PT = 1 / (TRADABLE_SHARE_CPI + (1 - TRADABLE_SHARE_CPI) * (1 + app)); PN = PT * (1 + app)
        if DEMOG: demography_step(t)
        else: w *= np.array([1 + HH_GROWTH[d] for d in district])
        if sc['oil'] and t >= 2028:
            mob = 0.01 * min(1, spend_new / (0.35 * 1.4e9 * SRD_PER_USD_2026))
            hhjob = np.bincount(ph, weights=emp, minlength=nH)
            cand = np.where(np.isin(district, ['Sipaliwini', 'Brokopondo', 'Marowijne']) & (hhjob == 0))[0]
            mv = cand[rng.random(len(cand)) < mob]
            dest = np.where(np.isin(district, ['Paramaribo', 'Wanica', 'Para', 'Commewijne']))[0]
            pick = rng.choice(dest, len(mv)); district[mv] = district[pick]; resort[mv] = resort[pick]
            inkind0[mv] *= 0.5
            pool_inactive[np.isin(ph, mv) & (age >= 20) & (age < 60)] = True
        Wbar = 1.0 if DEMOG else w.mean(); demand = {}     # people each simulated person stands for
        if sc['oil']:
            avg = lambda s: np.mean(sec_earn[s]) * wage_idx[s] * 12
            demand['construction'] = U['investment'] * spend_new * LABOUR_SHARE['investment'] / avg('construction')
            gj = U['gov_jobs'] * spend_new
            demand['education_health'] = 0.6 * gj / avg('education_health'); demand['public_administration'] = 0.4 * gj / avg('public_administration')
            demand['mining_oil'] = OIL_LOCAL_JOBS.get(t, 1500)
            if t - 1 in base_income_path and t > 2027:
                gain = max(0.0, prev_inc - base_income_path[t - 1]) * 12
                for s in LOCAL_SERVICE_SECTORS:
                    demand[s] = gain * LOCAL_SPEND_SHARE * LABOUR_SHARE['services'] / len(LOCAL_SERVICE_SECTORS) / avg(s)
        for s, xs in EXPORT_SECTORS.items():
            demand[s] = demand.get(s, 0) - TRADABLE_EMPLOY_ELAST * xs * app * n0[s] * Wbar
        # with demography: jobs in every sector grow with the working-age population (the economy keeps its employment
        # rate; GUESS), on top of what the oil money adds
        job_grow = 1.0
        if DEMOG:
            job_grow = float((Dg.alive & (age >= 18) & (age < 65)).sum()) / WORK_AGE0
            for s_ in secs: demand.setdefault(s_, 0.0)
        for s, extra in demand.items():
            target = int(round(extra / Wbar)) + int(round(n0[s] * job_grow))
            cur = np.where((sec == s) & emp)[0]; gap = target - len(cur)
            if gap > 0:
                gap = min(gap, int(MAX_SECTOR_GROWTH * max(len(cur), 200)))
                f = int(round(FOREIGN_SHARE * gap)); foreign_jobs[s] = foreign_jobs.get(s, 0) + f; gap -= f
                pool = np.where(unemp | (pool_inactive & ~emp))[0]
                if len(pool) == 0: continue
                pw_ = np.where(unemp[pool], 1.0 if unemp.sum() > UNEMP_FLOOR * unemp0 else 0.0, 0.12)
                if s == 'mining_oil': pw_ = pw_ * (np.isin(district[ph[pool]], ['Paramaribo', 'Wanica', 'Commewijne', 'Para']) + 0.05)
                hire = rng.choice(pool, min(gap, len(pool), int((pw_ > 0).sum())), replace=False, p=pw_ / pw_.sum())
                emp[hire] = True; unemp[hire] = False; pool_inactive[hire] = False; sec[hire] = s
                gov[hire] = s in ('public_administration', 'education_health')
                earn0[hire] = rng.choice(sec_earn[s], len(hire))
            elif gap < 0:
                fire = rng.choice(cur, min(-gap, len(cur)), replace=False)
                emp[fire] = False; unemp[fire] = True; earn0[fire] = 0; sec[fire] = ''; gov[fire] = False
        tight = WAGE_TIGHTNESS * min(1.0, max(0.0, 1 - unemp.sum() / unemp0) / (1 - UNEMP_FLOOR)) * 0.5
        for s in secs:
            wi = (1 + NONOIL_REAL_WAGE_GROWTH) ** (t - 2026) * (1 + tight)
            if s in EXPORT_SECTORS: wi *= 1 - EXPORT_SECTORS[s] * (1 - PT)
            wage_idx[s] = wi
        gov_raise = 0.0
        if sc['oil']:
            bill = ((gov & emp) * earn0).sum() * Wbar * 12 * (1 + NONOIL_REAL_WAGE_GROWTH) ** (t - 2026)
            gov_raise = min(0.5, U['gov_wages'] * spend_new / max(bill, 1))
            aov_up = U['aov'] * spend_new / ((aov0 * w).sum() * 12)
            child_up = U['child'] * spend_new / ((kids * w).sum() * 12)
            social_add = social_clients * U['social'] * spend_new / (social_clients * w).sum() / 12
            power_add = kwh * U['power'] * spend_new / (kwh * w).sum() / 12
        wv = np.array([wage_idx.get(s, 1.0) for s in sec])
        earn = np.where(emp & (sec != ''), earn0 * wv * (1 + gov_raise * gov), 0.0)
        informal_idx = (1 + NONOIL_REAL_WAGE_GROWTH) ** (t - 2026) * (1 + 0.5 * tight) * PN ** 0.5
        e, sold, inf, rem, tr = hh_income(PT)
        inc = e + sold + inf + rem + tr
        lnpc = np.log1p(inc / (sT * PT + (1 - sT) * PN) / hh_size)
        for which, b in (('air', b_air), ('car', b_car)):
            state = air if which == 'air' else ncar > 0
            p_new = 1 / (1 + np.exp(-(b[0] + b[1] * lnpc))); p_old = 1 / (1 + np.exp(-(b[0] + b[1] * lnpc0)))
            adopt = (~state) & (rng.random(nH) < np.clip((p_new - p_old) / np.maximum(1 - p_old, 1e-3), 0, 1) * 0.5)
            if which == 'air': air[adopt] = True; kwh[adopt] += 300 * kwh_cal
            else: ncar[adopt] = 1; fuel[adopt] += np.array([fuel_new_car[d] for d in district[adopt]])
        lnpc0 = np.maximum(lnpc0, lnpc)
        new_solar = np.zeros(nH, bool)
        if sc.get('solar'):
            rank = (np.argsort(np.argsort(lnpc)) + 0.5) / nH
            new_solar = P.adopt(kwp > 0, roof_ok, rank, solar_draw, t)
            kwp[new_solar] = P.system_kwp(kwh[new_solar]); solar_year[new_solar] = t
            if sc.get('battery'): bat[new_solar] = P.BATTERY_KWH
        kwh *= np.where(prev_hh > 0, (np.maximum(inc, 1) / np.maximum(prev_hh, 1)) ** 0.3, 1.0)   # new households: from next year
        prev_hh = inc.copy()
        inc, nat, e, sold, inf, rem, tr = record(str(t), PT, PN)
        prev_inc = (inc * w).sum()
        if key == 'no_oil': base_income_path[t] = prev_inc
        hourly_year(t)
        nat_row(t, oil_rev, spend_new, PT, PN, nat, e, sold, inf, rem, tr)
        if want_hours and new_solar.any(): emit({'scenario': key, 'kind': 'solar', 'year': t, 'hh_ids': H0['hh_id'].to_numpy()[new_solar].tolist()})
    return out_rows, nat_rows, (pl.concat(hourly) if hourly else None)

def main():
    CODE = open(os.path.abspath(__file__)).read()
    keys = A.scenarios.split(','); base = {}; requested = set(keys)
    if any(SCENARIOS[k]['oil'] for k in keys) and 'no_oil' not in keys: keys = ['no_oil'] + keys   # multiplier needs it
    keys = ['no_oil'] + [k for k in keys if k != 'no_oil']
    allnat, hnat = [], []
    for key in keys:
        t0 = time.time(); sc = SCENARIOS[key]
        out_rows, nat, hr = run(key, sc, base, key in requested)
        if key not in requested: continue
        d = os.path.join(A.out, key); os.makedirs(d, exist_ok=True)
        meta = [{'label': 'Scenario', 'value': sc['label']},
                {'label': 'Money', 'value': 'SRD per month in 2026 prices (real). Baseline = 2026 synthetic population; 2027-2035 simulated yearly.'},
                {'label': 'sim.py', 'value': CODE, 'type': 'code', 'lang': 'python'}]
        for name, rows in out_rows.items():
            json.dump({'rows': rows, 'meta': meta}, open(os.path.join(d, name + '.json'), 'w'), separators=(',', ':'), default=str)
        allnat += nat
        if hr is not None:
            hr.write_parquet(os.path.join(d, 'hourly_district.parquet'))
            # typical weekday and Sunday profile per district and year (average over the simulated days of that type)
            prof = hourly_profile(hr)
            json.dump({'rows': prof.with_columns(pl.col(pl.Float64).round(1)).to_dicts(),
                       'meta': [{'label': 'What', 'value': 'Average weekday and Sunday, per hour (0 = 00:00-01:00), per district. electricity_mwh = household use in that hour (MWh = average MW).'}]},
                      open(os.path.join(d, 'hourly_profile.json'), 'w'), separators=(',', ':'))
            # national yearly checks
            nh = hr.group_by(['year', 'date', 'hour', 'days_represented', 'day_type']).agg(pl.col(pl.Float64).exclude('days_represented').sum())
            for y, g in nh.group_by('year'):
                wk = g.filter(pl.col('day_type') == 'weekday')
                hnat.append({'scenario': key, 'year': y[0],
                             'household_electricity_gwh_from_hours': round((g['electricity_mwh'] * g['days_represented']).sum() / 1000),
                             'peak_household_load_mw': round(g['electricity_mwh'].max()),
                             'peak_hour': int(g.sort('electricity_mwh')[-1, 'hour']),
                             'night_load_mw_03h': round(wk.filter(pl.col('hour') == 3)['electricity_mwh'].mean()),
                             'weekday_car_trips': round(wk['car_trips'].sum() / wk['date'].n_unique()),
                             'weekday_car_trips_07h': round(wk.filter(pl.col('hour').is_in([6, 7]))['car_trips'].sum() / wk['date'].n_unique() / 2),
                             'weekday_people_at_work_10h': round(wk.filter(pl.col('hour') == 10)['work'].mean())})
        print(key, f'done in {time.time() - t0:.0f}s', flush=True)
    tag = '' if requested == set(SCENARIOS) else '_' + '_'.join(sorted(requested))
    pl.DataFrame([r for r in allnat if r['scenario'] in requested]).write_csv(os.path.join(A.out, f'national{tag}.csv'))
    if hnat: pl.DataFrame(hnat).sort(['scenario', 'year']).write_csv(os.path.join(A.out, f'hourly_national{tag}.csv'))

if __name__ == '__main__':
    main()
