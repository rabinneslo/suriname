"""Car trips from home: households that own a car drive over the street network to work/shop/school zones and back.

Built once per API process from the roads, zones and households tables:
- a graph of the road network (segment end points are the nodes, travel time is the cost)
- shortest-time trees from the busiest destination zones (scipy Dijkstra)
- car-owning households snapped to their nearest road node
A request samples departing households for one hour, routes each one and returns the path with times.
"""
from __future__ import annotations
import json
import math
import threading
from dataclasses import dataclass

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import dijkstra
from scipy.spatial import cKDTree

from .db import fetch_all

BASE_KMH = {'motorway': 80, 'trunk': 70, 'primary': 60, 'secondary': 45, 'tertiary': 35, 'unclassified': 30,
            'residential': 25, 'service': 20, 'track': 20, 'living_street': 15}
CONGESTION_FACTOR = {'free': 1.0, 'near capacity': 0.7, 'busy': 0.5, 'over capacity': 0.3}
N_DESTINATIONS = 250          # busiest zones as destinations (about 75% of all car trips attracted)
KX = math.cos(math.radians(5.8))   # lon -> km scale relative to lat, fine across Suriname's populated north


def speed_kmh(cls: str | None, congestion: str | None, hour: int) -> float:
    base = BASE_KMH.get((cls or '').replace('_link', ''), 30)
    rush = hour in (6, 7, 8, 16, 17, 18)  # congestion from the traffic model applies at rush hours only
    return base * (CONGESTION_FACTOR.get(congestion or 'free', 1.0) if rush else 1.0)


def return_share(hour: int) -> float:
    """share of the trips in this hour that drive home (from a zone) rather than leave home"""
    if hour < 11:
        return 0.1
    if hour < 15:
        return 0.5
    return 0.85


