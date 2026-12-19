"""The hourly day loop in numba: one day for every person and household (see Hourly.day in sim.py).
sim/core is the same in Rust; the worker's tests/test_core.py checks they agree."""
import numpy as np
from numba import njit

# ---- random numbers for the day loop: one SplitMix64 stream per household (seeded by the day and the household), the
# same in the numba kernel below and in the Rust one (sim/core), so both give the same days and households can run in
# parallel
_GOLDEN = np.uint64(0x9E3779B97F4A7C15)

@njit(cache=True)
def _rng_seed(seed, h):
    return np.uint64(seed) * _GOLDEN ^ np.uint64(h) * np.uint64(0xD1B54A32D192ED03)

@njit(cache=True)
def _rng_u64(st):
    st[0] = st[0] + _GOLDEN
    z = st[0]
    z = (z ^ (z >> np.uint64(30))) * np.uint64(0xBF58476D1CE4E5B9)
    z = (z ^ (z >> np.uint64(27))) * np.uint64(0x94D049BB133111EB)
    return z ^ (z >> np.uint64(31))

@njit(cache=True)
def _rng_random(st):
    return float(_rng_u64(st) >> np.uint64(11)) * (1.0 / 9007199254740992.0)

@njit(cache=True)
def _rng_normal(st):
    u1 = 1.0 - _rng_random(st)
    u2 = _rng_random(st)
    return np.sqrt(-2.0 * np.log(u1)) * np.cos(2.0 * np.pi * u2)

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
    act = np.zeros(24, np.int64); trips = np.zeros(24, np.int64)
    awake_c = np.zeros(24); any_c = np.zeros(24)
    rng = np.zeros(1, np.uint64)
    nH = len(hstart) - 1
    for h in range(nH):
        awake_c[:] = 0.0; any_c[:] = 0.0
        rng[0] = _rng_seed(seed, h)
        for j in range(hstart[h], hstart[h + 1]):
            i = order[j]
            for k in range(24):
                hr = k + 0.5
                act[k] = 1 if (hr >= wake[i] and hr < sleep[i]) else 0
                trips[k] = 0
            if away[i]:
                for k in range(24): act[k] = 6
            else:
                works = emp[i] and (_rng_random(rng) < p_att[i])
                if works:
                    if shift_draw[i] < shift_p[i]:
                        st = 15.0 if shift_draw[i] < shift_p[i] / 2 else 23.0
                    else:
                        st = (7.0 if gov[i] else 7.5) + 0.25 * _rng_normal(rng)
                    ln = 7.5 if gov[i] else 9.0
                    _blk(act, trips, st - commute[i], commute[i], st, ln, 3)
                if school_on and student[i]:
                    c = min(commute[i], 0.4)
                    _blk(act, trips, 7.0 - c, c, 7.0, 6.0, 4)
                if age[i] >= 12:
                    p = (err_worker if works else err_other) * (1.3 if dtype == 1 else 1.0)
                    if _rng_random(rng) < p:
                        r = _rng_random(rng)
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

