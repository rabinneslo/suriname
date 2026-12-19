"""API tests against a real PostgreSQL (set DATABASE_URL; the compose 'db' service works). Skipped without one."""
import os
import json
import pytest

pytestmark = pytest.mark.skipif(not os.environ.get('DATABASE_URL'), reason='needs DATABASE_URL')


@pytest.fixture(scope='module')
def client():
    from fastapi.testclient import TestClient
    from app.main import app
    from app.db import pool
    with TestClient(app) as c:
        with pool.connection() as conn:
            run = conn.execute("INSERT INTO runs (scenario, label, status, progress) VALUES ('no_oil', 'test run', 'done', 1) RETURNING id").fetchone()['id']
            for p, inc in (('Baseline', 9000), ('2027', 9100)):
                conn.execute("""INSERT INTO area_results (run_id, period, level, area_id, district, resort, households, median_inc_pp, poverty_pct)
                                VALUES (%s, %s, 'national', 'Suriname', '', '', 100, %s, 18.5)""", (run, p, inc))
            conn.execute("INSERT INTO sector_results VALUES (%s, 'Baseline', 'Suriname', 'Oil', 3)", (run,))
            conn.execute("INSERT INTO income_bins VALUES (%s, 'Baseline', 'Suriname', 0, 10, 10), (%s, 'Baseline', 'Suriname', 2000, 20, 5)", (run, run))
            conn.execute("""INSERT INTO hourly_profile (run_id, period, day_type, district, hour, electricity_mwh, car_trips)
                            VALUES (%s, 'Baseline', 'weekday', 'Para', 7, 3.5, 120)""", (run,))
        c.run_id = run
        yield c
        with pool.connection() as conn:
            conn.execute('DELETE FROM runs WHERE id = %s OR label = %s', (run, 'api-test'))


def test_health(client):
    r = client.get('/api/health')
    assert r.status_code == 200 and r.json()['ok'] is True


def test_run_periods_are_ordered_with_baseline_first(client):
    r = client.get(f'/api/runs/{client.run_id}')
    assert r.status_code == 200
    assert r.json()['periods'] == ['Baseline', '2027']


def test_areas_by_period(client):
    rows = client.get(f'/api/runs/{client.run_id}/areas', params={'period': '2027'}).json()
    assert [r['median_inc_pp'] for r in rows] == [9100]


def test_bad_period_is_rejected(client):
    assert client.get(f'/api/runs/{client.run_id}/areas', params={'period': '1999'}).status_code == 422


def test_sectors_bins_hourly(client):
    assert client.get(f'/api/runs/{client.run_id}/sectors').json() == [{'sector_group': 'Oil', 'households': 3}]
    bins = client.get(f'/api/runs/{client.run_id}/income-bins').json()
    assert [b['bin_from'] for b in bins] == [0, 2000]
    h = client.get(f'/api/runs/{client.run_id}/hourly', params={'day_type': 'weekday'}).json()
    assert h[0]['car_trips'] == 120
    assert client.get(f'/api/runs/{client.run_id}/hourly', params={'day_type': 'monday'}).status_code == 422


def test_trend_across_runs(client):
    rows = client.get('/api/trend', params={'area_id': 'Suriname', 'runs': str(client.run_id)}).json()
    assert [r['period'] for r in rows] == ['Baseline', '2027']


def test_create_run_validates_and_queues(client):
    assert client.post('/api/runs', json={'scenario': 'mars'}).status_code == 422
    assert client.post('/api/runs', json={'scenario': 'no_oil', 'years': '2020-2030'}).status_code == 422
    r = client.post('/api/runs', json={'scenario': 'no_oil', 'hours': 'off', 'years': '2027-2028'})
    assert r.status_code == 201 and r.json()['status'] == 'queued'
    from app.db import pool
    with pool.connection() as conn:   # don't let a running worker pick up the test run
        conn.execute("UPDATE runs SET label = 'api-test', status = 'failed' WHERE id = %s", (r.json()['id'],))


