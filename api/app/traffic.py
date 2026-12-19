"""Traffic jams: every household's car and moped trips, hour by hour, loaded onto the road network.

For one run, year and day type:
1. trips per district and hour come from the simulation (hourly_profile: car_trips, moped_trips), and so does the
   purpose: the change in people at work, at school and out (shops, clinics, offices) from one hour to the next
   says how many leave home for each purpose and how many come back
2. those trips are shared over the households that own a car (or moped) in the district, and each household drives to
   its own fixed destination for the purpose (see network.py)
3. every trip takes the quickest route; the vehicles on each road in an hour against its capacity (v/c) say how busy it
   is. Busy roads get slower (BPR curve), so the busiest hours are routed again with the slower times and the two
   loadings averaged (one step of the method of successive averages)
4. v/c of 1 or more is a jam (file): more cars want to pass than the road can take

Not in the model: lorries, buses, taxis and through traffic (BACKGROUND adds a share for them), parked cars and
crossings. The capacities are guesses (network.py), so treat the colours as 'where and when', not exact queue lengths.
"""
from __future__ import annotations
import lzma
import threading
from collections import OrderedDict

import numba
import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra

from .db import fetch_all, fetch_one, pool
from .network import KX, Network, PURPOSES, build_network

MOPED_PCU = 0.3            # a moped takes about a third of a car's road space. GUESS
BACKGROUND = 1.2           # lorries, buses, taxis and vans on top of household trips. GUESS
OUT_SPLIT = {'shop': 0.7, 'health': 0.1, 'gov': 0.2}   # what people 'out' are doing. GUESS
BPR_A, BPR_B = 0.15, 4.0   # travel time = free time x (1 + a (v/c)^b)
JAM_VC, BUSY_VC = 1.0, 0.8
ROOT_CELL_KM = 0.6         # destinations within the same 600 m square share one route tree
CHUNK = 256                # route trees computed at a time (memory)
# long trips (30 km+) per car per day, out and back, by day type: about one weekend trip a month and a few on weekdays.
# GUESS, set so that the fleet's kilometres come near the petrol Suriname burns (see fuel_year)
LONG_TRIPS_PER_CAR = {'weekday': 0.05, 'sunday': 0.25}
LONG_OUT = np.array([0, 0, 0, 0, 0, 1, 3, 4, 4, 3, 2, 1, 1, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 0], float)
LONG_BACK = np.array([0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 2, 3, 4, 4, 3, 2, 1, 1, 0, 0], float)
MSA_HOURS = 4              # busiest hours routed again with congested travel times


# ------------------------------------------------------------------ numba kernels
@numba.njit(cache=True)
def _tree_edges(pred, indptr, out_edge, dst, inbound):
    """edge id per node of each tree: inbound=True, edge node -> pred (toward the root); else pred -> node"""
    J, N = pred.shape
    out = np.full((J, N), -1, np.int32)
    for j in range(J):
        for n in range(N):
            p = pred[j, n]
            if p < 0:
                continue
            a, b = (n, p) if inbound else (p, n)
            for k in range(indptr[a], indptr[a + 1]):
                e = out_edge[k]
                if dst[e] == b:
                    out[j, n] = e
                    break
    return out


@numba.njit(cache=True)
def _tree_order(pred, roots):
    """nodes of each tree, leaves before the nodes they hang from (reverse breadth-first from the root); -1 pads"""
    J, N = pred.shape
    order = np.full((J, N), -1, np.int64)
    count = np.zeros(N + 1, np.int64)
    kids = np.zeros(N, np.int64)
    for j in range(J):
        count[:] = 0
        for n in range(N):
            p = pred[j, n]
            if p >= 0:
                count[p + 1] += 1
        for n in range(N):
            count[n + 1] += count[n]
        fill = count[:N].copy()
        for n in range(N):
            p = pred[j, n]
            if p >= 0:
                kids[fill[p]] = n
                fill[p] += 1
        # breadth-first from the root into order[j], then reverse it
        order[j, 0] = roots[j]
        head, tail = 0, 1
        while head < tail:
            n = order[j, head]
            head += 1
            for k in range(count[n], count[n + 1]):
                order[j, tail] = kids[k]
                tail += 1
        order[j, :tail] = order[j, :tail][::-1].copy()
    return order


