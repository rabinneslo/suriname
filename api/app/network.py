"""The road network as a graph, the trip destinations, and where every household goes.

Built once per API process (and again after map data is reloaded) from the roads, destinations, zones and households
tables:
- nodes are segment end points, directed edges both ways along every segment, with length, class and road id
- destinations: OpenStreetMap schools, hospitals and clinics, government buildings, offices, shops, ports and mines,
  plus the traffic model's busy 1 km zones as 'other workplaces' (factories, farms, workshops OSM does not show)
- every household gets fixed destinations: a workplace that fits its main earner's sector, a school, a shop,
  a clinic or hospital and a government office, chosen by size and distance (gravity), the same on every run
"""
from __future__ import annotations
import json
import math
from dataclasses import dataclass, field

import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

from .db import fetch_all

KX = math.cos(math.radians(5.8))   # lon -> km scale relative to lat, fine across Suriname's populated north
DEG_KM = 111.32

BASE_KMH = {'motorway': 80, 'trunk': 70, 'primary': 60, 'secondary': 45, 'tertiary': 35, 'unclassified': 30,
            'residential': 25, 'service': 20, 'track': 20, 'living_street': 15}
# vehicles per hour per direction before traffic stalls (passenger car units). GUESS: two-lane roads with
# driveways, side streets and mixed traffic; Suriname's main roads are mostly one lane each way
CAPACITY = {'motorway': 3000, 'trunk': 1800, 'primary': 1300, 'secondary': 1000, 'tertiary': 750, 'unclassified': 500,
            'residential': 450, 'service': 300, 'track': 200, 'living_street': 250}

PURPOSES = ('work', 'school', 'shop', 'health', 'gov')
# where the main earner of each sector works (households.sector indexes this list, see worker/transform.py). GUESS
WORK_KINDS = [
    {'zone': 0.7, 'port': 0.1, 'office': 0.2},                                    # Oil
    {'mine': 0.6, 'zone': 0.4},                                                   # Gold, large-scale & other mining
    {'mine_gold': 1.0},                                                           # Gold, small-scale
    {'government': 0.55, 'school': 0.15, 'hospital': 0.1, 'office': 0.2},         # Government
    {'school': 0.55, 'hospital': 0.45},                                           # Education & health
    {'zone': 0.75, 'port': 0.1, 'mine': 0.15},                                    # Industry & construction
    {'shop': 0.65, 'port': 0.1, 'zone': 0.25},                                    # Trade, transport & hospitality
    {'zone': 1.0},                                                                # Agriculture & fishing
    {'office': 0.55, 'shop': 0.2, 'zone': 0.25},                                  # Other services
    {},                                                                           # No earner
]
PURPOSE_KIND = {'school': 'school', 'shop': 'shop', 'health': 'hospital', 'gov': 'government'}
# distance decay (km) of the gravity choice: people go to nearby schools and shops, farther to work. GUESS
DECAY_KM = {'work': 10.0, 'school': 3.0, 'shop': 2.5, 'health': 8.0, 'gov': 6.0}
MINE_DECAY_KM = 60.0
# long trips (to family in the districts, the beach, the interior): 30 km or more, gravity with a 60 km decay. GUESS
LONG_MIN_KM, LONG_DECAY_KM = 30.0, 60.0
CANDIDATES = 60          # nearest destinations of a kind considered per household
SNAP_KM = 2.5            # a destination or home farther than this from any road is not reached by car


def km_between(a, b) -> float:
    return math.hypot((a[0] - b[0]) * DEG_KM * KX, (a[1] - b[1]) * DEG_KM)


def free_kmh(cls: str | None) -> float:
    return BASE_KMH.get((cls or '').replace('_link', ''), 30)


def capacity(cls: str | None) -> float:
    c = (cls or '')
    return CAPACITY.get(c.replace('_link', ''), 450) * (0.8 if c.endswith('_link') else 1.0)


@dataclass
class Network:
    node_xy: np.ndarray            # (n, 2) lon/lat
    comp: np.ndarray               # connected component per node
    # directed edges, both directions of every segment: edge e goes from src[e] to dst[e]
    src: np.ndarray
    dst: np.ndarray
    length_km: np.ndarray
    free_h: np.ndarray             # hours at free speed
    cap: np.ndarray                # vehicles per hour
    road_id: np.ndarray            # roads.id the edge was built from
    reverse: np.ndarray            # index of the same segment in the other direction
    cls: list
    name: list
    coords: list                   # [lon, lat] list per edge, from src to dst
    indptr: np.ndarray             # CSR of outgoing edges per node (edge ids in `out_edge`)
    out_edge: np.ndarray
    tree: cKDTree
    # destinations
    dest_kind: np.ndarray          # str per destination
    dest_id: np.ndarray            # destinations.id (or -zone for traffic-model zones)
    dest_name: list
    dest_xy: np.ndarray
    dest_node: np.ndarray          # nearest node, -1 when not reached by road
    # households
    hh_id: np.ndarray
    hh_xy: np.ndarray
    hh_district: np.ndarray
    hh_size: np.ndarray
    hh_sector: np.ndarray
    hh_car: np.ndarray             # cars owned
    hh_moped: np.ndarray           # bool
    hh_node: np.ndarray            # nearest node, -1 when the house is far from any road
    hh_dest: dict = field(default_factory=dict)   # purpose -> destination index per household (-1: none)

    def edge_between(self, a: int, b: int) -> int:
        for k in range(self.indptr[a], self.indptr[a + 1]):
            e = self.out_edge[k]
            if self.dst[e] == b:
                return int(e)
        return -1


