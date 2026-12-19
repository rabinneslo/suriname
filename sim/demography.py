"""People age, are born, die, leave home and emigrate: one step per year for every person in the synthetic population.

Calibrated to Suriname's rates for 2023 (World Bank via FRED and The Global Economy; Our World in Data):
  births 17.3 and deaths 6.65 per 1,000 people a year, net migration about -1,000 people a year.
The age patterns (who gives birth, who dies, who leaves home) are GUESSES with the usual shapes; one factor per rate is
set in the first year so the crude rates match the figures above.

The population keeps fixed-size arrays: `add_slots` appends empty person and household rows (weight 0) that births and
new households fill. Removed people (deaths, emigrants) move to a 'sink' household with weight 0 and are reused.
"""
from __future__ import annotations

import numpy as np
import polars as pl

CBR, CDR = 17.3 / 1000, 6.65 / 1000            # 2023, per person per year
NET_MIGRATION = -1000                          # people a year (OWID 2023: -988)
EMIGRATION_AGE = (18, 40)                      # who leaves the country, mostly young adults to the Netherlands. GUESS
HH_EMIGRATION = 0.0005                          # whole households leaving a year. GUESS
# births by mother's age (relative), shape of a TFR of about 2.3. GUESS
ASFR = {15: 0.055, 20: 0.115, 25: 0.11, 30: 0.085, 35: 0.055, 40: 0.02, 45: 0.004}
# leaving the parental home a year: children, grandchildren and children-in-law 20-39. GUESS (household growth
# 2012-2024 about 1.6% a year with people growing 0.9%: households get smaller)
LEAVE = {20: 0.015, 25: 0.035, 30: 0.03, 35: 0.015}
LEAVERS = {'child', 'grandchild', 'child_in_law', 'other_relative'}
# where new households settle: the suburbs grow fastest (census 2012-2024). Share of new households that move to a
# district instead of staying in their own resort. GUESS from HH_GROWTH in sim.py
SUBURB_MOVE = 0.35
SUBURB_PULL = {'Wanica': 0.45, 'Para': 0.2, 'Commewijne': 0.2, 'Saramacca': 0.1, 'Paramaribo': 0.05}
SLOTS_PERSONS, SLOTS_HOUSEHOLDS = 120_000, 45_000


def add_slots(H: pl.DataFrame, P: pl.DataFrame) -> tuple[pl.DataFrame, pl.DataFrame, int, int]:
    """append empty households and persons; returns (H, P, number of real households, sink household index)"""
    n_real = H.height
    # empty households: copies of real ones (dwelling-type attributes are overwritten when one is taken), new ids
    tmpl = H.sample(SLOTS_HOUSEHOLDS, with_replacement=True, seed=11)
    new_ids = np.arange(H['hh_id'].max() + 1, H['hh_id'].max() + 1 + SLOTS_HOUSEHOLDS)
    tmpl = tmpl.with_columns(pl.Series('hh_id', new_ids))
    H2 = pl.concat([H, tmpl], how='vertical_relaxed')
    sink = H2.height - 1
    p = P.sample(SLOTS_PERSONS, with_replacement=True, seed=12).with_columns(
        pl.lit(sink, pl.Int64).alias('h'), pl.lit('inactive').alias('labour_status'), pl.lit(0.0).alias('earnings'),
        pl.lit('').alias('sec'), pl.lit(False).alias('gov'), pl.lit(False).alias('govany'), pl.lit(False).alias('ssg'),
        pl.lit(None, pl.Utf8).alias('sector'), pl.lit(None, pl.Utf8).alias('employment_position'), pl.lit('slot').alias('relation'))
    P2 = pl.concat([P, p.select(P.columns)], how='vertical_relaxed')
    return H2, P2, n_real, sink


