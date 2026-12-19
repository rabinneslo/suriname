"""Every car in the country for one day, compactly: the tours of all ~130,000 cars (home -> destination -> home), for
the map to draw all of them at once on the graphics card (deck.gl), also zoomed out.

The same trips as cars.py and the traffic model (the household's share of its district's hourly car trips, by purpose,
to the household's own destinations), drawn for every car at once with numpy. Routes are straight lines here (the map is
zoomed out; zoomed in, cars.py gives every car its real route); the driving time is the distance at 30 km/h along a road
a third longer than the straight line.
"""
from __future__ import annotations

import numpy as np

from .network import DEG_KM, KX, Network
from .traffic import TrafficResult

SPEED_KMH, DETOUR, MIN_STAY = 30.0, 1.3, 15.0


def tours(net: Network, res: TrafficResult, seed: int = 1) -> dict[str, np.ndarray]:
    """columns: car (index), household row, destination coordinates, and departure, arrival, leave and home again
    (whole minutes since midnight); a car without a tour that day comes once with 65535 (it stays home)"""
    dem = res.dem
    rng = np.random.default_rng(seed)
    n = len(net.hh_id)
    cars_hh = np.repeat(np.arange(n), np.maximum(net.hh_car, 0).astype(int))
    out = {k: [] for k in ('car', 'hh', 'dep', 'arr', 'leave', 'back', 'dest')}
    shift = 1.0
    if dem.health:
        shift = 1 - dem.health['car_trips_to_bike'] / max(1, dem.health['car_trips_today'])
    for p, (sel, wc, _wm) in dem.hh_w.items():
        d = dem.hd[sel]
        n_car = np.maximum(net.hh_car[sel], 1)
        to = dem.share[(p, 'to')] * dem.T * shift        # (district, hour) trips
        back = dem.share[(p, 'back')] * dem.T
        per_car = to.sum(axis=1)[d] * wc / n_car         # expected tours a car makes for this purpose
        dest = net.hh_dest[p][sel]
        for k in range(int(n_car.max())):
            has = n_car > k
            e = per_car * has
            m = (rng.random(len(sel)) < (e - np.floor(e))) + np.floor(e).astype(int)
            idx = np.flatnonzero(m > 0)
            if not len(idx):
                continue
            dd = d[idx]
            # departure hour from the district's outbound profile, return after it from the inbound one
            cdf_to = np.cumsum(to, axis=1); cdf_to /= np.maximum(cdf_to[:, -1:], 1e-9)
            h0 = (cdf_to[dd] < rng.random(len(idx))[:, None]).sum(axis=1).clip(0, 23)
            later = back * (np.arange(24)[None, :] > 0)
            cdf_b = np.cumsum(later, axis=1); cdf_b /= np.maximum(cdf_b[:, -1:], 1e-9)
            h1 = (cdf_b[dd] < rng.random(len(idx))[:, None]).sum(axis=1).clip(0, 23)
            h1 = np.where(h1 <= h0, np.minimum(23, h0 + 1 + rng.integers(0, 8, len(idx))), h1)
            dep = h0 * 60 + rng.random(len(idx)) * 60
            rows = sel[idx]
            hxy, dxy = net.hh_xy[rows], net.dest_xy[dest[idx]]
            km = np.hypot((hxy[:, 0] - dxy[:, 0]) * DEG_KM * KX, (hxy[:, 1] - dxy[:, 1]) * DEG_KM) * DETOUR
            drive = km / SPEED_KMH * 60
            arr = dep + drive
            leave = np.maximum(h1 * 60 + rng.random(len(idx)) * 60, arr + MIN_STAY)
            # the household's k-th car
            first = np.searchsorted(cars_hh, rows)
            out['car'].append(first + k); out['hh'].append(rows); out['dep'].append(dep); out['arr'].append(arr)
            out['leave'].append(leave); out['back'].append(leave + drive); out['dest'].append(dest[idx])
    cols = {k: (np.concatenate(v) if v else np.zeros(0)) for k, v in out.items()}
    # cars with no tour: home all day
    idle = np.setdiff1d(np.arange(len(cars_hh)), cols['car'].astype(int))
    order = np.argsort(np.r_[cols['car'], idle], kind='stable')
    car = np.r_[cols['car'], idle].astype(np.int32)[order]
    hh = np.r_[cols['hh'], cars_hh[idle]].astype(np.int64)[order]
    pad = lambda a, fill: np.r_[a, np.full(len(idle), fill)][order]
    dest = pad(cols['dest'], -1).astype(np.int64)
    home = net.hh_xy[hh]
    dxy = np.where(dest[:, None] >= 0, net.dest_xy[np.maximum(dest, 0)], home)
    minutes = lambda a: np.where(a >= 0, np.clip(np.round(a), 0, 65534), 65535).astype(np.uint16)   # 65535: no tour
    # hh: the household's row in /api/geo/households.arrow (both ordered by hh_id), where the home is
    return {'car': car, 'hh': hh.astype(np.int32),
            'dest_lon': dxy[:, 0].astype(np.float32), 'dest_lat': dxy[:, 1].astype(np.float32),
            'dep': minutes(pad(cols['dep'], -1)), 'arr': minutes(pad(cols['arr'], -1)),
            'leave': minutes(pad(cols['leave'], -1)), 'back': minutes(pad(cols['back'], -1))}
