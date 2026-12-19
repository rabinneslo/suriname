"""Car trips to draw on the map: a sample of this hour's trips by households that own a car, each from its home to its
own destination for the purpose (work, school, shop, clinic, government office) or back home, over the quickest route
at this hour's speeds, so cars crawl where the traffic model has a jam.

The trips come from the same demand the traffic model loads onto the roads (traffic.py); one drawn car stands for
`per_dot` trips.
"""
from __future__ import annotations
import numpy as np
from scipy.sparse.csgraph import dijkstra

from .network import Network, km_between
from .traffic import TrafficResult, graph

LAST_HOP_KMH = 15      # from the road to the door: parking lot, yard, side street


def thin(coords: list, times: list, min_km: float = 0.04) -> tuple[list, list]:
    """drop points closer than min_km to the last kept one (keeps the payload small; the ends stay)"""
    if len(coords) <= 2:
        return coords, times
    keep_c, keep_t = [coords[0]], [times[0]]
    for c, t in zip(coords[1:-1], times[1:-1]):
        if km_between(keep_c[-1], c) >= min_km:
            keep_c.append(c); keep_t.append(t)
    keep_c.append(coords[-1]); keep_t.append(times[-1])
    return keep_c, keep_t


def plan(net: Network, res: TrafficResult, hour: int, limit: int = 400, seed: int = 1,
         bbox: tuple[float, float, float, float] | None = None) -> dict:
    dem = res.dem
    rng = np.random.default_rng(seed * 100 + hour)
    rows, purpose, back, weight = [], [], [], []
    inside = np.ones(len(net.hh_id), bool)
    if bbox:
        w, s, e, n = bbox
        inside = (net.hh_xy[:, 0] >= w) & (net.hh_xy[:, 0] <= e) & (net.hh_xy[:, 1] >= s) & (net.hh_xy[:, 1] <= n)
    for p, (sel, wc, _wm) in dem.hh_w.items():
        keep = inside[sel] & (wc > 0)
        sel, wc = sel[keep], wc[keep]
        d = dem.hd[sel]
        for is_back, key in ((False, 'to'), (True, 'back')):
            wt = dem.share[(p, key)][d, hour] * dem.T[d, hour] * wc
            nz = wt > 0
            rows.append(sel[nz]); weight.append(wt[nz]); purpose += [p] * int(nz.sum()); back.append(np.full(int(nz.sum()), is_back))
    if not rows or not sum(len(r) for r in rows):
        return {'trips': [], 'per_dot': 1, 'total_trips': 0}
    rows = np.concatenate(rows); weight = np.concatenate(weight); back = np.concatenate(back); purpose = np.array(purpose)
    if dem.health:   # cycle paths: some of these trips are now made by bike
        weight = weight * (1 - dem.health['car_trips_to_bike'] / max(1, dem.health['car_trips_today']))
    total = float(weight.sum())
    n_dots = int(min(limit, max(1, round(total))))
    picks = rng.choice(len(rows), size=n_dots, p=weight / total)

    # quickest routes at this hour's speeds: trees into each destination (outbound) and out of it (home again)
    t = res.edge_hours[hour].astype(np.float64)
    hh, purp, bk = rows[picks], purpose[picks], back[picks]
    dest = np.array([net.hh_dest[p][h] for p, h in zip(purp, hh)])
    root = dem.roots[dem.root_of_dest[dest]]
    uroots, ridx = np.unique(root, return_inverse=True)
    pred_in = dijkstra(graph(net, t, transpose=True), directed=True, indices=uroots, return_predecessors=True)[1] if (~bk).any() else None
    pred_out = dijkstra(graph(net, t, transpose=False), directed=True, indices=uroots, return_predecessors=True)[1] if bk.any() else None

    trips = []
    for i in range(n_dots):
        h, j, home_back = int(hh[i]), int(ridx[i]), bool(bk[i])
        start = int(net.hh_node[h])
        pred = (pred_out if home_back else pred_in)[j]
        nodes = [start]
        for _ in range(100_000):
            p = int(pred[nodes[-1]])
            if p < 0:
                break
            nodes.append(p)
        if nodes[-1] != uroots[j]:
            continue                       # not reachable at all
        if home_back:
            nodes = nodes[::-1]            # out-tree path read from the home back to the root: turn it round
        home = [round(float(net.hh_xy[h, 0]), 5), round(float(net.hh_xy[h, 1]), 5)]
        door = [round(float(net.dest_xy[dest[i], 0]), 5), round(float(net.dest_xy[dest[i], 1]), 5)]
        coords: list[list[float]] = [door if home_back else home]
        times = [0.0]
        tt = 0.0
        a = nodes[0]
        first = net.node_xy[a].tolist()
        tt += km_between(coords[0], first) / LAST_HOP_KMH
        coords.append([round(first[0], 5), round(first[1], 5)]); times.append(round(tt * 60, 2))
        for a, b in zip(nodes[:-1], nodes[1:]):
            e = net.edge_between(a, b)
            if e < 0:
                continue
            seg, hours, length = net.coords[e], float(t[e]), float(net.length_km[e])
            for k in range(1, len(seg)):
                tt += hours * km_between(seg[k - 1], seg[k]) / length
                coords.append([round(seg[k][0], 5), round(seg[k][1], 5)]); times.append(round(tt * 60, 2))
        last = coords[-1]
        end = home if home_back else door
        tt += km_between(last, end) / LAST_HOP_KMH
        coords.append(end); times.append(round(tt * 60, 2))
        coords, times = thin(coords, times)
        d = int(dest[i])
        trips.append({'hh_id': int(net.hh_id[h]), 'to_home': home_back, 'purpose': str(purp[i]),
                      'dest': {'kind': str(net.dest_kind[d]), 'name': net.dest_name[d], 'id': int(net.dest_id[d])},
                      'depart_min': round(float(rng.random() * 60), 1), 'coords': coords, 'min': times})
    return {'trips': trips, 'per_dot': round(total / n_dots, 2), 'total_trips': round(total)}