class Demography:
    """yearly step on the simulation's arrays (changed in place)"""

    def __init__(self, S: dict, n_real: int, sink: int, rng: np.random.Generator):
        self.S, self.sink, self.rng = S, sink, rng
        self.alive = S['ph'] != sink
        self.free_h = list(range(sink - 1, n_real - 1, -1))   # household slots, taken from the end of the list
        self.f_birth = self.f_death = None
        self.stats: dict[int, dict] = {}

    # ---------------------------------------------------------------- rates
    @staticmethod
    def q_death(age: np.ndarray) -> np.ndarray:
        q = 0.0008 * np.exp(0.075 * (age - 30.0))
        q = np.where(age < 1, 0.015, np.where(age < 15, 0.0004, q))
        return np.minimum(q, 0.5)

    @staticmethod
    def f_by_age(age: np.ndarray) -> np.ndarray:
        out = np.zeros(len(age))
        for a0, f in ASFR.items():
            out[(age >= a0) & (age < a0 + 5)] = f
        return out

    @staticmethod
    def leave_by_age(age: np.ndarray) -> np.ndarray:
        out = np.zeros(len(age))
        for a0, f in LEAVE.items():
            out[(age >= a0) & (age < a0 + 5)] = f
        return out

    # ---------------------------------------------------------------- helpers
    def remove(self, idx: np.ndarray) -> None:
        S = self.S
        self.alive[idx] = False
        S['ph'][idx] = self.sink
        S['emp'][idx] = False; S['unemp'][idx] = False; S['earn0'][idx] = 0.0; S['sec'][idx] = ''
        S['gov'][idx] = False; S['govany'][idx] = False; S['ssg'][idx] = False; S['pool_inactive'][idx] = False

    def take_people(self, n: int) -> np.ndarray:
        free = np.flatnonzero(~self.alive)
        return free[:n]

    def step(self, year: int) -> tuple[np.ndarray, np.ndarray]:
        """one year; returns (new household slots, the household each one split off from)"""
        S, rng, alive = self.S, self.rng, self.alive
        age, sex, rel, ph = S['age'], S['sex'], S['rel'], S['ph']
        live = np.flatnonzero(alive)
        pop = len(live)
        age[live] += 1
        # deaths and births, scaled once so the crude rates match
        qd = self.q_death(age[live])
        women = live[sex[live] == 'F']
        fb = self.f_by_age(age[women])
        if self.f_death is None:
            self.f_death = CDR * pop / qd.sum()
            self.f_birth = CBR * pop / max(fb.sum(), 1)
        dead = live[rng.random(pop) < qd * self.f_death]
        mothers = women[rng.random(len(women)) < fb * self.f_birth]
        self.remove(dead)
        mothers = mothers[alive[mothers]]
        babies = self.take_people(len(mothers))
        mothers = mothers[:len(babies)]
        alive[babies] = True
        ph[babies] = ph[mothers]; age[babies] = 0
        sex[babies] = np.where(rng.random(len(babies)) < 0.51, 'M', 'F')
        rel[babies] = np.where(np.isin(rel[mothers], ['head', 'partner']), 'child', 'grandchild')
        S['emp'][babies] = False; S['unemp'][babies] = False; S['earn0'][babies] = 0.0; S['sec'][babies] = ''
        S['pool_inactive'][babies] = False
        # emigration: people (young adults) and whole households; net of people coming back or arriving
        live = np.flatnonzero(alive)
        n_hh = int(HH_EMIGRATION * len(np.unique(ph[live])))
        gone_hh = rng.choice(np.unique(ph[live]), n_hh, replace=False) if n_hh else np.zeros(0, int)
        in_gone = live[np.isin(ph[live], gone_hh)]
        rest = max(0, -NET_MIGRATION - len(in_gone))
        young = live[(age[live] >= EMIGRATION_AGE[0]) & (age[live] < EMIGRATION_AGE[1]) & ~np.isin(ph[live], gone_hh)]
        emigrants = rng.choice(young, min(rest, len(young)), replace=False) if rest else np.zeros(0, int)
        self.remove(in_gone); self.remove(emigrants)
        # leaving home: a grown child forms a household, with a partner (child-in-law) and their children if any
        live = np.flatnonzero(alive)
        cand = live[np.isin(rel[live], list(LEAVERS))]
        movers = cand[rng.random(len(cand)) < self.leave_by_age(age[cand])]
        new_h, origin = [], []
        taken = np.zeros(len(ph), bool)
        order = np.argsort(ph, kind='stable'); start = np.searchsorted(ph[order], np.arange(len(S['w']) + 1))
        for m in movers:
            if taken[m] or not self.free_h:
                continue
            h0 = ph[m]
            members = [m]
            if rel[m] == 'child':
                same = order[start[h0]:start[h0 + 1]]
                same = same[alive[same] & ~taken[same] & (same != m)]
                inlaw = same[rel[same] == 'child_in_law'][:1]
                kids = same[(rel[same] == 'grandchild') & (age[same] < 18)]
                members += list(inlaw) + list(kids)
            hn = self.free_h.pop()
            for k, p in enumerate(members):
                taken[p] = True
                ph[p] = hn
                rel[p] = 'head' if k == 0 else ('partner' if rel[p] == 'child_in_law' else 'child')
            new_h.append(hn); origin.append(h0)
        self.stats[year] = {'births': int(len(babies)), 'deaths': int(len(dead)), 'emigrants': int(len(in_gone) + len(emigrants)),
                            'new_households': len(new_h), 'household_slots_left': len(self.free_h)}
        return np.array(new_h, dtype=np.int64), np.array(origin, dtype=np.int64)

    def suburb(self, n: int, district: np.ndarray, resort: np.ndarray, origin: np.ndarray, w: np.ndarray) -> np.ndarray:
        """household to take the location (district, resort) from: the origin, or a household in a growing suburb"""
        rng = self.rng
        out = origin.copy()
        move = rng.random(n) < SUBURB_MOVE
        if move.any():
            ds = list(SUBURB_PULL); p = np.array([SUBURB_PULL[d] for d in ds]); p = p / p.sum()
            target = rng.choice(ds, move.sum(), p=p)
            for d in set(target):
                pool = np.flatnonzero((district == d) & (w > 0))
                k = np.flatnonzero(move)[target == d]
                if len(pool):
                    out[k] = rng.choice(pool, len(k))
        return out
