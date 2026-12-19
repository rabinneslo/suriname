"""Fill an empty database: build the synthetic population (deterministic), load borders, roads and households,
and queue the default scenario runs."""
from __future__ import annotations
import io
import json
import subprocess
import sys
import polars as pl
from shapely.geometry import shape, mapping, MultiPolygon
from shapely.geometry.polygon import orient
from shapely.ops import unary_union

from . import config
from .db import connect, notify
from .transform import SECTORS, SCENARIO_LABELS, resort_key, sector_group


def log(msg: str) -> None:
    print(f'[seed] {msg}', flush=True)


def population_dir():
    d = config.DATA_DIR / 'population'
    if not (d / 'households.csv').exists():
        log('building the synthetic population (about 2 minutes)')
        d.mkdir(parents=True, exist_ok=True)
        subprocess.run([sys.executable, '-I', str(config.POPULATION_CODE / 'build_population.py'),
                        str(config.POPULATION_CODE / 'census_tables.json'), str(d), str(config.POPULATION_SEED)], check=True)
    return d


def multi(g):
    g = g if g.geom_type == 'MultiPolygon' else MultiPolygon([g] if g.geom_type == 'Polygon' else [p for p in getattr(g, 'geoms', []) if p.geom_type == 'Polygon'])
    return MultiPolygon([orient(p, 1.0) for p in g.geoms])


def load_geo(cur, known_areas: set[str]) -> None:
    land = shape(json.load(open(config.POPULATION_CODE / 'land_suriname.geojson'))['geometry']).buffer(0.005)
    by_district: dict[str, list] = {}
    cur.execute('TRUNCATE resorts, districts, disputed')
    for f in json.load(open(config.POPULATION_CODE / 'cod_sur_admin2.geojson'))['features']:
        d, r = f['properties']['adm1_name'], f['properties']['adm2_name']
        aid = resort_key(d, r)
        g = multi(shape(f['geometry']).intersection(land))
        by_district.setdefault(d, []).append(g)
        has = aid in known_areas
        cur.execute('INSERT INTO resorts (area_id, district, name, has_households, geom) VALUES (%s, %s, %s, %s, ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326))',
                    (aid, d, aid.split('/', 1)[1], has, json.dumps(mapping(g))))
    for d, gs in by_district.items():
        g = multi(unary_union([x.buffer(0.0005) for x in gs]).buffer(-0.0005))
        cur.execute('INSERT INTO districts (name, geom) VALUES (%s, ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326))', (d, json.dumps(mapping(g))))
    for f in json.load(open(config.STATIC_DATA / 'disputed.geojson'))['features']:
        cur.execute('INSERT INTO disputed (name, note, geom) VALUES (%s, %s, ST_Multi(ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326)))',
                    (f['properties']['name'], f['properties'].get('note'), json.dumps(f['geometry'])))


def bump_data_version(cur) -> None:
    """tell the app (and browsers' tile caches) that map data changed"""
    cur.execute("INSERT INTO app_meta VALUES ('data_version', extract(epoch from now())::bigint::text) "
                "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value")


def load_roads(cur) -> None:
    bump_data_version(cur)
    cur.execute('TRUNCATE roads')
    feats = json.load(open(config.STATIC_DATA / 'roads.geojson'))['features']   # all OSM roads incl. residential streets
    with cur.copy('COPY roads (name, class, daily_vehicles, daily_mopeds, congestion, am_vc_max, geom) FROM STDIN') as cp:
        for f in feats:
            p = f['properties']; g = shape(f['geometry'])
            for ln in (g.geoms if g.geom_type == 'MultiLineString' else [g]):
                cp.write_row((p.get('name'), p.get('class'), p.get('daily_vehicles'), p.get('daily_mopeds'), p.get('congestion'), p.get('am_vc_max'), 'SRID=4326;' + ln.wkt))


def household_frame(pop_dir) -> pl.DataFrame:
    h = pl.read_csv(pop_dir / 'households.csv', infer_schema_length=20000,
                    columns=['hh_id', 'district', 'resort', 'hh_size', 'income_total', 'below_poverty_line', 'electricity_kwh_month', 'lat', 'lon', 'main_earner_sector',
                             'n_car', 'has_scooter'])
    p = (pl.read_csv(pop_dir / 'persons.csv', infer_schema_length=20000, columns=['hh_id', 'sector', 'mining_subsector', 'earnings', 'living_quarters'])
         .filter((pl.col('living_quarters') == 'private_household') & (pl.col('earnings') > 0))
         .sort('earnings', descending=True).unique('hh_id', keep='first'))
    h = h.join(p.select('hh_id', 'sector', 'mining_subsector'), on='hh_id', how='left')
    groups = [sector_group(s if s is not None else m, sub) for s, m, sub in zip(h['sector'], h['main_earner_sector'], h['mining_subsector'])]
    return h.with_columns(pl.Series('sector_idx', [SECTORS.index(g) for g in groups], dtype=pl.Int16),
                          (pl.col('district') + '/' + pl.col('resort')).alias('area_id'),
                          (pl.col('income_total') / pl.col('hh_size')).alias('inc_pc'))