def _snap(tree: cKDTree, xy: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    if not len(xy):
        return np.zeros(0), np.zeros(0, int)
    d, i = tree.query(np.c_[xy[:, 0] * KX, xy[:, 1]])
    return d * DEG_KM, i


def build_network(seed: int = 7) -> Network:
    roads = fetch_all('SELECT id, name, class, ST_AsGeoJSON(geom, 6) AS g FROM roads')
    index: dict[tuple, int] = {}
    xy: list[tuple[float, float]] = []

    def node(c) -> int:
        k = (round(c[0], 5), round(c[1], 5))   # ~1 m: segment ends that meet share a node
        if k not in index:
            index[k] = len(xy)
            xy.append(k)
        return index[k]

    best: dict[tuple, tuple] = {}
    for r in roads:
        coords = json.loads(r['g'])['coordinates']
        if len(coords) < 2:
            continue
        u, v = node(coords[0]), node(coords[-1])
        if u == v:
            continue
        length = sum(km_between(coords[i - 1], coords[i]) for i in range(1, len(coords)))
        key = (min(u, v), max(u, v))
        if key in best and best[key][2] <= length:
            continue
        best[key] = (u, v, length, r['class'], r['name'], r['id'], coords)

    src, dst, lkm, cls, name, rid, crd, rev = [], [], [], [], [], [], [], []
    for u, v, length, c, nm, i, coords in best.values():
        e = len(src)
        for a, b, cc in ((u, v, coords), (v, u, coords[::-1])):
            src.append(a); dst.append(b); lkm.append(max(length, 0.001)); cls.append(c); name.append(nm or ''); rid.append(i); crd.append(cc)
        rev += [e + 1, e]
    src, dst, lkm = np.array(src), np.array(dst), np.array(lkm)
    n = len(xy)
    node_xy = np.array(xy)
    order = np.argsort(src, kind='stable')
    indptr = np.searchsorted(src[order], np.arange(n + 1))
    comp = connected_components(csr_matrix((np.ones(len(src)), (src, dst)), shape=(n, n)), directed=False)[1]
    tree = cKDTree(np.c_[node_xy[:, 0] * KX, node_xy[:, 1]])

    # ---- destinations
    ds = fetch_all('SELECT id, kind, sub, name, m2, ST_X(geom) AS lon, ST_Y(geom) AS lat FROM destinations')
    zs = fetch_all('SELECT zone, car_trips_in, ST_X(geom) AS lon, ST_Y(geom) AS lat FROM zones')
    kinds = [('mine_gold' if d['kind'] == 'mine' and d['sub'] == 'gold' else d['kind']) for d in ds] + ['zone'] * len(zs)
    dxy = np.array([[d['lon'], d['lat']] for d in ds] + [[z['lon'], z['lat']] for z in zs]).reshape(-1, 2)
    # pull of a destination: square root of its footprint (a market draws more than a corner shop, but not 100x more);
    # zones by the car trips the traffic model sends there
    dweight = np.array([math.sqrt(max(d['m2'], 50)) for d in ds] + [max(z['car_trips_in'], 1) ** 0.5 * 6 for z in zs])
    snap_km, dnode = _snap(tree, dxy)
    dnode = np.where(snap_km <= SNAP_KM, dnode, -1)

    # ---- households
    hh = fetch_all('SELECT hh_id, ST_X(geom) AS lon, ST_Y(geom) AS lat, district, hh_size, sector, n_car, has_moped FROM households ORDER BY hh_id')
    hxy = np.array([[h['lon'], h['lat']] for h in hh]).reshape(-1, 2)
    hsnap, hnode = _snap(tree, hxy)
    hnode = np.where(hsnap <= SNAP_KM, hnode, -1)

    net = Network(node_xy, comp, src, dst, lkm, lkm / np.array([free_kmh(c) for c in cls]), np.array([capacity(c) for c in cls]),
                  np.array(rid), np.array(rev), cls, name, crd, indptr, order, tree,
                  np.array(kinds), np.array([d['id'] for d in ds] + [-z['zone'] for z in zs]),
                  [d['name'] or '' for d in ds] + [f'zone {z["zone"]}' for z in zs], dxy, np.asarray(dnode, dtype=np.int64),
                  np.array([h['hh_id'] for h in hh]), hxy, np.array([h['district'] for h in hh]),
                  np.array([h['hh_size'] for h in hh]), np.array([h['sector'] for h in hh]),
                  np.array([h['n_car'] or 0 for h in hh]), np.array([bool(h['has_moped']) for h in hh]),
                  np.asarray(hnode, dtype=np.int64))
    choose_destinations(net, dweight, np.random.default_rng(seed))
    return net


def choose_destinations(net: Network, dweight: np.ndarray, rng: np.random.Generator) -> None:
    """fixed destinations per household and purpose (gravity: pull x exp(-distance / decay), among the nearest
    destinations of the kind; a household on the road network picks one it can drive to when there is one)"""
    n = len(net.hh_id)
    hcomp = np.where(net.hh_node >= 0, net.comp[np.maximum(net.hh_node, 0)], -1)
    dcomp = np.where(net.dest_node >= 0, net.comp[np.maximum(net.dest_node, 0)], -2)
    by_kind = {k: np.flatnonzero(net.dest_kind == k) for k in np.unique(net.dest_kind)}

    def pick(rows: np.ndarray, kind: str, decay: float) -> np.ndarray:
        out = np.full(len(rows), -1, dtype=np.int64)
        idx = by_kind.get(kind)
        if idx is None or not len(idx) or not len(rows):
            return out
        k = min(CANDIDATES, len(idx))
        t = cKDTree(np.c_[net.dest_xy[idx, 0] * KX, net.dest_xy[idx, 1]])
        d, j = t.query(np.c_[net.hh_xy[rows, 0] * KX, net.hh_xy[rows, 1]], k=k)
        d, j = d.reshape(len(rows), k) * DEG_KM, j.reshape(len(rows), k)
        cand = idx[j]
        w = dweight[cand] * np.exp(-d / decay)
        same = dcomp[cand] == hcomp[rows][:, None]
        w = np.where(same.any(axis=1)[:, None], w * same, w)       # drive where the roads go, if anywhere
        tot = w.sum(axis=1)
        ok = tot > 0
        r = rng.random(len(rows)) * tot
        c = (np.cumsum(w, axis=1) < r[:, None]).sum(axis=1)
        c = np.minimum(c, k - 1)
        out[ok] = cand[np.arange(len(rows)), c][ok]
        return out

    work = np.full(n, -1, dtype=np.int64)
    u = rng.random(n)
    for s, mix in enumerate(WORK_KINDS):
        rows = np.flatnonzero(net.hh_sector == s)
        if not mix or not len(rows):
            continue
        edges = np.cumsum(list(mix.values()))
        which = np.searchsorted(edges, u[rows] * edges[-1], side='right')
        for kk, kind in enumerate(mix):
            sub = rows[which == kk]
            work[sub] = pick(sub, kind, MINE_DECAY_KM if kind.startswith('mine') else DECAY_KM['work'])
    net.hh_dest = {'work': work}
    every = np.arange(n)
    for p, kind in PURPOSE_KIND.items():
        net.hh_dest[p] = pick(every, kind, DECAY_KM[p])
    net.hh_dest['long'] = pick_long(net, dweight, hcomp, dcomp, rng)


def pick_long(net: Network, dweight: np.ndarray, hcomp: np.ndarray, dcomp: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """one far-away destination per car-owning household: a place 30 km or more away by the same roads (a town,
    village or work area: the traffic model's zones), bigger and nearer places more likely"""
    out = np.full(len(net.hh_id), -1, dtype=np.int64)
    zones = np.flatnonzero((net.dest_kind == 'zone') & (net.dest_node >= 0))
    rows = np.flatnonzero((net.hh_car > 0) & (net.hh_node >= 0))
    zx, zy = net.dest_xy[zones, 0], net.dest_xy[zones, 1]
    for c0 in range(0, len(rows), 4000):
        r = rows[c0:c0 + 4000]
        d = np.hypot((net.hh_xy[r, 0, None] - zx[None, :]) * DEG_KM * KX, (net.hh_xy[r, 1, None] - zy[None, :]) * DEG_KM)
        w = dweight[zones][None, :] * np.exp(-d / LONG_DECAY_KM) * (d >= LONG_MIN_KM) * (dcomp[zones][None, :] == hcomp[r, None])
        tot = w.sum(axis=1)
        u = rng.random(len(r)) * tot
        k = np.minimum((np.cumsum(w, axis=1) < u[:, None]).sum(axis=1), len(zones) - 1)
        out[r[tot > 0]] = zones[k[tot > 0]]
    return out
