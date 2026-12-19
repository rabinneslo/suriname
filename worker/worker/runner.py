"""Claim queued runs and execute them: sim.py writes one JSON line per finished year, which is stored straight away
and announced with NOTIFY sim_events so open browsers update while the run goes on."""
from __future__ import annotations
import os
import select
import subprocess
import sys
import threading
import time
import traceback

from . import config
from .db import connect, notify
from .transform import (AREA_COLS, BIN_COLS, SECTOR_COLS, HOURLY_COLS, DAY_COLS, parse_progress_line, parse_years,
                        progress_fraction, rows, hourly_rows, solar_rows)


def log(msg: str) -> None:
    print(f'[worker] {msg}', flush=True)


def claim_next(cur):
    cur.execute("""UPDATE runs SET status = 'running', started_at = now(), progress = 0, message = NULL
                   WHERE id = (SELECT id FROM runs WHERE status = 'queued' ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED)
                   RETURNING id, scenario, hours, years, seed""")
    return cur.fetchone()


def store_line(cur, run_id: int, d: dict) -> str | None:
    """Store one progress line; returns the period it completed (for area results) or None."""
    kind = d['kind']
    if kind == 'period':
        p = d['period']
        cur.executemany(f"INSERT INTO area_results (run_id, {', '.join(AREA_COLS)}) VALUES ({', '.join(['%s'] * (len(AREA_COLS) + 1))}) ON CONFLICT DO NOTHING",
                        rows(d.get('areas', []), AREA_COLS, run_id))
        cur.executemany(f"INSERT INTO sector_results (run_id, {', '.join(SECTOR_COLS)}) VALUES ({', '.join(['%s'] * (len(SECTOR_COLS) + 1))}) ON CONFLICT DO NOTHING",
                        rows(d.get('sectors', []), SECTOR_COLS, run_id))
        cur.executemany(f"INSERT INTO income_bins (run_id, {', '.join(BIN_COLS)}) VALUES ({', '.join(['%s'] * (len(BIN_COLS) + 1))}) ON CONFLICT DO NOTHING",
                        rows(d.get('income_bins', []), BIN_COLS, run_id))
        return p
    if kind == 'hourly':
        cur.executemany(f"INSERT INTO hourly_profile (run_id, {', '.join(HOURLY_COLS)}) VALUES ({', '.join(['%s'] * (len(HOURLY_COLS) + 1))}) ON CONFLICT DO NOTHING",
                        hourly_rows(d.get('rows', []), d['period'], run_id))
        return None
    if kind == 'days':
        with cur.copy(f"COPY hourly_day (run_id, {', '.join(DAY_COLS)}) FROM STDIN") as cp:
            for r in d.get('rows', []):
                cp.write_row((run_id, *[r.get(c) for c in DAY_COLS]))
        return None
    if kind == 'solar':
        cur.executemany('INSERT INTO run_solar (run_id, hh_id, year) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING',
                        solar_rows(d.get('hh_ids', []), d['year'], run_id))
        return None
    if kind == 'national':
        from psycopg.types.json import Jsonb
        cur.execute('INSERT INTO national_results (run_id, year, data) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING',
                    (run_id, int(d['year']), Jsonb(d['row'])))
    return None


def execute(run) -> None:
    run_id, scenario, hours, years_spec, seed = run
    years = parse_years(years_spec)
    scratch = config.DATA_DIR / 'runs' / str(run_id)
    scratch.mkdir(parents=True, exist_ok=True)
    prog = scratch / 'progress.jsonl'
    prog.unlink(missing_ok=True); prog.touch()
    cmd = [sys.executable, '-I', str(config.SIM_SCRIPT), str(config.DATA_DIR / 'population'), str(scratch / 'out'),
           '--scenarios', scenario, '--hours', hours, '--years', years_spec, '--seed', str(seed), '--progress', str(prog)]
    log(f'run {run_id}: {" ".join(cmd[2:])}')
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    tail: list[str] = []
    def pump():
        for line in proc.stdout:
            tail.append(line.rstrip()); del tail[:-20]
            print(f'[sim {run_id}] {line.rstrip()}', flush=True)
    t = threading.Thread(target=pump, daemon=True); t.start()
    done_periods = 0
    with connect() as conn, conn.cursor() as cur, open(prog) as f:
        buf = ''
        while True:
            chunk = f.read()
            if chunk:
                buf += chunk
                *lines, buf = buf.split('\n')
                for line in lines:
                    d = parse_progress_line(line)
                    if not d or d['scenario'] != scenario:
                        continue
                    period = store_line(cur, run_id, d)
                    if d['kind'] == 'period':
                        done_periods += 1
                        frac = progress_fraction(done_periods, years)
                        cur.execute('UPDATE runs SET progress = %s WHERE id = %s', (min(frac, 0.99), run_id))
                        conn.commit()
                        notify(cur, 'sim_events', {'run_id': run_id, 'kind': 'period', 'period': period, 'progress': frac}); conn.commit()
                    elif d['kind'] == 'hourly':
                        conn.commit()
                        notify(cur, 'sim_events', {'run_id': run_id, 'kind': 'hourly', 'period': d['period']}); conn.commit()
                    else:
                        conn.commit()
            elif proc.poll() is not None:
                break
            else:
                time.sleep(0.3)
        t.join(timeout=5)
        ok = proc.returncode == 0
        cur.execute("UPDATE runs SET status = %s, progress = %s, finished_at = now(), message = %s WHERE id = %s",
                    ('done' if ok else 'failed', 1.0 if ok else progress_fraction(done_periods, years),
                     None if ok else '\n'.join(tail[-10:]), run_id))
        conn.commit()
        notify(cur, 'sim_events', {'run_id': run_id, 'kind': 'status', 'status': 'done' if ok else 'failed'}); conn.commit()
    log(f'run {run_id} {"done" if ok else "failed"}')


def loop() -> None:
    listen = connect(autocommit=True)
    listen.execute('LISTEN run_queued')
    # runs that were 'running' when the worker stopped are queued again
    with connect() as conn, conn.cursor() as cur:
        cur.execute("UPDATE runs SET status = 'queued' WHERE status = 'running'"); conn.commit()
    while True:
        with connect() as conn, conn.cursor() as cur:
            run = claim_next(cur); conn.commit()
        if run:
            try:
                execute(run)
            except Exception:
                log(traceback.format_exc())
                with connect() as conn, conn.cursor() as cur:
                    cur.execute("UPDATE runs SET status = 'failed', message = %s, finished_at = now() WHERE id = %s",
                                (traceback.format_exc()[-2000:], run[0])); conn.commit()
                    notify(cur, 'sim_events', {'run_id': run[0], 'kind': 'status', 'status': 'failed'}); conn.commit()
            continue
        # wait for a NOTIFY run_queued (or poll every 30 s)
        gen = listen.notifies(timeout=30)
        for _ in gen:
            break