def test_unknown_run_404(client):
    assert client.get('/api/runs/99999999').status_code == 404


def test_vector_tiles(client):
    r = client.get('/api/tiles/households/8/89/124.pbf')
    assert r.status_code == 200 and r.headers['content-type'] == 'application/vnd.mapbox-vector-tile'
    assert client.get('/api/tiles/nope/1/0/0.pbf').status_code == 404
    assert client.get('/api/tiles/roads/2/9/0.pbf').status_code == 400


def test_traffic_layer(client):
    fc = client.get('/api/geo/traffic').json()
    assert fc['type'] == 'FeatureCollection'
    for f in fc['features'][:5]:
        assert f['properties']['daily_vehicles'] > 0 and f['geometry']['type'] == 'LineString'


def seeded(*tables: str) -> bool:
    from app.db import fetch_one
    return all(fetch_one(f'SELECT 1 AS x FROM {t} LIMIT 1') for t in tables)


def test_destinations_layer(client):
    fc = client.get('/api/geo/destinations').json()
    assert fc['type'] == 'FeatureCollection'
    if not seeded('destinations'):
        pytest.skip('database not seeded')
    kinds = {f['properties']['kind'] for f in fc['features']}
    assert {'school', 'hospital', 'shop'} <= kinds
    assert all(f['geometry']['type'] == 'Point' and f['properties']['m2'] > 0 for f in fc['features'][:20])


def test_trips_from_car_owning_homes(client):
    from app.db import fetch_one
    if not seeded('households', 'destinations', 'roads'):
        pytest.skip('database not seeded')
    d = client.get(f'/api/runs/{client.run_id}/trips', params={'hour': 7, 'limit': 50}).json()
    assert 0 < len(d['trips']) <= 50 and d['per_dot'] > 0
    for t in d['trips'][:10]:
        assert len(t['coords']) == len(t['min']) >= 2
        assert t['min'] == sorted(t['min']) and 0 <= t['depart_min'] <= 60
        assert t['purpose'] in ('work', 'school', 'shop', 'health', 'gov') and t['dest']['kind']
        row = fetch_one('SELECT n_car, district FROM households WHERE hh_id = %s', (t['hh_id'],))
        assert row['n_car'] > 0 and row['district'] == 'Para'  # only car owners, only where the run has trips
    assert client.get(f'/api/runs/{client.run_id}/trips', params={'bbox': '1,2,3'}).status_code == 422


def test_solar_tiles_and_scenario(client):
    from app.db import pool
    with pool.connection() as conn:
        hh = conn.execute('SELECT hh_id FROM households ORDER BY hh_id LIMIT 2').fetchall()
        for i, r in enumerate(hh):
            conn.execute('INSERT INTO run_solar (run_id, hh_id, year) VALUES (%s, %s, %s)', (client.run_id, r['hh_id'], 2026 + 4 * i))
    r = client.get('/api/tiles/solar/2/1/1.pbf', params={'run': client.run_id, 'year': 2030})
    assert r.status_code == 200 and r.headers['content-type'] == 'application/vnd.mapbox-vector-tile'
    assert client.get('/api/tiles/solar/2/1/1.pbf').status_code == 422                       # run is required
    assert client.get('/api/tiles/solar/2/9/1.pbf', params={'run': client.run_id}).status_code == 400
    assert client.get('/api/tiles/solar/2/1/1.pbf', params={'run': client.run_id, 'year': 2040}).status_code == 422
    r = client.post('/api/runs', json={'scenario': 'oil_balanced_solar', 'hours': 'off', 'years': '2027-2028'})
    assert r.status_code == 201 and r.json()['label'].endswith('rooftop solar')
    with pool.connection() as conn:
        conn.execute("UPDATE runs SET label = 'api-test', status = 'failed' WHERE id = %s", (r.json()['id'],))


