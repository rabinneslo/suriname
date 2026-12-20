"""HTTP API for the Suriname simulation: runs, results per period, map layers and live updates (SSE)."""
from contextlib import asynccontextmanager
import json

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import StreamingResponse, Response
from pydantic import BaseModel, Field

from .db import pool, fetch_all, fetch_one
from .events import broadcaster
from . import trips as trip_planner
from . import cars as car_plans
from . import arrow
import numpy as np
from .traffic import WEATHER, model as traffic_model
from .bikes import LABELS as BIKE_LABELS
from . import gold
from .validation import SCENARIOS, HOURS, DAY_TYPES, valid_period, valid_years

MONTH = Query(0, ge=0, le=12, description='0 = the whole year, 1-12 = that month')
PERIOD_ORDER = "CASE WHEN period = 'Baseline' THEN '0' ELSE period END"


@asynccontextmanager
async def lifespan(app: FastAPI):
    # requests that wait for a traffic computation hold a worker thread; with the default 40 a played day could take
    # them all and keep the map's other requests waiting
    import anyio
    anyio.to_thread.current_default_thread_limiter().total_tokens = 200
    pool.open(wait=False)
    broadcaster.start()
    yield
    await broadcaster.stop()
    pool.close()


app = FastAPI(title='Suriname simulation API', version='0.1.0', lifespan=lifespan)


@app.get('/api/health')
def health():
    row = fetch_one("""SELECT (SELECT value FROM app_meta WHERE key = 'seeded') AS seeded,
                              (SELECT value FROM app_meta WHERE key = 'data_version') AS data_version,
                              (SELECT count(*) FROM runs) AS runs""")
    # data_version changes whenever map data is (re)loaded; the app puts it in tile URLs so browsers fetch fresh tiles
    return {'ok': True, 'seeded': bool(row and row['seeded']), 'runs': row['runs'] if row else 0,
            'data_version': (row and (row['data_version'] or row['seeded'])) or '0'}


# ------------------------------------------------------------------ runs
class RunRequest(BaseModel):
    scenario: str
    hours: str = 'sample'
    years: str = '2027-2035'
    seed: int = Field(1, ge=0, le=1_000_000)


RUN_COLS = "id, scenario, label, hours, years, seed, status, progress, message, created_at, started_at, finished_at"


@app.get('/api/runs')
def list_runs():
    return fetch_all(f'SELECT {RUN_COLS} FROM runs ORDER BY id DESC LIMIT 200')


@app.get('/api/runs/{run_id}')
def get_run(run_id: int):
    r = fetch_one(f'SELECT {RUN_COLS} FROM runs WHERE id = %s', (run_id,))
    if not r:
        raise HTTPException(404, 'run not found')
    r['periods'] = periods(run_id)
    return r


@app.post('/api/runs', status_code=201)
def create_run(req: RunRequest):
    if req.scenario not in SCENARIOS:
        raise HTTPException(422, f'scenario must be one of {sorted(SCENARIOS)}')
    if req.hours not in HOURS:
        raise HTTPException(422, f'hours must be one of {HOURS}')
    if not valid_years(req.years):
        raise HTTPException(422, 'years must look like 2027-2035 (within 2027-2035)')
    with pool.connection() as conn:
        r = conn.execute(f'INSERT INTO runs (scenario, label, hours, years, seed) VALUES (%s, %s, %s, %s, %s) RETURNING {RUN_COLS}',
                         (req.scenario, SCENARIOS[req.scenario], req.hours, req.years, req.seed)).fetchone()
        conn.execute("SELECT pg_notify('run_queued', %s)", (json.dumps({'run_id': r['id']}),))
        conn.execute("SELECT pg_notify('sim_events', %s)", (json.dumps({'run_id': r['id'], 'kind': 'status', 'status': 'queued'}),))
    return r


