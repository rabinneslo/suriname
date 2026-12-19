"""Compute the traffic of every finished run ahead of time, so the app never waits for it.

Runs as its own service (docker compose: `traffic`): every 30 seconds it looks for finished runs whose traffic is not in
traffic_cache yet and computes it on several processes, newest run first:
1. the whole-year average day (month 0), weekday and Sunday, for every year, and the year's petrol (fuel_cache)
2. then every month (1-12), weekday and Sunday, dry and on a heavy-rain day (the timeline puts rain days on dates)
Cycle paths are computed when someone first asks for them (then stored too).
"""
from __future__ import annotations
import multiprocessing as mp
import os
import time
from concurrent.futures import ProcessPoolExecutor

from .db import fetch_all, fetch_one, pool

WORKERS = int(os.environ.get('TRAFFIC_WORKERS', '4'))
_net = None
_version = None


def version() -> str:
    row = fetch_one("""SELECT coalesce((SELECT value FROM app_meta WHERE key = 'data_version'),
                                       (SELECT value FROM app_meta WHERE key = 'seeded'), '0') AS v""")
    return row['v']


def _init() -> None:
    pool.open(wait=True)


def job(key: tuple) -> tuple:
    """one (run, period, month, day type) in a worker process; the road network is built once per process"""
    global _net, _version
    from .network import build_network
    from .traffic import compute, fuel_for
    v = version()
    if _net is None or v != _version:
        _net, _version = build_network(), v
    run_id, period, month, day_type, weather = key
    t0 = time.time()
    if day_type == 'fuel':
        fuel_for(_net, v, run_id, period)
    else:
        compute(_net, v, run_id, period, day_type, 'none', month, weather)
    return key, round(time.time() - t0, 1)


def missing() -> list[tuple]:
    v = version()
    have = {(r['run_id'], r['period'], r['month'], r['day_type'], r['weather']) for r in fetch_all(
        "SELECT run_id, period, month, day_type, weather FROM traffic_cache WHERE bike = 'none' AND data_version = %s", (v,))}
    fuel = {(r['run_id'], r['period']) for r in fetch_all('SELECT run_id, period FROM fuel_cache WHERE data_version = %s', (v,))}
    rows = fetch_all("""SELECT DISTINCT h.run_id, h.period, h.month, h.day_type FROM hourly_profile h JOIN runs r ON r.id = h.run_id
                        WHERE r.status = 'done' AND h.day_type IN ('weekday', 'sunday')""")
    todo = [(r['run_id'], r['period'], r['month'], r['day_type'], w) for r in rows for w in ('dry', 'rain')
            if (r['month'] or w == 'dry') and (r['run_id'], r['period'], r['month'], r['day_type'], w) not in have]
    todo += [(r, p, 0, 'fuel', 'dry') for r, p in {(x['run_id'], x['period']) for x in rows} if (r, p) not in fuel]
    # newest run first; within a run the year averages (month 0) and petrol, then the months dry, then the rain days
    return sorted(todo, key=lambda k: (-k[0], k[2] != 0, k[3] != 'fuel', k[4] != 'dry', k[2], k[1], k[3]))


def main() -> None:
    _init()
    print(f'[traffic] precomputing with {WORKERS} processes', flush=True)
    with ProcessPoolExecutor(WORKERS, mp_context=mp.get_context('spawn'), initializer=_init) as ex:
        while True:
            try:
                todo = missing()
            except Exception as e:   # database restarting
                print('[traffic] waiting for the database:', e, flush=True)
                time.sleep(10)
                continue
            if not todo:
                time.sleep(30)
                continue
            batch = todo[:WORKERS * 4]
            for key, secs in ex.map(job, batch):
                print(f'[traffic] {key} {secs}s', flush=True)


if __name__ == '__main__':
    main()