def load_households(cur, h: pl.DataFrame) -> None:
    bump_data_version(cur)
    cur.execute('TRUNCATE households')
    with cur.copy('COPY households (hh_id, area_id, district, hh_size, inc_pc, poor, sector, kwh, n_car, has_moped, geom) FROM STDIN') as cp:
        for r in h.select('hh_id', 'area_id', 'district', 'hh_size', 'inc_pc', 'below_poverty_line', 'sector_idx', 'electricity_kwh_month',
                          'n_car', 'has_scooter', 'lon', 'lat').iter_rows():
            cp.write_row((*r[:8], int(r[8] or 0), bool(r[9]), f'SRID=4326;POINT({r[10]} {r[11]})'))


def load_zones(cur) -> None:
    cur.execute('TRUNCATE zones')
    z = pl.read_csv(config.STATIC_DATA / 'zones.csv')
    with cur.copy('COPY zones (zone, district, car_trips_in, geom) FROM STDIN') as cp:
        for zone, d, lon, lat, n in z.select('zone', 'district', 'lon', 'lat', 'car_trips_in').iter_rows():
            cp.write_row((zone, d, n, f'SRID=4326;POINT({lon} {lat})'))


def apply_schema(cur) -> None:
    """the schema file only runs on an empty database volume; every statement in it is safe to repeat, so run it on
    each start: databases created before a table or column was added get it too"""
    cur.execute((config.ROOT / 'db' / 'init' / '001_schema.sql').read_text())


def load_destinations(cur) -> None:
    bump_data_version(cur)
    cur.execute('TRUNCATE destinations RESTART IDENTITY')
    feats = json.load(open(config.STATIC_DATA / 'destinations.geojson'))['features']
    with cur.copy('COPY destinations (kind, sub, name, m2, osm, geom) FROM STDIN') as cp:
        for f in feats:
            p = f['properties']; lon, lat = f['geometry']['coordinates']
            cp.write_row((p['kind'], p.get('sub'), p.get('name') or None, p['m2'], p.get('osm') or None, f'SRID=4326;POINT({lon} {lat})'))


def load_buildings(cur) -> None:
    """OSM building centres and footprints, for the 3D map"""
    cur.execute('TRUNCATE buildings')
    b = pl.read_csv(config.POPULATION_CODE / 'osm_buildings_sur.csv')
    with cur.copy('COPY buildings (lon, lat, area_m2, kind) FROM STDIN') as cp:
        for r in b.select('lon', 'lat', 'area_m2', 'building').iter_rows():
            cp.write_row(r)


def queue_default_runs(cur) -> None:
    cur.execute('SELECT count(*) FROM runs')
    if cur.fetchone()[0]:
        return
    for s in config.DEFAULT_RUNS:
        cur.execute('INSERT INTO runs (scenario, label, hours, years) VALUES (%s, %s, %s, %s)',
                    (s, SCENARIO_LABELS.get(s, s), config.DEFAULT_HOURS, config.DEFAULT_YEARS))
    notify(cur, 'run_queued', {})


def reload_roads() -> None:
    with connect() as conn, conn.cursor() as cur:
        load_roads(cur)
        load_zones(cur)
        load_destinations(cur)
        conn.commit()
        log('roads and trip destinations reloaded')


def reload_households() -> None:
    with connect() as conn, conn.cursor() as cur:
        load_households(cur, household_frame(population_dir()))
        conn.commit()
        log('households reloaded')


def seed(force: bool = False) -> None:
    with connect() as conn, conn.cursor() as cur:
        apply_schema(cur)
        cur.execute('SELECT count(*) FROM destinations')
        if not cur.fetchone()[0]:
            load_destinations(cur)
            log('loaded trip destinations (schools, shops, offices, ...)')
        cur.execute('SELECT count(*) FROM buildings')
        if not cur.fetchone()[0]:
            load_buildings(cur)
            log('loaded buildings for the 3D map')
        conn.commit()
        cur.execute("SELECT value FROM app_meta WHERE key = 'seeded'")
        if cur.fetchone() and not force:
            log('database already seeded')
            queue_default_runs(cur); conn.commit()
            return
        pop = population_dir()
        h = household_frame(pop)
        log(f'loading {h.height} households, borders and roads')
        load_geo(cur, set(h['area_id'].unique().to_list()))
        load_roads(cur)
        load_zones(cur)
        load_households(cur, h)
        cur.execute("INSERT INTO app_meta VALUES ('seeded', now()::text) ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value")
        queue_default_runs(cur)
        conn.commit()
        log('done')