@app.get('/api/scenarios')
def scenarios():
    """Per scenario the newest run that has results (or is producing them)."""
    rows = fetch_all(f"""SELECT DISTINCT ON (scenario) {RUN_COLS} FROM runs
                         WHERE status IN ('done', 'running') AND EXISTS (SELECT 1 FROM area_results a WHERE a.run_id = runs.id)
                         ORDER BY scenario, (status = 'done') DESC,
                                  (SELECT count(DISTINCT period) FROM area_results a WHERE a.run_id = runs.id) DESC, id DESC""")
    order = list(SCENARIOS)
    return sorted(rows, key=lambda r: order.index(r['scenario']) if r['scenario'] in order else 99)


def periods(run_id: int) -> list[str]:
    found = {r['period'] for r in fetch_all('SELECT DISTINCT period FROM area_results WHERE run_id = %s', (run_id,))}
    return sorted(found, key=lambda p: (p != 'Baseline', p))


@app.get('/api/runs/{run_id}/periods')
def run_periods(run_id: int):
    return periods(run_id)


def check_period(period: str) -> None:
    if not valid_period(period):
        raise HTTPException(422, 'period must be Baseline or a year 2027-2035')


@app.get('/api/runs/{run_id}/areas')
def areas(run_id: int, period: str = 'Baseline'):
    check_period(period)
    return fetch_all('SELECT * FROM area_results WHERE run_id = %s AND period = %s ORDER BY level, area_id', (run_id, period))


@app.get('/api/runs/{run_id}/sectors')
def sectors(run_id: int, period: str = 'Baseline', area_id: str = 'Suriname'):
    check_period(period)
    return fetch_all('SELECT sector_group, households FROM sector_results WHERE run_id = %s AND period = %s AND area_id = %s',
                     (run_id, period, area_id))


@app.get('/api/runs/{run_id}/income-bins')
def income_bins(run_id: int, period: str = 'Baseline', area_id: str = 'Suriname'):
    check_period(period)
    return fetch_all('SELECT bin_from, households, poor_households FROM income_bins WHERE run_id = %s AND period = %s AND area_id = %s ORDER BY bin_from',
                     (run_id, period, area_id))


@app.get('/api/runs/{run_id}/hourly')
def hourly(run_id: int, period: str = 'Baseline', day_type: str = 'weekday', month: int = MONTH):
    """Average weekday or Sunday per district and hour: for the whole year (month 0) or one month (1-12; runs from
    before monthly results fall back to the whole year)."""
    check_period(period)
    if day_type not in DAY_TYPES:
        raise HTTPException(422, f'day_type must be one of {DAY_TYPES}')
    return hourly_rows(run_id, period, day_type, month, '*')


@app.get('/api/runs/{run_id}/day')
def day(run_id: int, date: str = Query(..., pattern=r'^20\d\d-\d\d-\d\d$')):
    """One real date, hour by hour per district. A date the run simulated comes as it was; otherwise the simulated
    day of the same month and kind (weekday, Saturday, Sunday or holiday) stands in, and without day results the
    month's average weekday or Sunday. `source` says which."""
    import datetime as dt
    try:
        d = dt.date.fromisoformat(date)
    except ValueError:
        raise HTTPException(422, 'date must be YYYY-MM-DD')
    kind = calendar_day_type(d)
    period = 'Baseline' if d.year == 2026 else str(d.year)
    cols = '''district, hour, day_type, electricity_mwh, solar_mwh, grid_mwh, battery_mwh, home_asleep, home_awake, travel,
              work, school, "out", away_gold_camp, car_trips, moped_trips, bus_passenger_trips'''
    rows = fetch_all(f'SELECT {cols} FROM hourly_day WHERE run_id = %s AND date = %s ORDER BY district, hour', (run_id, d))
    if rows:
        return {'date': date, 'day_type': kind, 'period': period, 'source': 'simulated', 'simulated_date': date, 'rows': rows}
    alt = fetch_one('''SELECT date FROM hourly_day WHERE run_id = %s AND date >= %s AND date < %s AND day_type = %s
                       ORDER BY abs(date - %s) LIMIT 1''',
                    (run_id, d.replace(day=1), (d.replace(day=28) + dt.timedelta(days=4)).replace(day=1), kind, d))
    if alt:
        rows = fetch_all(f'SELECT {cols} FROM hourly_day WHERE run_id = %s AND date = %s ORDER BY district, hour', (run_id, alt['date']))
        return {'date': date, 'day_type': kind, 'period': period, 'source': 'same kind of day this month',
                'simulated_date': alt['date'].isoformat(), 'rows': rows}
    if not valid_period(period):
        raise HTTPException(404, 'no results for that year')
    rows = hourly_rows(run_id, period, 'weekday' if kind in ('weekday', 'saturday') else 'sunday', d.month, '*')
    if not rows:
        raise HTTPException(404, 'this run has no hourly results for that date')
    return {'date': date, 'day_type': kind, 'period': period, 'source': 'average day of the month', 'simulated_date': None, 'rows': rows}