@numba.njit(cache=True)
def _push(order, tedge, src, dst, inbound, starts, ends, pair_node, values, flow):
    """add each pair's demand (values[h, pair]) along its tree path; flow[h, edge] += vehicles.
    Nodes are visited farthest first, so a node's own demand plus everything that passes through it moves one step on."""
    J, N = order.shape
    H = values.shape[0]
    acc = np.zeros((N, H))
    for j in range(J):
        a, b = starts[j], ends[j]
        if a == b:
            continue
        for q in range(a, b):
            n = pair_node[q]
            for h in range(H):
                acc[n, h] += values[h, q]
        for i in range(N):
            n = order[j, i]
            if n < 0:
                break
            e = tedge[j, n]
            if e < 0:
                continue
            nxt = dst[e] if inbound else src[e]
            for h in range(H):
                v = acc[n, h]
                if v != 0.0:
                    flow[h, e] += v
                    acc[nxt, h] += v
                    acc[n, h] = 0.0
        # whatever reached the root (or nodes the tree does not reach) is dropped
        for q in range(a, b):
            n = pair_node[q]
            for h in range(H):
                acc[n, h] = 0.0
        for i in range(N):
            n = order[j, i]
            if n < 0:
                break
            for h in range(H):
                acc[n, h] = 0.0


