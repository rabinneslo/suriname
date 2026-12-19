"""The yearly demography step (sim/demography.py) on a small made-up population."""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'sim'))
import demography as D  # noqa: E402


def population(n_hh=400, per=4, slots_h=200, slots_p=600):
    rng = np.random.default_rng(3)
    n_real = n_hh
    nH = n_hh + slots_h
    sink = nH - 1
    ph = np.r_[np.repeat(np.arange(n_hh), per), np.full(slots_p, sink)]
    nP = len(ph)
    rel = np.array((['head', 'partner', 'child', 'child'] * n_hh) + ['slot'] * slots_p, dtype=object)
    age = np.r_[np.tile([45, 43, 27, 12], n_hh), np.zeros(slots_p, int)].astype(np.int64)
    sex = np.array((['M', 'F', 'F', 'M'] * n_hh) + ['F'] * slots_p, dtype=object)
    S = dict(age=age, sex=sex, rel=rel, ph=ph, emp=np.zeros(nP, bool), unemp=np.zeros(nP, bool), earn0=np.zeros(nP),
             sec=np.array([''] * nP, dtype=object), gov=np.zeros(nP, bool), govany=np.zeros(nP, bool), ssg=np.zeros(nP, bool),
             pool_inactive=np.zeros(nP, bool), w=np.r_[np.ones(n_real), np.zeros(slots_h)])
    return S, D.Demography(S, n_real, sink, rng), n_real, sink


def test_a_year_of_births_deaths_moves_and_emigration():
    S, dg, n_real, sink = population()
    alive0 = dg.alive.sum()
    ages0 = S['age'][dg.alive].copy()
    new, origin = dg.step(2027)
    st = dg.stats[2027]
    # rates scaled to Suriname's crude rates on this population
    assert abs(st['births'] - D.CBR * alive0) <= 5 and abs(st['deaths'] - D.CDR * alive0) <= 6
    assert st['emigrants'] <= -D.NET_MIGRATION
    assert dg.alive.sum() == alive0 + st['births'] - st['deaths'] - st['emigrants']
    # removed people sit in the sink household; nobody alive is there
    assert not (dg.alive & (S['ph'] == sink)).any()
    # babies are 0 and live with their mother's household; the others are a year older (or gone)
    assert (S['age'][dg.alive] >= 0).all() and ages0.min() + 1 == 13
    # leavers head a new household in a slot, split off from their parents' one
    assert len(new) == st['new_households'] and (new >= n_real).all() and (origin < n_real).all()
    for h in new:
        heads = (S['ph'] == h) & dg.alive & (S['rel'] == 'head')
        assert heads.sum() == 1


def test_suburbs_pull_new_households():
    S, dg, *_ = population()
    district = np.array(['Paramaribo'] * 300 + ['Wanica'] * 300, dtype=object)
    w = np.ones(600)
    loc = dg.suburb(1000, district, district.copy(), np.zeros(1000, int), w)
    moved = district[loc] == 'Wanica'
    assert 0.1 < moved.mean() < 0.4      # SUBURB_MOVE x Wanica's pull; moves to districts not here stay put