def easter(y: int):
    import datetime as dt
    a = y % 19; b, c = divmod(y, 100); d, e = divmod(b, 4); g = (8 * b + 13) // 25
    h = (19 * a + b - d - g + 15) % 30; j, k = divmod(c, 4); m = (a + 11 * h) // 319
    r = (2 * e + 2 * j - k - h + m + 32) % 7; n = (h - m + r + 90) // 25; p = (h - m + r + n + 19) % 32
    return dt.date(y, n, p)


def calendar_day_type(d) -> str:
    """the same rule as sim.py: public holidays (fixed dates and around Easter) count as Sundays"""
    import datetime as dt
    e = easter(d.year)
    hol = {dt.date(d.year, m_, dd) for m_, dd in ((1, 1), (2, 25), (5, 1), (7, 1), (8, 9), (10, 10), (11, 25), (12, 25), (12, 26))}
    hol |= {e - dt.timedelta(2), e + dt.timedelta(1)}
    if d.weekday() == 6 or d in hol:
        return 'sunday'
    return 'saturday' if d.weekday() == 5 else 'weekday'


def hourly_rows(run_id: int, period: str, day_type: str, month: int, cols: str) -> list[dict]:
    sql = f'SELECT {cols} FROM hourly_profile WHERE run_id = %s AND period = %s AND day_type = %s AND month = %s ORDER BY district, hour'
    rows = fetch_all(sql, (run_id, period, day_type, month))
    return rows if rows or month == 0 else fetch_all(sql, (run_id, period, day_type, 0))


@app.get('/api/runs/{run_id}/national')
def national(run_id: int):
    return [r['data'] for r in fetch_all('SELECT data FROM national_results WHERE run_id = %s ORDER BY year', (run_id,))]


@app.get('/api/national-trend')
def national_trend(runs: str = Query('', description='comma-separated run ids')):
    """The yearly national results of several runs (for the dashboard): one row per run and year, the figures in `data`."""
    ids = [int(x) for x in runs.split(',') if x.strip().isdigit()][:10]
    if not ids:
        return []
    return fetch_all('''SELECT n.run_id, r.scenario, r.label, n.year, n.data FROM national_results n JOIN runs r ON r.id = n.run_id
                        WHERE n.run_id = ANY(%s) ORDER BY n.run_id, n.year''', (ids,))


@app.get('/api/trend')
def trend(area_id: str = 'Suriname', runs: str = Query('', description='comma-separated run ids')):
    ids = [int(x) for x in runs.split(',') if x.strip().isdigit()][:10]
    if not ids:
        return []
    return fetch_all(f'''SELECT r.scenario, r.label, a.* FROM area_results a JOIN runs r ON r.id = a.run_id
                         WHERE a.run_id = ANY(%s) AND a.area_id = %s ORDER BY a.run_id, {PERIOD_ORDER}''', (ids, area_id))


# ------------------------------------------------------------------ gold mining and mercury scenario
_gold_mines: dict[str, int] | None = None


def gold_mines_per_resort() -> dict[str, int]:
    """gold mines (OpenStreetMap) inside each resort; static, so counted once"""
    global _gold_mines
    if not _gold_mines:
        rows = fetch_all("""SELECT r.area_id, count(d.id)::int AS n FROM resorts r
                            LEFT JOIN destinations d ON d.kind = 'mine' AND d.sub = 'gold' AND ST_Contains(r.geom, d.geom)
                            GROUP BY r.area_id""")
        _gold_mines = {r['area_id']: r['n'] for r in rows}
    return _gold_mines


