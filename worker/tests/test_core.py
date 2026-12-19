"""The Rust day loop (sim/core) gives the same day as the numba one (sim/kernel.py): same random numbers per household,
same rules. Only the order of floating-point sums differs."""
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'sim'))
from kernel import day_kernel  # noqa: E402

simcore = pytest.importorskip('simcore')


def inputs(n_hh=300, seed=5, battery=True):
    rng = np.random.default_rng(seed)
    size = rng.integers(1, 6, n_hh)
    ph = np.repeat(np.arange(n_hh), size)
    n = len(ph)
    order = np.argsort(ph, kind='stable').astype(np.int64)
    hstart = np.searchsorted(ph[order], np.arange(n_hh + 1)).astype(np.int64)
    nd = 10
    hdist = rng.integers(0, nd, n_hh).astype(np.int64)
    sol = np.clip(np.sin((np.arange(24) - 6) / 12 * np.pi), 0, None) * 0.8
    args = dict(
        seed=12345, dtype=0, school_on=True, heat=1.1, hstart=hstart, order=order, pdist=hdist[ph], pw=np.ones(n),
        emp=rng.random(n) < 0.4, gov=rng.random(n) < 0.3, p_att=np.full(n, 0.92), shift_p=np.where(rng.random(n) < 0.2, 0.5, 0.0),
        shift_draw=rng.random(n), commute=rng.uniform(0.1, 0.8, n), student=rng.random(n) < 0.25,
        wake=rng.uniform(5, 7, n), sleep=rng.uniform(21, 24, n), age=rng.integers(0, 80, n).astype(np.int64),
        away=rng.random(n) < 0.01, mode=rng.integers(0, 4, n).astype(np.int64), air=(rng.random(n_hh) < 0.4).astype(float),
        scale=rng.uniform(0.5, 1.5, n_hh), hdist=hdist, hw=np.ones(n_hh),
        kw_base=0.15, kw_awake=0.08, kw_evening=0.25, kw_air_night=0.9, kw_air_day=0.7, err_worker=0.3, err_other=0.5,
        kwp=np.where(rng.random(n_hh) < 0.2, 3.0, 0.0), sol=sol, ongrid=(rng.random(n_hh) < 0.9).astype(float),
        bat=np.where(rng.random(n_hh) < 0.1, 10.0, 0.0) if battery else np.zeros(n_hh),
        bat_kw=5.0, bat_eff=0.9, bat_from=17, bat_to=21, bat_grid=True)
    out = dict(hh_kw=np.zeros(n_hh), hh_imp=np.zeros(n_hh), hh_exp=np.zeros(n_hh), hh_imp0=np.zeros(n_hh), hh_exp0=np.zeros(n_hh),
               dist_kw=np.zeros((nd, 24)), dist_act=np.zeros((nd, 24, 7)), dist_trips=np.zeros((nd, 24, 4)),
               dist_grid=np.zeros((nd, 24)), dist_solar=np.zeros((nd, 24)), dist_bat=np.zeros((nd, 24)))
    return args, out


@pytest.mark.parametrize('dtype,school,grid', [(0, True, True), (1, False, False), (2, False, True)])
def test_rust_and_numba_give_the_same_day(dtype, school, grid):
    a, o1 = inputs()
    a.update(dtype=dtype, school_on=school, bat_grid=grid)
    _, o2 = inputs()
    day_kernel(*a.values(), *o1.values())
    simcore.day_kernel(*a.values(), *o2.values())
    for k in o1:
        np.testing.assert_allclose(o2[k], o1[k], rtol=1e-12, atol=1e-9, err_msg=k)
    assert o1['dist_act'].sum() == 24 * len(a['order'])      # every person is somewhere every hour


def test_the_day_follows_the_seed():
    a, o1 = inputs(); _, o2 = inputs()
    simcore.day_kernel(*a.values(), *o1.values())
    a['seed'] += 1
    simcore.day_kernel(*a.values(), *o2.values())
    assert not np.allclose(o1['dist_trips'], o2['dist_trips'])