def km(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.hypot((a[0] - b[0]) * 111.32 * KX, (a[1] - b[1]) * 111.32)


@dataclass
class Network:
    node_xy: np.ndarray                 # (n, 2) lon/lat
    edge_coords: dict                   # (u, v) -> list of [lon, lat] from u to v
    edge_info: dict                     # (u, v) -> (km, class, congestion)
    adj_rows: np.ndarray
    adj_cols: np.ndarray
    adj_km: np.ndarray
    adj_cls: list
    adj_cong: list
    tree: cKDTree
    dest_zone: np.ndarray               # destination zone ids
    dest_node: np.ndarray               # nearest node per destination
    dest_weight: np.ndarray             # car trips attracted
    dest_xy: np.ndarray
    owners: list                        # (hh_id, lon, lat, district, n_car, node)


def build_network() -> Network:
    roads = fetch_all('SELECT class, congestion, ST_AsGeoJSON(geom, 6) AS g FROM roads')
    index: dict[tuple, int] = {}
    xy: list[tuple[float, float]] = []

    def node(c) -> int:
        k = (round(c[0], 5), round(c[1], 5))   # ~1 m: segment ends that meet share a node
        if k not in index:
            index[k] = len(xy)
            xy.append(k)
        return index[k]

    edge_coords, edge_info = {}, {}
    rows, cols, kms, clss, congs = [], [], [], [], []
    for r in roads:
        coords = json.loads(r['g'])['coordinates']
        if len(coords) < 2:
            continue
        u, v = node(coords[0]), node(coords[-1])
        if u == v:
            continue
        length = sum(km(coords[i - 1], coords[i]) for i in range(1, len(coords)))
        if (u, v) in edge_info and edge_info[(u, v)][0] <= length:
            continue
        edge_coords[(u, v)] = coords
        edge_coords[(v, u)] = coords[::-1]
        edge_info[(u, v)] = edge_info[(v, u)] = (length, r['class'], r['congestion'])
        for a, b in ((u, v), (v, u)):
            rows.append(a); cols.append(b); kms.append(length); clss.append(r['class']); congs.append(r['congestion'])
    node_xy = np.array(xy)
    tree = cKDTree(np.c_[node_xy[:, 0] * KX, node_xy[:, 1]])

    zones = fetch_all(f'SELECT zone, car_trips_in, ST_X(geom) AS lon, ST_Y(geom) AS lat FROM zones ORDER BY car_trips_in DESC LIMIT {N_DESTINATIONS}')
    dxy = np.array([[z['lon'], z['lat']] for z in zones]) if zones else np.zeros((0, 2))
    dnode = tree.query(np.c_[dxy[:, 0] * KX, dxy[:, 1]])[1] if len(dxy) else np.zeros(0, int)

    hh = fetch_all('SELECT hh_id, ST_X(geom) AS lon, ST_Y(geom) AS lat, district, n_car FROM households WHERE n_car > 0')
    hxy = np.array([[h['lon'], h['lat']] for h in hh]) if hh else np.zeros((0, 2))
    hnode = tree.query(np.c_[hxy[:, 0] * KX, hxy[:, 1]])[1] if len(hxy) else []
    owners = [(h['hh_id'], h['lon'], h['lat'], h['district'], h['n_car'], int(n)) for h, n in zip(hh, hnode)]

    return Network(node_xy, edge_coords, edge_info, np.array(rows), np.array(cols), np.array(kms), clss, congs, tree,
                   np.array([z['zone'] for z in zones]), np.asarray(dnode), np.array([z['car_trips_in'] for z in zones]), dxy, owners)


def thin(coords: list, times: list, min_km: float = 0.04) -> tuple[list, list]:
    """drop points closer than min_km to the last kept one (keeps the payload small; the ends stay)"""
    if len(coords) <= 2:
        return coords, times
    keep_c, keep_t = [coords[0]], [times[0]]
    for c, t in zip(coords[1:-1], times[1:-1]):
        if km(keep_c[-1], c) >= min_km:
            keep_c.append(c); keep_t.append(t)
    keep_c.append(coords[-1]); keep_t.append(times[-1])
    return keep_c, keep_t


class TripPlanner:
    def __init__(self) -> None:
        self._net: Network | None = None
        self._trees: dict[bool, tuple[np.ndarray, np.ndarray]] = {}
        self._lock = threading.Lock()
        self._version: str | None = None

    def ensure(self, version: str) -> None:
        """rebuild the network after roads or households were reloaded"""
        with self._lock:
            if version != self._version:
                self._net, self._trees, self._version = None, {}, version

    def net(self) -> Network:
        with self._lock:
            if self._net is None:
                self._net = build_network()
            return self._net

    def trees(self, rush: bool) -> tuple[np.ndarray, np.ndarray]:
        """shortest travel time (hours) and predecessors from every destination node, rush hour or not"""
        net = self.net()
        with self._lock:
            if rush not in self._trees:
                hour = 7 if rush else 11
                hours = np.array([k / speed_kmh(c, g, hour) for k, c, g in zip(net.adj_km, net.adj_cls, net.adj_cong)])
                n = len(net.node_xy)
                graph = coo_matrix((hours, (net.adj_rows, net.adj_cols)), shape=(n, n)).tocsr()
                dist, pred = dijkstra(graph, directed=True, indices=net.dest_node, return_predecessors=True)
                self._trees[rush] = (dist.astype(np.float32), pred.astype(np.int32))
            return self._trees[rush]

    def path(self, pred_row: np.ndarray, start: int) -> list[int] | None:
        """node path from `start` to the tree's root (the destination), following predecessors"""
        out = [start]
        cur = start
        for _ in range(100_000):
            p = int(pred_row[cur])
            if p < 0:
                break
            out.append(p)
            cur = p
        return out if len(out) > 1 else None

    def plan(self, trips_by_district: dict[str, float], hour: int, limit: int = 600, seed: int = 1,
             bbox: tuple[float, float, float, float] | None = None) -> dict:
        net = self.net()
        rush = hour in (6, 7, 8, 16, 17, 18)
        dist, pred = self.trees(rush)
        rng = np.random.default_rng(seed * 100 + hour)
        owners = net.owners
        if bbox:
            w, s, e, n = bbox
            owners = [o for o in owners if w <= o[1] <= e and s <= o[2] <= n]
        if not owners or not len(net.dest_node):
            return {'trips': [], 'per_dot': 1, 'total_trips': 0}
        # trips leaving from the owners in view: each district's trips shared by its car owners (two cars, twice the chance)
        cars_by_district: dict[str, int] = {}
        for o in net.owners:
            cars_by_district[o[3]] = cars_by_district.get(o[3], 0) + o[4]
        weight = np.array([trips_by_district.get(o[3], 0.0) * o[4] / max(1, cars_by_district.get(o[3], 1)) for o in owners])
        total = float(weight.sum())
        if total <= 0:
            return {'trips': [], 'per_dot': 1, 'total_trips': 0}
        n_dots = int(min(limit, max(1, round(total))))
        per_dot = total / n_dots
        picks = rng.choice(len(owners), size=n_dots, p=weight / total)
        back = rng.random(n_dots) < return_share(hour)
        trips = []
        for i, home_back in zip(picks, back):
            hh_id, lon, lat, district, n_car, hnode = owners[i]
            # destination: busy zones nearby are more likely (gravity with a 10 km scale)
            d_km = np.hypot((net.dest_xy[:, 0] - lon) * 111.32 * KX, (net.dest_xy[:, 1] - lat) * 111.32)
            dw = net.dest_weight * np.exp(-d_km / 10.0) * (d_km > 0.3)
            reach = np.isfinite(dist[:, hnode])
            dw = dw * reach
            if dw.sum() <= 0:
                continue
            j = int(rng.choice(len(dw), p=dw / dw.sum()))
            nodes = self.path(pred[j], hnode)
            if not nodes:
                continue
            coords: list[list[float]] = [[round(lon, 5), round(lat, 5)]]
            times = [0.0]
            t = 0.0
            for a, b in zip(nodes[:-1], nodes[1:]):
                seg = net.edge_coords[(a, b)]
                length, cls, cong = net.edge_info[(a, b)]
                v = speed_kmh(cls, cong, hour)
                for k in range(1, len(seg)):
                    t += km(seg[k - 1], seg[k]) / v
                    coords.append([round(seg[k][0], 5), round(seg[k][1], 5)])
                    times.append(round(t * 60, 2))   # minutes
            coords, times = thin(coords, times)
            if home_back:  # same route, driven from the zone to the house
                total_t = times[-1]
                coords = coords[::-1]
                times = [round(total_t - x, 2) for x in times[::-1]]
            trips.append({'hh_id': hh_id, 'to_home': bool(home_back), 'zone': int(net.dest_zone[j]),
                          'depart_min': round(float(rng.random() * 60), 1), 'coords': coords, 'min': times})
        return {'trips': trips, 'per_dot': round(per_dot, 2), 'total_trips': round(total)}


planner = TripPlanner()