@app.get('/api/runs/{run_id}/gold')
def gold_scenario(run_id: int, policy: str = 'none', period: str = 'Baseline'):
    """Small-scale gold and mercury per year of the run, for one policy and for today (no policy): workforce, gold,
    mercury, forest, health (interior villages that eat river fish) and the government budget (royalties, health care,
    policy cost). `resorts`: people with high mercury per resort in `period`, for the map. Assumptions in api/app/gold.py."""
    if policy not in gold.POLICIES:
        raise HTTPException(422, f'policy must be one of {sorted(gold.POLICIES)}')
    check_period(period)
    nat = fetch_all('SELECT year, data FROM national_results WHERE run_id = %s ORDER BY year', (run_id,))
    if not nat:
        raise HTTPException(404, 'run has no yearly results yet')
    activity = {r['year']: float(r['data'].get('small_scale_gold_activity_idx') or 100) for r in nat}
    census = {r['year']: int(r['data'].get('small_scale_gold_workers') or 0) for r in nat}
    mines = gold_mines_per_resort()
    res = fetch_all("""SELECT period, area_id, district, persons FROM area_results WHERE run_id = %s AND level = 'resort'""", (run_id,))
    by_year: dict[int, list[dict]] = {}
    for r in res:
        y = 2026 if r['period'] == 'Baseline' else int(r['period'])
        by_year.setdefault(y, []).append({**r, 'persons': r['persons'] or 0, 'gold_mines': mines.get(r['area_id'], 0)})
    exposed = {y: gold.exposed_people(rs) for y, rs in by_year.items()}
    rows = gold.project(activity, census, exposed, policy)
    today = rows if policy == 'none' else gold.project(activity, census, exposed, 'none')
    y = 2026 if period == 'Baseline' else int(period)
    now = next((r for r in rows if r['year'] == y), rows[-1])
    p = gold.POLICIES[policy]
    return {'policy': policy, 'label': p.label, 'note': p.note,
            'policies': [{'key': k, 'label': v.label} for k, v in gold.POLICIES.items()],
            'year': now['year'], 'now': now, 'years': rows, 'today': today, 'difference': gold.compare(rows, today),
            'royalties_all_2026_srd_bn': gold.ROYALTIES_ALL_2026 / 1e9,
            'resorts': gold.resort_exposure(by_year.get(now['year'], []), now['high_mercury_pct']),
            'assumptions': gold.assumptions()}


# ------------------------------------------------------------------ map layers (small; households and roads come as vector tiles)
def feature_collection(sql: str) -> Response:
    row = fetch_one(f"""SELECT json_build_object('type', 'FeatureCollection', 'features', coalesce(json_agg(f), '[]'::json)) AS fc
                        FROM ({sql}) f""")
    return Response(json.dumps(row['fc']), media_type='application/geo+json', headers={'Cache-Control': 'public, max-age=3600'})


@app.get('/api/geo/resorts')
def geo_resorts():
    return feature_collection("""SELECT 'Feature' AS type, area_id AS id,
        json_build_object('area_id', area_id, 'district', district, 'name', name, 'has_households', has_households) AS properties,
        ST_AsGeoJSON(ST_SimplifyPreserveTopology(geom, 0.0003), 5)::json AS geometry FROM resorts""")


@app.get('/api/geo/districts')
def geo_districts():
    return feature_collection("""SELECT 'Feature' AS type, json_build_object('district', name) AS properties,
        ST_AsGeoJSON(ST_SimplifyPreserveTopology(geom, 0.0008), 5)::json AS geometry FROM districts""")


@app.get('/api/geo/disputed')
def geo_disputed():
    return feature_collection("""SELECT 'Feature' AS type, json_build_object('name', name, 'note', note) AS properties,
        ST_AsGeoJSON(geom, 5)::json AS geometry FROM disputed""")