def test_traffic_jams_per_hour(client):
    if not seeded('households', 'destinations', 'roads'):
        pytest.skip('database not seeded')
    d = client.get(f'/api/runs/{client.run_id}/traffic', params={'hour': 7}).json()
    assert len(d['hours']) == 24 and d['hour'] == 7
    assert d['roads'], 'the 120 car trips in Para use some roads'
    ids = [r[0] for r in d['roads']]
    assert len(ids) == len(set(ids)) and all(r[1] >= 0 and r[2] >= 1 for r in d['roads'])
    # 120 trips spread over Para do not jam anything; no traffic at other hours
    assert d['jam_km'] == 0 and all(h['jam_km'] == 0 for h in d['hours'])
    assert sum(x[2] for x in d['destinations']) > 0      # vehicles arriving somewhere
    assert client.get(f'/api/runs/{client.run_id}/traffic', params={'period': '2030'}).status_code == 404


def test_cycle_paths_move_trips_to_bikes(client):
    if not seeded('households', 'destinations', 'roads'):
        pytest.skip('database not seeded')
    d = client.get(f'/api/runs/{client.run_id}/traffic', params={'hour': 7, 'bike': 'all'}).json()
    b, today = d['bike'], d['today']
    assert 0 < b['car_trips_to_bike'] < b['car_trips_today'] and b['new_cyclists'] > 0
    assert 0 < b['mortality_risk_lower_pct'] <= 45 and b['co2_saved_tonnes_year'] >= 0
    # fewer vehicles on the road, never more
    veh_bike = sum(r[2] for r in d['roads'])
    veh_today = sum(r[2] for r in client.get(f'/api/runs/{client.run_id}/traffic', params={'hour': 7}).json()['roads'])
    assert veh_bike <= veh_today and len(today['hours']) == 24
    assert client.get(f'/api/runs/{client.run_id}/traffic', params={'bike': 'everywhere'}).status_code == 422


def test_shift_share_by_distance():
    from app.bikes import shift_share
    import numpy as np
    s = shift_share(np.array([1.0, 4.0, 7.0, 10.0, 30.0]))
    assert list(s) == sorted(s, reverse=True) and s[0] > 0.2 and s[-1] < 0.02


def test_every_car_has_a_day_plan(client):
    if not seeded('households', 'destinations', 'roads'):
        pytest.skip('database not seeded')
    from app.db import fetch_one
    h = fetch_one("SELECT hh_id, ST_X(geom) AS lon, ST_Y(geom) AS lat FROM households WHERE n_car > 0 AND district = 'Para' LIMIT 1")
    box = f"{h['lon'] - 0.02},{h['lat'] - 0.02},{h['lon'] + 0.02},{h['lat'] + 0.02}"
    d = client.get(f'/api/runs/{client.run_id}/cars', params={'bbox': box}).json()
    assert d['shown'] == len(d['cars']) and d['total'] >= 1
    for c in d['cars']:
        assert len(c['legs']) % 2 == 0           # every tour goes out and comes back
        for go, back in zip(c['legs'][::2], c['legs'][1::2]):
            assert not go['to_home'] and back['to_home'] and go['dest_id'] == back['dest_id']
            assert go['min'] == sorted(go['min']) and go['min'][-1] <= back['min'][0]   # parked in between
    # the same plans for the household on its own
    one = client.get(f"/api/runs/{client.run_id}/households/{h['hh_id']}").json()
    assert one['household']['hh_id'] == h['hh_id'] and 'shop' in one['destinations']
    again = [c for c in d['cars'] if c['hh_id'] == h['hh_id']]
    if again:
        assert one['cars'] == again
    assert client.get(f'/api/runs/{client.run_id}/households/999999999').status_code == 404


