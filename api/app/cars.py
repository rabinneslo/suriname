"""Every car, all day: a day plan per car of the households in view.

A household's cars make the trips the traffic model gives the household (traffic.Demand: the district's car trips
per hour and purpose, shared over its car owners): each car gets home-based tours, for example
home -> office at 7:12, parked there until 16:40, office -> home. How many tours and when follow the same hourly
shares, so on average the cars drawn one to one match the traffic loaded onto the roads. A tour that would start
before the car is back home is dropped (one car cannot be in two places).

Routes: the quickest route at free speed, timed with the speeds of the hour the car drives in (so cars crawl in jams).
Plans are the same every time for the same household, year and day type (seeded by the household id).
"""
from __future__ import annotations

import numpy as np
from scipy.sparse.csgraph import dijkstra

from .network import Network, km_between
from .traffic import TrafficResult, graph
from .trips import LAST_HOP_KMH, thin

SECTORS = ['Oil', 'Gold, large-scale & other mining', 'Gold, small-scale', 'Government', 'Education & health', 'Industry & construction',
           'Trade, transport & hospitality', 'Agriculture & fishing', 'Other services', 'No earner (pension, transfers)']
PURPOSE_LABEL = {'work': 'work', 'school': 'school run', 'shop': 'shopping', 'health': 'clinic or hospital', 'gov': 'government office'}
MIN_STAY = 15          # minutes at the destination at least


def _weights(dem) -> dict[str, np.ndarray]:
    """car weight per household and purpose (the household's share of its district's car trips)"""
    if getattr(dem, '_car_w', None) is None:
        n = len(dem.hd)
        out = {}
        for p, (sel, wc, _wm) in dem.hh_w.items():
            w = np.zeros(n)
            w[sel] = wc
            out[p] = w
        dem._car_w = out
    return dem._car_w


def tours(net: Network, res: TrafficResult, i: int, seed: int) -> list[list[dict]]:
    """home-based tours per car of household row i: [(purpose, depart hour, back hour, minute offsets)]"""
    dem = res.dem
    n_car = int(net.hh_car[i])
    if n_car <= 0 or net.hh_node[i] < 0:
        return []
    d = dem.hd[i]
    w = _weights(dem)
    rng = np.random.default_rng([seed, int(net.hh_id[i])])
    shift = 1.0
    if dem.health:                               # cycle paths: some trips go by bike
        shift = 1 - dem.health['car_trips_to_bike'] / max(1, dem.health['car_trips_today'])
    cars = []
    for _ in range(n_car):
        cand = []
        for p in w:
            if w[p][i] <= 0:
                continue
            to = dem.share[(p, 'to')][d] * dem.T[d] * w[p][i] / n_car * shift
            back = dem.share[(p, 'back')][d] * dem.T[d] * w[p][i] / n_car * shift
            e = float(to.sum())
            k = int(e) + int(rng.random() < e - int(e))
            for _ in range(k):
                h0 = int(rng.choice(24, p=to / to.sum()))
                later = back * (np.arange(24) > h0)
                h1 = int(rng.choice(24, p=later / later.sum())) if later.sum() > 0 else min(23, h0 + 1)
                cand.append((h0 * 60 + float(rng.random() * 60), h1 * 60 + float(rng.random() * 60), p))
        cand.sort()
        cars.append(cand)
    return cars


class Router:
    """quickest free-speed routes into a set of tree roots, timed at each hour's speeds"""

    def __init__(self, net: Network, res: TrafficResult, roots: np.ndarray):
        self.net, self.res = net, res
        self.roots = np.unique(roots)
        self.pred = dijkstra(graph(net, net.free_h, transpose=True), directed=True, indices=self.roots, return_predecessors=True)[1] \
            if len(self.roots) else np.zeros((0, len(net.node_xy)), int)
        self.row = {int(r): k for k, r in enumerate(self.roots)}

    def nodes(self, start: int, root: int) -> list[int] | None:
        pred = self.pred[self.row[root]]
        out = [start]
        for _ in range(100_000):
            p = int(pred[out[-1]])
            if p < 0:
                break
            out.append(p)
        return out if out[-1] == root else None

    def leg(self, frm: list, to: list, nodes: list[int], depart: float) -> tuple[list, list]:
        """coordinates and clock times (minutes since midnight) from `frm` over `nodes` to `to`"""
        net = self.net
        hour = int(depart // 60) % 24
        t_edge = self.res.edge_hours[hour]
        coords, times = [frm], [depart]
        t = depart + km_between(frm, net.node_xy[nodes[0]]) / LAST_HOP_KMH * 60
        coords.append([round(float(net.node_xy[nodes[0], 0]), 5), round(float(net.node_xy[nodes[0], 1]), 5)]); times.append(t)
        for a, b in zip(nodes[:-1], nodes[1:]):
            e = net.edge_between(a, b)
            if e < 0:
                continue
            seg, hrs, length = net.coords[e], float(t_edge[e]), float(net.length_km[e])
            for k in range(1, len(seg)):
                t += hrs * km_between(seg[k - 1], seg[k]) / length * 60
                coords.append([round(seg[k][0], 5), round(seg[k][1], 5)]); times.append(t)
        t += km_between(coords[-1], to) / LAST_HOP_KMH * 60
        coords.append(to); times.append(t)
        coords, times = thin(coords, times, 0.05)
        return coords, [round(x, 1) for x in times]


def plans(net: Network, res: TrafficResult, rows: np.ndarray, seed: int = 1) -> list[dict]:
    """day plans for every car of the household rows"""
    dem = res.dem
    per_car = [(i, tours(net, res, int(i), seed)) for i in rows]
    roots = [dem.roots[dem.root_of_dest[net.hh_dest[p][i]]] for i, cars in per_car for c in cars for (_, _, p) in c]
    router = Router(net, res, np.array(roots, dtype=np.int64))
    out = []
    for i, cars in per_car:
        home = [round(float(net.hh_xy[i, 0]), 5), round(float(net.hh_xy[i, 1]), 5)]
        for k, cand in enumerate(cars):
            legs, free_at = [], -1.0
            for dep, back, p in cand:
                if dep < free_at:
                    continue                     # the car is still out on an earlier tour
                dest = int(net.hh_dest[p][i])
                root = int(dem.roots[dem.root_of_dest[dest]])
                nodes = router.nodes(int(net.hh_node[i]), root)
                if not nodes:
                    continue
                door = [round(float(net.dest_xy[dest, 0]), 5), round(float(net.dest_xy[dest, 1]), 5)]
                c1, t1 = router.leg(home, door, nodes, dep)
                back = max(back, t1[-1] + MIN_STAY)
                c2, t2 = router.leg(door, home, nodes[::-1], back)
                info = {'purpose': p, 'label': PURPOSE_LABEL[p], 'kind': str(net.dest_kind[dest]), 'name': net.dest_name[dest],
                        'dest_id': int(net.dest_id[dest]), 'dest': door}
                legs.append({**info, 'to_home': False, 'coords': c1, 'min': t1})
                legs.append({**info, 'to_home': True, 'coords': c2, 'min': t2})
                free_at = t2[-1]
            out.append({'hh_id': int(net.hh_id[i]), 'car': k + 1, 'home': home, 'legs': legs})
    return out


def in_box(net: Network, bbox: tuple[float, float, float, float]) -> np.ndarray:
    w, s, e, n = bbox
    x, y = net.hh_xy[:, 0], net.hh_xy[:, 1]
    return np.flatnonzero((x >= w) & (x <= e) & (y >= s) & (y <= n) & (net.hh_car > 0) & (net.hh_node >= 0))