@app.get('/api/geo/traffic')
def geo_traffic(run_id: int | None = None, period: str = 'Baseline', day_type: str = 'weekday', month: int = MONTH, weather: str = 'dry'):
    """All roads with vehicles (and mopeds) per day, for the moving-traffic layer. With run_id: from the household
    traffic model of that run, year and day (the same trips as the jams); without: the first traffic model's volumes."""
    if run_id is None:
        return feature_collection("""SELECT 'Feature' AS type,
            json_build_object('id', id, 'class', class, 'daily_vehicles', round(daily_vehicles), 'daily_mopeds', round(coalesce(daily_mopeds, 0)), 'congestion', congestion) AS properties,
            ST_AsGeoJSON(ST_SimplifyPreserveTopology(geom, 0.0001), 5)::json AS geometry
            FROM roads WHERE daily_vehicles > 0""")
    check_day(period, day_type)
    day = traffic_model.daily(traffic_result(run_id, period, day_type, 'none', month, weather))
    rows = fetch_all("""SELECT id, class, daily_vehicles, daily_mopeds, ST_AsGeoJSON(ST_SimplifyPreserveTopology(geom, 0.0001), 5) AS g FROM roads""")
    feats = []
    for r in rows:
        veh, vc = day.get(r['id'], (0.0, 0.0))
        if veh < 1:
            continue
        # moped share of the road from the first model (it knew which roads mopeds favour), 15% where it had none
        mop_share = (r['daily_mopeds'] or 0) / r['daily_vehicles'] if r['daily_vehicles'] else 0.15
        feats.append({'type': 'Feature', 'properties': {
            'id': r['id'], 'class': r['class'], 'daily_vehicles': round(veh), 'daily_mopeds': round(veh * mop_share),
            'congestion': 'free' if vc < 0.6 else 'near capacity' if vc < 0.85 else 'busy' if vc < 1 else 'over capacity'},
            'geometry': json.loads(r['g'])})
    return Response(json.dumps({'type': 'FeatureCollection', 'features': feats}), media_type='application/geo+json')


@app.get('/api/geo/destinations')
def geo_destinations():
    """Schools, hospitals and clinics, government buildings, offices, shops, ports and mines (OpenStreetMap)."""
    return feature_collection("""SELECT 'Feature' AS type, id,
        json_build_object('id', id, 'kind', kind, 'sub', sub, 'name', name, 'm2', round(m2)) AS properties,
        ST_AsGeoJSON(geom, 6)::json AS geometry FROM destinations""")


def check_day(period: str, day_type: str) -> None:
    check_period(period)
    if day_type not in DAY_TYPES:
        raise HTTPException(422, f'day_type must be one of {DAY_TYPES}')


def traffic_result(run_id: int, period: str, day_type: str, bike: str = 'none', month: int = 0, weather: str = 'dry'):
    if weather not in WEATHER:
        raise HTTPException(422, f'weather must be one of {WEATHER}')
    if bike not in BIKE_LABELS:
        raise HTTPException(422, f'bike must be one of {sorted(BIKE_LABELS)}')
    traffic_model.ensure(health()['data_version'])
    res = traffic_model.result(run_id, period, day_type, bike, month, weather)
    if res is None:
        raise HTTPException(404, 'this run has no hourly results for that year and day type')
    return res


@app.get('/api/runs/{run_id}/traffic')
def traffic(run_id: int, period: str = 'Baseline', day_type: str = 'weekday', hour: int = Query(7, ge=0, le=23),
            bike: str = 'none', month: int = MONTH, weather: str = 'dry', format: str = 'json'):
    """Every household's car and moped trips this hour on the road network: vehicles and v/c per road
    (roads: [road id, v/c, vehicles per hour]), jams by hour, the worst roads, and people at each destination
    (destinations: [id, people there this hour, vehicles arriving per day]). The first call for a year takes ~10 s.
    bike=main|all: with cycle paths (some car and moped trips move to bikes); adds `today` (the hours without them)
    and `bike` (trips that switch, new cyclists, health and fuel)."""
    check_day(period, day_type)
    out = traffic_model.summary(traffic_result(run_id, period, day_type, bike, month, weather), hour)
    out = dict(out)
    if bike != 'none':
        today = traffic_model.summary(traffic_result(run_id, period, day_type, 'none', month, weather), hour)
        res = traffic_result(run_id, period, day_type, bike, month, weather)
        out['today'] = {k: today[k] for k in ('hours', 'jam_km', 'busy_km', 'delay_hours')}
        out['bike'] = res.dem.health
    if weather != 'dry':   # the same day without the rain, to compare
        dry = traffic_model.summary(traffic_result(run_id, period, day_type, bike, month, 'dry'), hour)
        out['dry'] = {k: dry[k] for k in ('hours', 'jam_km', 'busy_km', 'delay_hours')}
    return arrow.traffic(out) if format == 'arrow' else out


