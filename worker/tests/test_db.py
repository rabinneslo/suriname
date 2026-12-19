"""Worker tests against a real PostGIS (set DATABASE_URL; the compose 'db' service works). Skipped without one."""
import os
import pytest

pytestmark = pytest.mark.skipif(not os.environ.get('DATABASE_URL'), reason='needs DATABASE_URL')


@pytest.fixture()
def cur():
    from worker.db import connect
    conn = connect(retries=3)
    with conn.cursor() as c:
        yield c
    conn.rollback()  # leave nothing behind
    conn.close()


def make_run(cur, scenario='no_oil'):
    cur.execute("INSERT INTO runs (scenario, label, hours, years) VALUES (%s, 'worker-test', 'off', '2027-2027') RETURNING id", (scenario,))
    return cur.fetchone()[0]


def test_claim_next_takes_oldest_queued(cur):
    cur.execute("UPDATE runs SET status = 'done' WHERE status = 'queued'")
    a, b = make_run(cur), make_run(cur, 'oil_balanced')
    from worker.runner import claim_next
    claimed = claim_next(cur)
    assert claimed[0] == a and claimed[1] == 'no_oil'
    cur.execute('SELECT status FROM runs WHERE id = ANY(%s) ORDER BY id', ([a, b],))
    assert [r[0] for r in cur.fetchall()] == ['running', 'queued']


def test_store_line_period_hourly_national(cur):
    from worker.runner import store_line
    run = make_run(cur)
    area = {'period': '2027', 'level': 'national', 'area_id': 'Suriname', 'district': '', 'resort': '',
            'households': 171715, 'median_inc_pp': 9000, 'poverty_pct': 17.1}
    sector = {'period': '2027', 'area_id': 'Suriname', 'sector_group': 'Oil', 'households': 1200}
    assert store_line(cur, run, {'kind': 'period', 'period': '2027', 'areas': [area], 'sectors': [sector], 'income_bins': []}) == '2027'
    # the same line twice (worker restart) must not fail or double up
    store_line(cur, run, {'kind': 'period', 'period': '2027', 'areas': [area], 'sectors': [sector], 'income_bins': []})
    store_line(cur, run, {'kind': 'national', 'year': 2027, 'row': {'year': 2027, 'gdp': 1.0}})
    cur.execute('SELECT median_inc_pp FROM area_results WHERE run_id = %s', (run,))
    assert cur.fetchall() == [(9000,)]
    cur.execute('SELECT sector_group, households FROM sector_results WHERE run_id = %s', (run,))
    assert cur.fetchall() == [('Oil', 1200)]
    cur.execute("SELECT data->>'gdp' FROM national_results WHERE run_id = %s", (run,))
    assert cur.fetchone()[0] == '1.0'


def test_seeded_layers_present(cur):
    cur.execute('SELECT count(*) FROM households')
    n = cur.fetchone()[0]
    if n == 0:
        pytest.skip('database not seeded')
    assert n == 171715
    cur.execute("SELECT count(*) FROM households h JOIN resorts r USING (area_id)")
    assert cur.fetchone()[0] == n  # every household belongs to a known resort
    cur.execute('SELECT count(*) FROM resorts WHERE NOT ST_IsValid(geom)')
    assert cur.fetchone()[0] == 0


def test_store_solar_households_and_schema_upgrade(cur):
    from worker.runner import store_line
    from worker.seed import upgrade_schema
    upgrade_schema(cur)            # idempotent on a database that already has every table and column
    run = make_run(cur, 'oil_balanced_solar')
    store_line(cur, run, {'kind': 'solar', 'year': 2026, 'hh_ids': [11, 12]})
    store_line(cur, run, {'kind': 'solar', 'year': 2029, 'hh_ids': [13]})
    store_line(cur, run, {'kind': 'solar', 'year': 2029, 'hh_ids': [13]})   # replayed line
    cur.execute('SELECT hh_id, year FROM run_solar WHERE run_id = %s ORDER BY hh_id', (run,))
    assert cur.fetchall() == [(11, 2026), (12, 2026), (13, 2029)]