def test_gold_scenario(client):
    from app.db import pool
    with pool.connection() as conn:
        for y, idx in ((2026, 100.0), (2027, 102.0)):
            conn.execute('INSERT INTO national_results VALUES (%s, %s, %s)',
                         (client.run_id, y, json.dumps({'small_scale_gold_activity_idx': idx, 'small_scale_gold_workers': 4500})))
        conn.execute("""INSERT INTO area_results (run_id, period, level, area_id, district, resort, households, persons)
                        VALUES (%s, 'Baseline', 'resort', 'Sipaliwini/Test', 'Sipaliwini', 'Test', 100, 1000)""", (client.run_id,))
    r = client.get(f'/api/runs/{client.run_id}/gold', params={'policy': 'retorts', 'period': '2027'})
    assert r.status_code == 200
    g = r.json()
    assert g['year'] == 2027 and [y['year'] for y in g['years']] == [2026, 2027]
    assert g['years'][0]['mercury_t'] == 88.0
    assert g['now']['mercury_t'] < g['today'][1]['mercury_t']
    assert g['years'][0]['people_exposed'] >= 700
    assert client.get(f'/api/runs/{client.run_id}/gold', params={'policy': 'magic'}).status_code == 422


def test_traffic_layer_from_the_household_model(client):
    if not seeded('households', 'destinations', 'roads'):
        pytest.skip('database not seeded')
    fc = client.get('/api/geo/traffic', params={'run_id': client.run_id, 'hour': 7}).json()
    assert fc['features'], 'the run has car trips in Para'
    p = fc['features'][0]['properties']
    assert p['daily_vehicles'] >= 1 and p['congestion'] in ('free', 'near capacity', 'busy', 'over capacity')
    d = client.get(f'/api/runs/{client.run_id}/traffic', params={'hour': 7}).json()
    assert all(len(r) == 4 and r[3] >= r[2] for r in d['roads'])   # a day carries at least this hour


def test_fuel_over_the_year(client):
    if not seeded('households', 'destinations', 'roads'):
        pytest.skip('database not seeded')
    f = client.get(f'/api/runs/{client.run_id}/fuel').json()
    # the test run has only 120 car trips: check kilometres, not millions of litres
    assert f['with_long']['car_km_weekday'] > f['short_only']['car_km_weekday'] > 0
    assert 0 <= f['long_share_pct'] <= 100 and f['compare']['eia_petrol_all_uses_ml'] == 262


def test_heavy_rain_slows_traffic(client):
    if not seeded('households', 'destinations', 'roads'):
        pytest.skip('database not seeded')
    wet = client.get(f'/api/runs/{client.run_id}/traffic', params={'hour': 7, 'weather': 'rain'}).json()
    assert wet['weather']['raining'] and wet['weather']['flooded_km'] > 0
    assert sum(h['delay_hours'] for h in wet['hours']) >= sum(h['delay_hours'] for h in wet['dry']['hours'])
    assert client.get(f'/api/runs/{client.run_id}/traffic', params={'weather': 'snow'}).status_code == 422


def test_a_real_date(client):
    from app.db import pool
    with pool.connection() as conn:
        conn.execute("""INSERT INTO hourly_day (run_id, date, hour, day_type, district, car_trips) VALUES
                        (%s, '2027-03-03', 7, 'weekday', 'Para', 50), (%s, '2027-03-07', 7, 'sunday', 'Para', 5)""", (client.run_id, client.run_id))
    d = client.get(f'/api/runs/{client.run_id}/day', params={'date': '2027-03-03'}).json()
    assert d['source'] == 'simulated' and d['rows'][0]['car_trips'] == 50
    # a Wednesday that was not simulated takes the simulated weekday of its month; a holiday counts as a Sunday
    d = client.get(f'/api/runs/{client.run_id}/day', params={'date': '2027-03-10'}).json()
    assert d['simulated_date'] == '2027-03-03' and d['day_type'] == 'weekday'
    gf = client.get(f'/api/runs/{client.run_id}/day', params={'date': '2027-03-26'}).json()   # Good Friday
    assert gf['day_type'] == 'sunday' and gf['simulated_date'] == '2027-03-07'
    assert client.get(f'/api/runs/{client.run_id}/day', params={'date': '27-1-1'}).status_code == 422