@app.get('/api/runs/{run_id}/fuel')
def fuel(run_id: int, period: str = 'Baseline'):
    """Household car and moped kilometres and petrol in a year (weekdays, Saturdays, Sundays; short and long trips),
    next to the survey's 237 and EIA's 262 million litres."""
    check_period(period)
    traffic_model.ensure(health()['data_version'])
    out = traffic_model.fuel(run_id, period)
    if not out:
        raise HTTPException(404, 'this run has no hourly results for that year')
    return out


@app.get('/api/runs/{run_id}/trips')
def trips(run_id: int, period: str = 'Baseline', day_type: str = 'weekday', hour: int = Query(7, ge=0, le=23),
          limit: int = Query(400, ge=1, le=2000), bbox: str | None = None, bike: str = 'none', month: int = MONTH, weather: str = 'dry'):
    """Car trips this hour from homes of car-owning households to their own destinations (or back), routed at this
    hour's speeds (a sample: one returned trip stands for `per_dot` trips)."""
    check_day(period, day_type)
    box = None
    if bbox:
        try:
            box = tuple(float(x) for x in bbox.split(','))
            assert len(box) == 4 and box[0] < box[2] and box[1] < box[3]
        except (ValueError, AssertionError):
            raise HTTPException(422, 'bbox must be west,south,east,north')
    res = traffic_result(run_id, period, day_type, bike, month, weather)
    return trip_planner.plan(traffic_model.net(), res, hour, limit=limit, bbox=box)


def parse_bbox(bbox: str | None):
    if not bbox:
        return None
    try:
        box = tuple(float(x) for x in bbox.split(','))
        assert len(box) == 4 and box[0] < box[2] and box[1] < box[3]
        return box
    except (ValueError, AssertionError):
        raise HTTPException(422, 'bbox must be west,south,east,north')


@app.get('/api/runs/{run_id}/cars')
def cars(run_id: int, bbox: str, period: str = 'Baseline', day_type: str = 'weekday', bike: str = 'none',
         limit: int = Query(1500, ge=1, le=5000), month: int = MONTH, weather: str = 'dry', format: str = 'json'):
    """Every car of the households in the box, with its day plan: legs from home to a destination and back
    (coordinates with clock times in minutes since midnight); between the legs the car is parked at the destination.
    Above `limit` cars an even spread of the households is returned (`shown` of `total`)."""
    check_day(period, day_type)
    box = parse_bbox(bbox)
    res = traffic_result(run_id, period, day_type, bike, month, weather)
    net = traffic_model.net()
    rows = car_plans.in_box(net, box)
    total = int(net.hh_car[rows].sum())
    if total > limit:   # an even spread over the box, the same households every time
        keep = max(1, round(len(rows) * limit / total))
        rows = rows[np.linspace(0, len(rows) - 1, keep).round().astype(int)]
    out = {'cars': car_plans.plans(net, res, rows), 'total': total}
    out['shown'] = len(out['cars'])
    return arrow.cars(out) if format == 'arrow' else out