# ------------------------------------------------------------------ demand
class Demand:
    """vehicle trips (PCU) per hour for every (route tree, start node) pair, outbound and back"""

    def __init__(self, net: Network, rows: list[dict], day_type: str = 'weekday', long_trips: bool = True):
        districts = sorted({r['district'] for r in rows} | set(np.unique(net.hh_district)))
        di = {d: i for i, d in enumerate(districts)}
        D = len(districts)
        T = np.zeros((D, 24)); M = np.zeros((D, 24))
        act = {k: np.zeros((D, 24)) for k in ('work', 'school', 'out')}
        for r in rows:
            i, h = di[r['district']], r['hour']
            T[i, h] += r['car_trips'] or 0; M[i, h] += r['moped_trips'] or 0
            for k in act:
                act[k][i, h] += r[k] or 0
        self.act = act
        # share of each hour's trips by purpose and direction, from the change in people at each activity
        nxt = np.roll(np.arange(24), -1)
        flows = {}
        for k, purposes in (('work', {'work': 1.0}), ('school', {'school': 1.0}), ('out', OUT_SPLIT)):
            dlt = act[k][:, nxt] - act[k]
            for p, f in purposes.items():
                flows[(p, 'to')] = np.maximum(dlt, 0) * f
                flows[(p, 'back')] = np.maximum(-dlt, 0) * f
        total = sum(flows.values())
        none = total <= 0
        share = {}
        for key, v in flows.items():
            s = np.where(none, 0.0, v / np.where(none, 1, total))
            if key[0] in OUT_SPLIT:       # an hour without any change: errands, half out and half back
                s = s + np.where(none, 0.5 * OUT_SPLIT[key[0]], 0.0)
            share[key] = s

        hd = np.array([di[d] for d in net.hh_district])
        self.hd, self.T, self.M, self.share = hd, T, M, share
        self.hh_w: dict[str, tuple] = {}          # purpose -> (household rows, car weight, moped weight)
        on_road = net.hh_node >= 0
        roots, root_of_dest = trip_roots(net)
        self.roots = roots
        self.root_of_dest = root_of_dest
        n_nodes = len(net.node_xy)
        pair_keys, vals = [], {k: [] for k in ('car_to', 'mop_to', 'car_back', 'mop_back')}
        self.arrivals = np.zeros(len(net.dest_kind))    # vehicles arriving per day per destination
        for p in PURPOSES:
            dest = net.hh_dest[p]
            elig = np.ones(len(dest), bool)
            if p == 'work':
                elig = net.hh_sector != 9
            elif p == 'school':
                elig = net.hh_size >= 3
            ok = elig & on_road & (dest >= 0)
            root = np.where(dest >= 0, root_of_dest[np.maximum(dest, 0)], -1)
            ok &= root >= 0
            # only trips the roads can carry: home and destination on the same connected network
            ok &= net.comp[roots[np.maximum(root, 0)]] == net.comp[np.maximum(net.hh_node, 0)]
            wc = net.hh_car * ok
            wm = net.hh_moped * ok
            sc = np.bincount(hd, weights=wc, minlength=D)
            sm = np.bincount(hd, weights=wm, minlength=D)
            wcn = np.where(sc[hd] > 0, wc / np.maximum(sc[hd], 1e-9), 0.0)
            wmn = np.where(sm[hd] > 0, wm / np.maximum(sm[hd], 1e-9), 0.0)
            sel = np.flatnonzero(ok & ((wcn > 0) | (wmn > 0)))
            if not len(sel):
                continue
            self.hh_w[p] = (sel, wcn[sel], wmn[sel])
            # group households by (district, route tree, start node): same trips, summed weights
            r = root_of_dest[dest[sel]]
            key = (hd[sel].astype(np.int64) * len(roots) + r) * n_nodes + net.hh_node[sel]
            uk, inv = np.unique(key, return_inverse=True)
            gc = np.bincount(inv, weights=wcn[sel]); gm = np.bincount(inv, weights=wmn[sel])
            gd = uk // (len(roots) * n_nodes)
            v = {k: np.zeros((24, len(uk)), np.float32) for k in vals}
            for h in range(24):
                car_h = T[gd, h] * gc; mop_h = M[gd, h] * gm
                for d in ('to', 'back'):
                    v[f'car_{d}'][h] = share[(p, d)][gd, h] * car_h
                    v[f'mop_{d}'][h] = share[(p, d)][gd, h] * mop_h
            pair_keys.append(uk % (len(roots) * n_nodes))
            for k in vals:
                vals[k].append(v[k])
            # arrivals per destination (vehicles, not PCU): per household, then summed by destination
            veh_day = np.zeros(len(sel))
            for h in range(24):
                veh_day += share[(p, 'to')][hd[sel], h] * (T[hd[sel], h] * wcn[sel] + M[hd[sel], h] * wmn[sel])
            self.arrivals += np.bincount(dest[sel], weights=veh_day, minlength=len(self.arrivals))
        # long trips on top of the simulation's daily trips: each car-owning household now and then drives far
        self.long_cars = 0.0
        dest = net.hh_dest.get('long') if long_trips else None
        if dest is not None:
            sel = np.flatnonzero((dest >= 0) & (net.hh_node >= 0) & (net.hh_car > 0))
            r = root_of_dest[dest[sel]]
            sel, r = sel[r >= 0], r[r >= 0]
            ok = net.comp[roots[r]] == net.comp[net.hh_node[sel]]
            sel, r = sel[ok], r[ok]
            rate = LONG_TRIPS_PER_CAR.get(day_type, LONG_TRIPS_PER_CAR['weekday'])
            key = (hd[sel].astype(np.int64) * len(roots) + r) * n_nodes + net.hh_node[sel]
            uk, inv = np.unique(key, return_inverse=True)
            cars = np.bincount(inv, weights=net.hh_car[sel].astype(float) * rate)
            mop = np.bincount(inv, weights=net.hh_moped[sel].astype(float) * rate * 0.2)
            v = {}
            for k, sh in (('to', LONG_OUT / LONG_OUT.sum()), ('back', LONG_BACK / LONG_BACK.sum())):
                v[f'car_{k}'] = (sh[:, None] * cars[None, :]).astype(np.float32)
                v[f'mop_{k}'] = (sh[:, None] * mop[None, :]).astype(np.float32)
            pair_keys.append(uk % (len(roots) * n_nodes))
            for k in vals:
                vals[k].append(v[k])
            self.long_cars = float(cars.sum())
            self.arrivals += np.bincount(dest[sel], weights=net.hh_car[sel] * rate, minlength=len(self.arrivals))
        keys = np.concatenate(pair_keys) if pair_keys else np.zeros(0, np.int64)
        # one entry per (tree, node), sorted by tree: cars and mopeds per hour, outbound and back
        uk, inv = np.unique(keys, return_inverse=True)
        for k in vals:
            m = np.concatenate(vals[k], axis=1) if pair_keys else np.zeros((24, 0), np.float32)
            out = np.zeros((24, len(uk)), np.float32)
            for h in range(24):
                out[h] = np.bincount(inv, weights=m[h], minlength=len(uk))
            setattr(self, k, out)
        self.pair_root = (uk // n_nodes).astype(np.int64)
        self.pair_node = (uk % n_nodes).astype(np.int64)
        self.offsets = np.searchsorted(self.pair_root, np.arange(len(roots) + 1)).astype(np.int64)
        self.bike_car = self.bike_mop = None       # share of car / moped trips per pair that switch to a bike
        self.health: dict | None = None

    def pcu(self, car: np.ndarray, mop: np.ndarray) -> np.ndarray:
        """road load: cars and mopeds left after the switch to bikes, plus lorries, buses and taxis on top of today's trips"""
        fc = 0 if self.bike_car is None else self.bike_car
        fm = 0 if self.bike_mop is None else self.bike_mop
        today = car + MOPED_PCU * mop
        return (car * (1 - fc) + MOPED_PCU * mop * (1 - fm) + (BACKGROUND - 1) * today).astype(np.float64)

    @property
    def to(self) -> np.ndarray:
        return self.pcu(self.car_to, self.mop_to)

    @property
    def back(self) -> np.ndarray:
        return self.pcu(self.car_back, self.mop_back)


def trip_roots(net: Network) -> tuple[np.ndarray, np.ndarray]:
    """route-tree roots: the road node nearest to each 600 m square that holds destinations; root index per destination"""
    ok = net.dest_node >= 0
    cell = ROOT_CELL_KM / 111.32
    cx = np.floor(net.dest_xy[:, 0] / cell).astype(np.int64); cy = np.floor(net.dest_xy[:, 1] / cell).astype(np.int64)
    key = np.where(ok, cx * 1_000_000 + cy, -1)
    uk, inv = np.unique(key[ok], return_inverse=True)
    # node nearest to the mean position of the cell's destinations, within the same component as most of them
    roots = np.zeros(len(uk), np.int64)
    sx = np.bincount(inv, weights=net.dest_xy[ok, 0]) / np.bincount(inv)
    sy = np.bincount(inv, weights=net.dest_xy[ok, 1]) / np.bincount(inv)
    _, nearest = net.tree.query(np.c_[sx * KX, sy])
    dn = net.dest_node[ok]
    for i in range(len(uk)):
        members = dn[inv == i]
        comps = net.comp[members]
        main = np.bincount(comps).argmax()
        roots[i] = nearest[i] if net.comp[nearest[i]] == main else members[comps == main][0]
    root_of = np.full(len(net.dest_node), -1, np.int64)
    root_of[np.flatnonzero(ok)] = inv
    # a destination in another component than its cell's root goes to its own node: add it as a root
    extra = []
    for d in np.flatnonzero(ok):
        if net.comp[roots[root_of[d]]] != net.comp[net.dest_node[d]]:
            extra.append(d)
    if extra:
        start = len(roots)
        roots = np.concatenate([roots, net.dest_node[extra]])
        root_of[extra] = np.arange(start, start + len(extra))
    return roots, root_of


# ------------------------------------------------------------------ assignment
def graph(net: Network, edge_hours: np.ndarray, transpose: bool) -> csr_matrix:
    n = len(net.node_xy)
    a, b = (net.dst, net.src) if transpose else (net.src, net.dst)
    # duplicate (a, b) pairs keep the quickest (csr sums duplicates, so drop slower ones first)
    order = np.lexsort((edge_hours, b, a))
    a2, b2, w2 = a[order], b[order], edge_hours[order]
    first = np.r_[True, (a2[1:] != a2[:-1]) | (b2[1:] != b2[:-1])]
    return csr_matrix((w2[first], (a2[first], b2[first])), shape=(n, n))


def load(net: Network, dem: Demand, edge_hours: np.ndarray, hours: list[int], symmetric: bool) -> np.ndarray:
    """vehicles per hour on every directed edge (rows: `hours`) with all trips on their quickest route"""
    E = len(net.src)
    flow = np.zeros((len(hours), E))
    vt = np.ascontiguousarray(dem.to[hours]); vb = np.ascontiguousarray(dem.back[hours])  # PCU per pair
    g_in = graph(net, edge_hours, transpose=True)
    g_out = g_in if symmetric else graph(net, edge_hours, transpose=False)
    # only the trees that carry trips in these hours
    cum = np.r_[0.0, np.cumsum(vt.sum(axis=0) + vb.sum(axis=0))]
    active = np.flatnonzero(cum[dem.offsets[1:]] - cum[dem.offsets[:-1]] > 0)
    for c0 in range(0, len(active), CHUNK):
        idx = active[c0:c0 + CHUNK]
        roots = dem.roots[idx]
        starts, ends = dem.offsets[idx], dem.offsets[idx + 1]
        tree = None
        for inbound, vals in ((True, vt), (False, vb)):
            if not any(vals[:, a:b].any() for a, b in zip(starts, ends)):
                continue
            if tree is None or not symmetric:
                # inbound: quickest paths from every node to the root (on the reversed graph); back: from the root.
                # With the same time both ways (free flow) one tree serves both directions.
                pred = dijkstra(g_in if inbound else g_out, directed=True, indices=roots, return_predecessors=True)[1].astype(np.int64)
                tree = (pred, _tree_order(pred, roots.astype(np.int64)))
            pred, order = tree
            tedge = _tree_edges(pred, net.indptr, net.out_edge, net.dst, inbound)
            _push(order, tedge, net.src, net.dst, inbound, starts, ends, dem.pair_node, vals, flow)
    return flow


# ------------------------------------------------------------------ weather
# Heavy rain: a downpour of 20 mm or more floods low streets in Paramaribo within the hour (the meteo service says
# flooding starts around 50 mm, in Paramaribo lower; old drains and pumps). Scenario 'rain': such showers in the morning
# and afternoon rush. GUESSES until there is a flood map of the city:
RAIN_HOURS = (6, 7, 8, 14, 15, 16, 17)
RAIN_CAPACITY = 0.85            # every road: less grip and sight, longer gaps
FLOOD_CAPACITY = 0.5            # flooded street: one lane usable, cars wade
FLOOD_SPEED = 0.4               # flooded street: speed falls to 40%
# flood-prone: the low streets of North Paramaribo and the old centre (NOS 2022: streets lower than their surroundings,
# old culverts), minor and tertiary roads in this box
FLOOD_BOX = (-55.24, 5.81, -55.13, 5.87)
FLOOD_CLASSES = {'tertiary', 'unclassified', 'residential', 'service', 'track', 'living_street', 'tertiary_link'}
# days with such a downpour, by month (Paramaribo: wettest May-June, driest September-November). GUESS from rainfall
HEAVY_RAIN_DAYS = {1: 3, 2: 2, 3: 2, 4: 3, 5: 6, 6: 6, 7: 4, 8: 2, 9: 1, 10: 1, 11: 1, 12: 3}
WEATHER = ('dry', 'rain')


def flood_prone(net: Network) -> np.ndarray:
    w, s_, e, n = FLOOD_BOX
    mid = np.array([c[len(c) // 2] for c in net.coords])
    inside = (mid[:, 0] >= w) & (mid[:, 0] <= e) & (mid[:, 1] >= s_) & (mid[:, 1] <= n)
    return inside & np.array([c in FLOOD_CLASSES for c in net.cls])


def conditions(net: Network, weather: str) -> tuple[np.ndarray, np.ndarray]:
    """capacity (vehicles an hour) and free travel time (hours) per hour and edge"""
    cap = np.tile(net.cap, (24, 1)).astype(float)
    free = np.tile(net.free_h, (24, 1)).astype(float)
    if weather == 'rain':
        flood = flood_prone(net)
        for h in RAIN_HOURS:
            cap[h] *= RAIN_CAPACITY
            cap[h, flood] = net.cap[flood] * FLOOD_CAPACITY
            free[h, flood] = net.free_h[flood] / FLOOD_SPEED
    return cap, free


class TrafficResult:
    def __init__(self, net: Network, dem: Demand, flow: np.ndarray, cap: np.ndarray | None = None, free: np.ndarray | None = None,
                 weather: str = 'dry'):
        cap = np.tile(net.cap, (24, 1)) if cap is None else cap
        free = np.tile(net.free_h, (24, 1)) if free is None else free
        self.flow = flow.astype(np.float32)                          # (24, E) PCU per hour per directed edge
        vc = flow / cap
        self.vc = vc.astype(np.float32)
        self.edge_hours = (free * (1 + BPR_A * np.minimum(vc, 3) ** BPR_B)).astype(np.float32)
        self.arrivals = dem.arrivals
        self.dem = dem
        self.weather = weather


def assign(net: Network, rows: list[dict], bike: str = 'none', day_type: str = 'weekday', weather: str = 'dry') -> TrafficResult:
    dem = Demand(net, rows, day_type)
    if bike != 'none':
        from . import bikes
        bikes.apply(net, dem, bike)   # some car and moped trips move to cycle paths
    cap, free = conditions(net, weather)
    hours = list(range(24))
    flow = load(net, dem, net.free_h, hours, symmetric=True)
    # route the busiest hours again with the travel times their own traffic (and the rain) causes, and average
    busiest = set(int(x) for x in np.argsort(-(flow / cap).clip(0, 3).sum(axis=1))[:MSA_HOURS])
    if weather == 'rain':
        busiest |= set(RAIN_HOURS) & set(int(h) for h in np.flatnonzero(flow.sum(axis=1) > 0))
    for h in sorted(busiest):
        vc = flow[h] / cap[h]
        if vc.max() < BUSY_VC and weather != 'rain':
            continue
        t = free[h] * (1 + BPR_A * np.minimum(vc, 3) ** BPR_B)
        f2 = load(net, dem, t, [h], symmetric=False)[0]
        flow[h] = 0.5 * flow[h] + 0.5 * f2
    return TrafficResult(net, dem, flow, cap, free, weather)


# ------------------------------------------------------------------ stored results
def hourly_rows(run_id: int, period: str, day_type: str, month: int) -> list[dict]:
    sql = '''SELECT district, hour, car_trips, moped_trips, work, school, "out" FROM hourly_profile
             WHERE run_id = %s AND period = %s AND day_type = %s AND month = %s'''
    return fetch_all(sql, (run_id, period, day_type, month)) or fetch_all(sql, (run_id, period, day_type, 0))


def pack(flow: np.ndarray) -> bytes:
    """whole vehicles per hour as uint16, xz-compressed (~200 kB for a day of the whole network)"""
    return lzma.compress(np.clip(np.round(flow), 0, 65535).astype('<u2').tobytes(), preset=6)


def unpack(blob: bytes, n_edges: int) -> np.ndarray:
    return np.frombuffer(lzma.decompress(blob), '<u2').astype(np.float64).reshape(24, n_edges)


def compute(net: Network, version: str, run_id: int, period: str, day_type: str, bike: str = 'none', month: int = 0,
            weather: str = 'dry', store: bool = True) -> TrafficResult | None:
    """the traffic for one run, year, month, day type, weather and cycle-path level: loaded from traffic_cache when it
    is there (the demand is rebuilt from the hourly results, which is quick), else assigned and stored"""
    rows = hourly_rows(run_id, period, day_type, month)
    if not rows:
        return None
    row = fetch_one('''SELECT flow FROM traffic_cache WHERE run_id = %s AND period = %s AND month = %s AND day_type = %s
                       AND weather = %s AND bike = %s AND data_version = %s''', (run_id, period, month, day_type, weather, bike, version))
    if row:
        dem = Demand(net, rows, day_type)
        if bike != 'none':
            from . import bikes
            bikes.apply(net, dem, bike)
        cap, free = conditions(net, weather)
        return TrafficResult(net, dem, unpack(bytes(row['flow']), len(net.src)), cap, free, weather)
    res = assign(net, rows, bike, day_type, weather)
    if store:
        with pool.connection() as conn:
            conn.execute('''INSERT INTO traffic_cache (run_id, period, month, day_type, weather, bike, data_version, flow)
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                            ON CONFLICT (run_id, period, month, day_type, weather, bike)
                            DO UPDATE SET flow = EXCLUDED.flow, data_version = EXCLUDED.data_version, created_at = now()''',
                         (run_id, period, month, day_type, weather, bike, version, pack(res.flow)))
    return res


def fuel_for(net: Network, version: str, run_id: int, period: str) -> dict:
    """the year's petrol for a run and year, from fuel_cache or computed and stored"""
    row = fetch_one('SELECT data FROM fuel_cache WHERE run_id = %s AND period = %s AND data_version = %s', (run_id, period, version))
    if row:
        return row['data']
    out = fuel_year(net, {d: hourly_rows(run_id, period, d, 0) for d in ('weekday', 'sunday')})
    if out:
        import json as _json
        with pool.connection() as conn:
            conn.execute('''INSERT INTO fuel_cache VALUES (%s, %s, %s, %s)
                            ON CONFLICT (run_id, period) DO UPDATE SET data = EXCLUDED.data, data_version = EXCLUDED.data_version''',
                         (run_id, period, version, _json.dumps(out)))
    return out


# ------------------------------------------------------------------ fuel over a year
CAR_L_PER_KM, MOPED_L_PER_KM, CO2_KG_PER_L = 0.09, 0.025, 2.3   # older petrol cars in town traffic. GUESS
DAYS = {'weekday': 250, 'saturday': 52, 'sunday': 63}            # Sundays and public holidays together


def day_km(net: Network, dem: Demand) -> tuple[float, float]:
    """car and moped kilometres households drive in a day (each trip on its quickest route)"""
    from .bikes import pair_routes
    km, _ = pair_routes(net, dem, np.zeros(len(net.src)))
    car = float(((dem.car_to + dem.car_back).sum(axis=0) * km).sum())
    mop = float(((dem.mop_to + dem.mop_back).sum(axis=0) * km).sum())
    return car, mop


def fuel_year(net: Network, rows_by_day: dict[str, list[dict]]) -> dict:
    """household car and moped kilometres and petrol in a year: weekdays, Saturdays (between a weekday and a Sunday)
    and Sundays, with and without the long trips"""
    out = {}
    for long_trips in (False, True):
        km = {d: day_km(net, Demand(net, rows, d, long_trips)) for d, rows in rows_by_day.items() if rows}
        if 'weekday' not in km:
            return {}
        km.setdefault('sunday', km['weekday'])
        km['saturday'] = tuple((a + b) / 2 for a, b in zip(km['weekday'], km['sunday']))
        car = sum(km[d][0] * n for d, n in DAYS.items()); mop = sum(km[d][1] * n for d, n in DAYS.items())
        litres = car * CAR_L_PER_KM + mop * MOPED_L_PER_KM
        out['with_long' if long_trips else 'short_only'] = {
            'car_km_weekday': round(km['weekday'][0]), 'car_km_sunday': round(km['sunday'][0]),
            'car_km_year_mn': round(car / 1e6), 'moped_km_year_mn': round(mop / 1e6),
            'petrol_ml_year': round(litres / 1e6), 'co2_kt_year': round(litres * CO2_KG_PER_L / 1e6)}
    out['petrol_ml_year'] = out['with_long']['petrol_ml_year']
    out['long_share_pct'] = round(100 * (1 - out['short_only']['petrol_ml_year'] / max(1, out['petrol_ml_year'])))
    out['compare'] = {'household_survey_ml': 237, 'eia_petrol_all_uses_ml': 262}
    return out


# ------------------------------------------------------------------ cache per run / year / day type
class TrafficModel:
    def __init__(self) -> None:
        self._net: Network | None = None
        self._version: str | None = None
        self._lock = threading.Lock()
        self._results: OrderedDict = OrderedDict()
        self._key_locks: dict = {}

    def ensure(self, version: str) -> None:
        with self._lock:
            if version != self._version:
                self._net, self._version, self._results = None, version, OrderedDict()

    def fuel(self, run_id: int, period: str, month: int = 0) -> dict:
        key = ('fuel', run_id, period, month)
        with self._lock:
            if key in self._results:
                return self._results[key]
        out = fuel_for(self.net(), self._version or '', run_id, period)
        with self._lock:
            self._results[key] = out
        return out

    def ready(self) -> bool:
        return self._net is not None

    def net(self) -> Network:
        with self._lock:
            if self._net is None:
                self._net = build_network()
            return self._net

    def result(self, run_id: int, period: str, day_type: str, bike: str = 'none', month: int = 0, weather: str = 'dry') -> TrafficResult | None:
        """from memory, else from the database (precomputed), else computed now and stored"""
        key = (run_id, period, day_type, bike, month, weather)
        with self._lock:
            if key in self._results:
                self._results.move_to_end(key)
                return self._results[key]
            kl = self._key_locks.setdefault(key, threading.Lock())
        with kl:   # one computation per key; others wait for it
            with self._lock:
                if key in self._results:
                    return self._results[key]
            res = compute(self.net(), self._version or '', run_id, period, day_type, bike, month, weather)
            if res is None:
                return None
            with self._lock:
                self._results[key] = res
                while len(self._results) > 12:
                    self._results.popitem(last=False)
            return res

    def summary(self, res: TrafficResult, hour: int) -> dict:
        net = self.net()
        vc, flow = res.vc[hour], res.flow[hour]
        # per road segment: the busier direction's v/c, vehicles both ways
        rev = net.reverse
        both_vc = np.maximum(vc, vc[rev]); both_flow = flow + flow[rev]
        first = np.arange(len(vc)) < rev     # each segment once
        sel = np.flatnonzero(first & (both_flow >= 1))
        day = self.daily(res)
        roads = [[int(net.road_id[e]), round(float(both_vc[e]), 2), int(round(both_flow[e])), int(round(day.get(int(net.road_id[e]), (0, 0))[0]))] for e in sel]
        hours = []
        for h in range(24):
            v = np.maximum(res.vc[h], res.vc[h][rev])
            delay = float((res.flow[h] * (res.edge_hours[h] - net.free_h)).sum())
            hours.append({'hour': h, 'jam_km': round(float(net.length_km[first & (v >= JAM_VC)].sum()), 1),
                          'busy_km': round(float(net.length_km[first & (v >= BUSY_VC) & (v < JAM_VC)].sum()), 1),
                          'delay_hours': round(delay)})
        # worst roads by name this hour: longest stretch in a jam, then highest v/c
        by_name: dict[str, dict] = {}
        for e in np.flatnonzero(first & (both_vc >= BUSY_VC)):
            nm = net.name[e] or f'({net.cls[e]})'
            d = by_name.setdefault(nm, {'name': nm, 'class': net.cls[e], 'jam_km': 0.0, 'max_vc': 0.0, 'vehicles': 0,
                                        'lon': float(net.coords[e][0][0]), 'lat': float(net.coords[e][0][1])})
            if both_vc[e] >= JAM_VC:
                d['jam_km'] += float(net.length_km[e])
            if both_vc[e] > d['max_vc']:
                d['max_vc'] = float(both_vc[e]); d['vehicles'] = int(both_flow[e])
                d['lon'], d['lat'] = float(net.coords[e][len(net.coords[e]) // 2][0]), float(net.coords[e][len(net.coords[e]) // 2][1])
        top = sorted(by_name.values(), key=lambda d: (-d['jam_km'], -d['max_vc']))[:12]
        for d in top:
            d['jam_km'] = round(d['jam_km'], 2); d['max_vc'] = round(d['max_vc'], 2)
        # people at each destination this hour, and vehicles arriving there per day
        people = self.people(res, hour)
        dests = [[int(net.dest_id[i]), int(round(people[i])), int(round(res.arrivals[i]))]
                 for i in np.flatnonzero((people >= 1) | (res.arrivals >= 1)) if net.dest_id[i] > 0]
        weather = {'kind': res.weather, 'raining': res.weather == 'rain' and hour in RAIN_HOURS, 'rain_hours': list(RAIN_HOURS),
                   'heavy_rain_days_by_month': HEAVY_RAIN_DAYS,
                   'flooded_km': round(float(net.length_km[flood_prone(net) & first].sum()), 1) if res.weather == 'rain' else 0}
        return {'hour': hour, 'weather': weather, 'roads': roads, 'hours': hours, 'top': top, 'destinations': dests,
                'jam_km': hours[hour]['jam_km'], 'busy_km': hours[hour]['busy_km'], 'delay_hours': hours[hour]['delay_hours']}

    def daily(self, res: TrafficResult) -> dict[int, tuple[float, float]]:
        """per road: vehicles a day both ways (car equivalents) and the highest v/c of the day"""
        if getattr(res, '_daily', None) is None:
            net = self.net()
            day = res.flow.sum(axis=0)
            both = day + day[net.reverse]
            vc = np.maximum(res.vc, res.vc[:, net.reverse]).max(axis=0)
            first = np.flatnonzero(np.arange(len(day)) < net.reverse)
            res._daily = {int(net.road_id[e]): (float(both[e]), float(vc[e])) for e in first}
        return res._daily

    def people(self, res: TrafficResult, hour: int) -> np.ndarray:
        """people at each destination this hour: the district's workers, pupils and people out, shared over its
        households by their destinations"""
        net, dem = self.net(), res.dem
        hd, D = dem.hd, dem.act['work'].shape[0]
        out = np.zeros(len(net.dest_kind))
        for p, act_key, w, f in (('work', 'work', (net.hh_sector != 9).astype(float), 1.0),
                                 ('school', 'school', np.maximum(net.hh_size - 2, 0).astype(float), 1.0),
                                 ('shop', 'out', net.hh_size.astype(float), OUT_SPLIT['shop']),
                                 ('health', 'out', net.hh_size.astype(float), OUT_SPLIT['health']),
                                 ('gov', 'out', net.hh_size.astype(float), OUT_SPLIT['gov'])):
            dest = net.hh_dest[p]
            w = w * (dest >= 0)
            s = np.bincount(hd, weights=w, minlength=D)
            share = np.where(s[hd] > 0, w / np.maximum(s[hd], 1e-9), 0) * dem.act[act_key][hd, hour] * f
            out += np.bincount(np.maximum(dest, 0), weights=share, minlength=len(out))
        return out


model = TrafficModel()
