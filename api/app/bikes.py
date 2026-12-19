"""Cycle-path scenario: what if roads get separated cycle paths?

Suriname's roads have hardly any cycle paths, so cycling means riding between cars. With a protected path along the
route, some people who now drive or ride a moped switch to a bike. How many depends on the trip:
- distance: short trips switch most, long ones hardly (SHIFT_BY_KM)
- how much of the route has a cycle path (main roads only, or every street)
- mopeds switch more easily than cars (same kind of trip, already on two wheels)
- heat and rain: a damper on all of it (HEAT)
All of these are guesses in the range seen in cities that built protected networks (Bogotá, Sevilla, Paris); there is
no Surinamese data yet. The switched trips leave the road, so the traffic model routes the rest again: fewer jams.

Health, with the WHO HEAT method for cycling: 100 minutes of cycling a week lowers the risk of dying early by 10%
(relative risk 0.90, at most 45% lower). Applied to the new cyclists with an adult death rate for Suriname, it gives
deaths prevented per year. Also fuel and CO2 saved by the car and moped kilometres that are cycled instead.
"""
from __future__ import annotations

import numba
import numpy as np
from scipy.sparse.csgraph import dijkstra

from .network import Network

LEVELS = {
    # roads that get a separated cycle path
    'main': {'trunk', 'primary', 'secondary', 'tertiary', 'trunk_link', 'primary_link', 'secondary_link', 'tertiary_link'},
    'all': None,   # every road and street (calm streets count as cycle-friendly)
}
LABELS = {'none': 'No cycle paths (today)', 'main': 'Cycle paths on all main roads', 'all': 'Cycle paths on main roads and safe streets everywhere'}
# share of car trips that switch to a bike when the whole route has a cycle path, by trip length (km). GUESS
SHIFT_BY_KM = [(2, 0.25), (5, 0.18), (8, 0.09), (12, 0.04), (999, 0.01)]
MOPED_FACTOR = 1.6       # moped riders switch more readily. GUESS
HEAT = 0.7               # tropical heat and rain. GUESS
FULL_COVER = 0.7         # a route with a cycle path on 70% of its length counts as fully covered (side streets are calm)
BIKE_KMH = 14
DAYS_PER_YEAR = 300      # weekday-like days (weekdays and Saturdays). GUESS
ADULT_DEATH_RATE = 0.004 # deaths per adult (20-64) per year in Suriname. GUESS from the crude death rate (~7 per 1,000)
HEAT_RR_100MIN = 0.90    # WHO HEAT: relative risk of dying at 100 min cycling a week
HEAT_MAX_BENEFIT = 0.45
CAR_L_PER_KM, MOPED_L_PER_KM, CO2_KG_PER_L = 0.09, 0.025, 2.3   # the same as traffic.fuel_year


@numba.njit(cache=True)
def _route_lengths(order, tedge, dst, length, cover, starts, ends, pair_node, out_len, out_cov):
    """km and km with a cycle path from each pair's start node to its tree root"""
    J, N = order.shape
    L = np.zeros(N); C = np.zeros(N)
    for j in range(J):
        a, b = starts[j], ends[j]
        if a == b:
            continue
        cnt = 0
        while cnt < N and order[j, cnt] >= 0:
            cnt += 1
        for i in range(cnt - 1, -1, -1):          # root first
            n = order[j, i]
            e = tedge[j, n]
            if e < 0:
                L[n] = 0.0; C[n] = 0.0
            else:
                nxt = dst[e]
                L[n] = L[nxt] + length[e]
                C[n] = C[nxt] + length[e] * cover[e]
        for q in range(a, b):
            out_len[q] = L[pair_node[q]]
            out_cov[q] = C[pair_node[q]]


def covered_edges(net: Network, level: str) -> np.ndarray:
    classes = LEVELS[level]
    if classes is None:
        return np.ones(len(net.src))
    return np.array([1.0 if c in classes else 0.0 for c in net.cls])


def pair_routes(net: Network, dem, cover: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    from .traffic import CHUNK, _tree_edges, _tree_order, graph
    P = len(dem.pair_node)
    out_len, out_cov = np.zeros(P), np.zeros(P)
    g = graph(net, net.free_h, transpose=True)
    has = np.diff(dem.offsets) > 0
    active = np.flatnonzero(has)
    for c0 in range(0, len(active), CHUNK):
        idx = active[c0:c0 + CHUNK]
        roots = dem.roots[idx].astype(np.int64)
        pred = dijkstra(g, directed=True, indices=roots, return_predecessors=True)[1].astype(np.int64)
        order = _tree_order(pred, roots)
        tedge = _tree_edges(pred, net.indptr, net.out_edge, net.dst, True)
        _route_lengths(order, tedge, net.dst, net.length_km, cover, dem.offsets[idx], dem.offsets[idx + 1], dem.pair_node, out_len, out_cov)
    return out_len, out_cov


def shift_share(km: np.ndarray) -> np.ndarray:
    out = np.zeros_like(km)
    lo = 0.0
    for hi, s in SHIFT_BY_KM:
        out[(km > lo) & (km <= hi)] = s
        lo = hi
    return out


def apply(net: Network, dem, level: str) -> None:
    """set the share of car and moped trips per pair that switch to a bike, and the health and fuel numbers"""
    km, cov = pair_routes(net, dem, covered_edges(net, level))
    frac = np.clip(np.where(km > 0, cov / np.maximum(km, 1e-9), 0) / FULL_COVER, 0, 1)
    base = shift_share(km) * frac * HEAT
    dem.bike_car = base.astype(np.float32)
    dem.bike_mop = np.minimum(0.6, base * MOPED_FACTOR).astype(np.float32)
    car_day = (dem.car_to + dem.car_back).sum(axis=0)       # trips per pair per day
    mop_day = (dem.mop_to + dem.mop_back).sum(axis=0)
    car_sw, mop_sw = car_day * dem.bike_car, mop_day * dem.bike_mop
    bike_trips = float(car_sw.sum() + mop_sw.sum())
    bike_km = float((car_sw * km).sum() + (mop_sw * km).sum())
    cyclists = bike_trips / 2                                # out and back
    km_each = bike_km / max(cyclists, 1)
    min_week = km_each / BIKE_KMH * 60 * 5
    rr = max(1 - HEAT_MAX_BENEFIT, 1 - (1 - HEAT_RR_100MIN) * min_week / 100)
    fuel_l = (float((car_sw * km).sum()) * CAR_L_PER_KM + float((mop_sw * km).sum()) * MOPED_L_PER_KM) * DAYS_PER_YEAR
    dem.health = {
        'level': level, 'label': LABELS[level],
        'car_trips_today': round(float(car_day.sum())), 'moped_trips_today': round(float(mop_day.sum())),
        'car_trips_to_bike': round(float(car_sw.sum())), 'moped_trips_to_bike': round(float(mop_sw.sum())),
        'bike_trips': round(bike_trips), 'new_cyclists': round(cyclists), 'bike_km_day': round(bike_km),
        'km_per_cyclist': round(km_each, 1), 'minutes_per_week': round(min_week),
        'mortality_risk_lower_pct': round((1 - rr) * 100, 1),
        'deaths_prevented_year': round(cyclists * ADULT_DEATH_RATE * (1 - rr), 1),
        'fuel_saved_litres_year': round(fuel_l, -3), 'co2_saved_tonnes_year': round(fuel_l * CO2_KG_PER_L / 1000),
        'route_share_with_path': round(float((cov * (car_day + mop_day)).sum() / max(1e-9, (km * (car_day + mop_day)).sum())) * 100),
    }