@app.get('/api/runs/{run_id}/households/{hh_id}')
def household(run_id: int, hh_id: int, period: str = 'Baseline', day_type: str = 'weekday', bike: str = 'none', month: int = MONTH,
              weather: str = 'dry'):
    """One household: who it is, where it goes (its fixed destinations) and the day of each of its cars."""
    check_day(period, day_type)
    row = fetch_one("""SELECT hh_id, area_id, district, hh_size, inc_pc, poor, sector, kwh, n_car, has_moped,
                              ST_X(geom) AS lon, ST_Y(geom) AS lat FROM households WHERE hh_id = %s""", (hh_id,))
    if not row:
        raise HTTPException(404, 'household not found')
    row['sector_label'] = car_plans.SECTORS[row['sector']] if 0 <= row['sector'] < len(car_plans.SECTORS) else ''
    net = traffic_model.net() if traffic_model.ready() else None
    dests, plans = {}, []
    res = None
    try:
        res = traffic_result(run_id, period, day_type, bike, month, weather)
        net = traffic_model.net()
    except HTTPException:
        pass
    if net is not None:
        i = int(np.searchsorted(net.hh_id, hh_id))
        if i < len(net.hh_id) and net.hh_id[i] == hh_id:
            for p, d in net.hh_dest.items():
                if d[i] >= 0:
                    dests[p] = {'kind': str(net.dest_kind[d[i]]), 'name': net.dest_name[d[i]], 'id': int(net.dest_id[d[i]]),
                                'lon': float(net.dest_xy[d[i], 0]), 'lat': float(net.dest_xy[d[i], 1]),
                                'km': round(car_plans.km_between(net.hh_xy[i], net.dest_xy[d[i]]), 1)}
            if res is not None:
                plans = car_plans.plans(net, res, np.array([i]))
    return {'household': row, 'destinations': dests, 'cars': plans}


@app.get('/api/geo/households.arrow')
def households_arrow():
    """Every household as columns (Arrow) for the map's GPU layer: position, cars, income per person."""
    import pyarrow as pa
    rows = fetch_all('SELECT hh_id, ST_X(geom) AS lon, ST_Y(geom) AS lat, n_car, inc_pc FROM households ORDER BY hh_id')
    cols = {'hh_id': pa.array([r['hh_id'] for r in rows], pa.int32()), 'lon': pa.array([r['lon'] for r in rows], pa.float32()),
            'lat': pa.array([r['lat'] for r in rows], pa.float32()), 'n_car': pa.array([r['n_car'] for r in rows], pa.int8()),
            'inc_pc': pa.array([r['inc_pc'] for r in rows], pa.float32())}
    r = arrow.response(cols, {'households': len(rows)})
    r.headers['Cache-Control'] = 'public, max-age=3600'
    return r


@app.get('/api/geo/buildings.arrow')
def buildings_arrow():
    """OpenStreetMap buildings (centre, footprint m2, kind) as columns, for the 3D map."""
    import pyarrow as pa
    rows = fetch_all('SELECT lon, lat, area_m2, kind FROM buildings')
    kinds = sorted({r['kind'] or 'yes' for r in rows})
    ki = {k: i for i, k in enumerate(kinds)}
    cols = {'lon': pa.array([r['lon'] for r in rows], pa.float32()), 'lat': pa.array([r['lat'] for r in rows], pa.float32()),
            'area': pa.array([r['area_m2'] for r in rows], pa.float32()),
            'kind': pa.array([ki[r['kind'] or 'yes'] for r in rows], pa.int16())}
    r = arrow.response(cols, {'kinds': kinds})
    r.headers['Cache-Control'] = 'public, max-age=86400'
    return r


_fleet_cache: dict = {}


@app.get('/api/runs/{run_id}/fleet')
def fleet(run_id: int, period: str = 'Baseline', day_type: str = 'weekday', bike: str = 'none', month: int = MONTH,
          weather: str = 'dry'):
    """Every car's tours for the day (Arrow): home and destination, and the minutes it leaves, arrives, leaves again
    and is home (whole minutes; 65535: the car stays home). `hh` is the household's row in /api/geo/households.arrow. For drawing all cars at once (zoomed out, straight lines)."""
    from . import fleet as fl
    check_day(period, day_type)
    key = (run_id, period, day_type, bike, month, weather, health()['data_version'])
    if key not in _fleet_cache:
        res = traffic_result(run_id, period, day_type, bike, month, weather)
        _fleet_cache[key] = fl.tours(traffic_model.net(), res, seed=run_id)
        while len(_fleet_cache) > 6:
            _fleet_cache.pop(next(iter(_fleet_cache)))
    t = _fleet_cache[key]
    return arrow.response(dict(t), {'cars': int(t['car'].max()) + 1 if len(t['car']) else 0, 'tours': int((t['dep'] < 65535).sum())})


# ------------------------------------------------------------------ vector tiles (Mapbox Vector Tile, straight from PostGIS)
TILE_SQL = {
    # below zoom 13 every n-th household only, so a tile stays small (Paramaribo holds half the country)
    'households': """
        WITH b AS (SELECT ST_TileEnvelope(%(z)s, %(x)s, %(y)s) AS env)
        SELECT ST_AsMVT(t, 'households', 4096, 'geom') AS mvt FROM (
          SELECT h.hh_id, h.hh_size, (round(h.inc_pc / 250) * 250)::int AS inc_pc, h.poor, h.sector, (round(h.kwh / 25) * 25)::int AS kwh, h.n_car,  -- rounded: small tiles
                 ST_AsMVTGeom(ST_Transform(h.geom, 3857), b.env, 4096, 16, true) AS geom
          FROM households h, b
          WHERE h.geom && ST_Transform(b.env, 4326) AND h.hh_id %% %(every)s = 0) t""",
    'roads': """
        WITH b AS (SELECT ST_TileEnvelope(%(z)s, %(x)s, %(y)s) AS env)
        SELECT ST_AsMVT(t, 'roads', 4096, 'geom') AS mvt FROM (
          SELECT r.id, r.name, r.class, r.daily_vehicles, r.congestion, r.am_vc_max,
                 ST_AsMVTGeom(ST_Transform(r.geom, 3857), b.env, 4096, 64, true) AS geom
          FROM roads r, b
          WHERE r.geom && ST_Transform(b.env, 4326)
            AND (%(z)s >= 9 OR r.class IN ('primary', 'secondary', 'trunk', 'motorway'))) t""",
}


# households with rooftop solar in one run, up to a year (2026 = panels they already had); every one at any zoom (few)
SOLAR_TILE_SQL = """
    WITH b AS (SELECT ST_TileEnvelope(%(z)s, %(x)s, %(y)s) AS env)
    SELECT ST_AsMVT(t, 'solar', 4096, 'geom') AS mvt FROM (
      SELECT h.hh_id, s.year, (round(h.kwh / 25) * 25)::int AS kwh,
             ST_AsMVTGeom(ST_Transform(h.geom, 3857), b.env, 4096, 16, true) AS geom
      FROM run_solar s JOIN households h USING (hh_id), b
      WHERE s.run_id = %(run)s AND s.year <= %(year)s AND h.geom && ST_Transform(b.env, 4326)) t"""


def households_every(z: int) -> int:
    return {12: 2, 11: 4, 10: 8, 9: 16, 8: 32, 7: 64}.get(z, 1 if z >= 13 else 128)


@app.get('/api/tiles/solar/{z}/{x}/{y}.pbf')
def solar_tile(z: int, x: int, y: int, run: int = Query(..., ge=1), year: int = Query(2035, ge=2026, le=2035)):
    """Households with rooftop solar in run `run` by `year`."""
    if not (0 <= z <= 18 and 0 <= x < 2 ** z and 0 <= y < 2 ** z):
        raise HTTPException(400, 'tile out of range')
    row = fetch_one(SOLAR_TILE_SQL, {'z': z, 'x': x, 'y': y, 'run': run, 'year': year})
    return Response(bytes(row['mvt']) if row and row['mvt'] else b'', media_type='application/vnd.mapbox-vector-tile',
                    headers={'Cache-Control': 'no-cache'})


@app.get('/api/tiles/{layer}/{z}/{x}/{y}.pbf')
def tile(layer: str, z: int, x: int, y: int):
    if layer not in TILE_SQL:
        raise HTTPException(404, 'unknown layer')
    if not (0 <= z <= 18 and 0 <= x < 2 ** z and 0 <= y < 2 ** z):
        raise HTTPException(400, 'tile out of range')
    row = fetch_one(TILE_SQL[layer], {'z': z, 'x': x, 'y': y, 'every': households_every(z)})
    return Response(bytes(row['mvt']) if row and row['mvt'] else b'', media_type='application/vnd.mapbox-vector-tile',
                    headers={'Cache-Control': 'public, max-age=3600'})


# ------------------------------------------------------------------ live updates
@app.get('/api/events')
async def events():
    return StreamingResponse(broadcaster.stream(), media_type='text/event-stream',
                             headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'})
