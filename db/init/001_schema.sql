-- Suriname simulation database. Geometry in WGS84 (EPSG:4326).
CREATE EXTENSION IF NOT EXISTS postgis;

-- ---------------------------------------------------------------- map layers (loaded by the worker's seed step)
CREATE TABLE IF NOT EXISTS districts (
  name text PRIMARY KEY,
  geom geometry(MultiPolygon, 4326) NOT NULL
);
CREATE TABLE IF NOT EXISTS resorts (
  area_id  text PRIMARY KEY,           -- "District/Resort"; '' prefix for border areas without census households
  district text NOT NULL,
  name     text NOT NULL,
  has_households boolean NOT NULL DEFAULT true,
  geom geometry(MultiPolygon, 4326) NOT NULL
);
CREATE TABLE IF NOT EXISTS disputed (
  name text PRIMARY KEY,
  note text,
  geom geometry(MultiPolygon, 4326) NOT NULL
);
CREATE TABLE IF NOT EXISTS roads (
  id serial PRIMARY KEY,
  name text,
  class text,
  daily_vehicles real,
  daily_mopeds real,
  congestion text,
  am_vc_max real,
  geom geometry(LineString, 4326) NOT NULL
);
CREATE INDEX IF NOT EXISTS roads_geom_idx ON roads USING gist (geom);

-- one row per synthetic household (the 2026 starting point), served as vector tiles by Martin
CREATE TABLE IF NOT EXISTS households (
  hh_id int PRIMARY KEY,
  area_id text NOT NULL,
  district text NOT NULL,
  hh_size smallint NOT NULL,
  inc_pc real NOT NULL,                -- total income per person, SRD/month (2026 prices)
  poor boolean NOT NULL,
  sector smallint NOT NULL,            -- index into the sector list of the main earner
  kwh real NOT NULL,
  n_car smallint NOT NULL DEFAULT 0,   -- cars owned (census ownership share per district, given mostly by income)
  has_moped boolean NOT NULL DEFAULT false,
  geom geometry(Point, 4326) NOT NULL
);
CREATE INDEX IF NOT EXISTS households_geom_idx ON households USING gist (geom);

CREATE TABLE IF NOT EXISTS app_meta (
  key text PRIMARY KEY,
  value text NOT NULL
);

-- ---------------------------------------------------------------- simulation runs and their results
CREATE TABLE IF NOT EXISTS runs (
  id serial PRIMARY KEY,
  scenario text NOT NULL,              -- no_oil | oil_balanced | oil_spend_more
  label text,
  hours text NOT NULL DEFAULT 'sample',-- off | sample | full
  years text NOT NULL DEFAULT '2027-2035',
  seed int NOT NULL DEFAULT 1,
  status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'running', 'done', 'failed')),
  progress real NOT NULL DEFAULT 0,
  message text,
  created_at timestamptz NOT NULL DEFAULT now(),
  started_at timestamptz,
  finished_at timestamptz
);

CREATE TABLE IF NOT EXISTS area_results (
  run_id int NOT NULL REFERENCES runs ON DELETE CASCADE,
  period text NOT NULL,                -- 'Baseline' (2026) or a year '2027'..'2035'
  level text NOT NULL,                 -- resort | district | national
  area_id text NOT NULL,
  district text, resort text,
  households int, persons int,
  income_pp_month int, median_hh_income int, median_inc_pp int,
  poverty_pct real, avg_hh_size real, kwh_month int,
  oil_pct real, gold_pct real, gov_pct real, no_grid_pct real,
  persons_poor_pct real, unemployment_pct real, airco_pct real, car_pct real, solar_pct real,
  PRIMARY KEY (run_id, period, area_id)
);
CREATE TABLE IF NOT EXISTS sector_results (
  run_id int NOT NULL REFERENCES runs ON DELETE CASCADE,
  period text NOT NULL, area_id text NOT NULL, sector_group text NOT NULL, households int NOT NULL,
  PRIMARY KEY (run_id, period, area_id, sector_group)
);
CREATE TABLE IF NOT EXISTS income_bins (
  run_id int NOT NULL REFERENCES runs ON DELETE CASCADE,
  period text NOT NULL, area_id text NOT NULL, bin_from int NOT NULL,
  households int NOT NULL, poor_households int NOT NULL,
  PRIMARY KEY (run_id, period, area_id, bin_from)
);
CREATE TABLE IF NOT EXISTS hourly_profile (
  run_id int NOT NULL REFERENCES runs ON DELETE CASCADE,
  period text NOT NULL, day_type text NOT NULL, district text NOT NULL, hour smallint NOT NULL,
  electricity_mwh real, solar_mwh real, grid_mwh real, battery_mwh real, home_asleep real, home_awake real, travel real, work real, school real, out real, away_gold_camp real,
  car_trips real, moped_trips real, bus_passenger_trips real,
  PRIMARY KEY (run_id, period, day_type, district, hour)
);
CREATE TABLE IF NOT EXISTS national_results (
  run_id int NOT NULL REFERENCES runs ON DELETE CASCADE,
  year int NOT NULL,
  data jsonb NOT NULL,
  PRIMARY KEY (run_id, year)
);

-- live updates: the worker sends NOTIFY sim_events '{"run_id":..,"kind":..,"period":..}' after each stored year,
-- and the API sends NOTIFY run_queued when a run is requested.

-- added 2026-12-19 for databases created before the column existed
ALTER TABLE roads ADD COLUMN IF NOT EXISTS daily_mopeds real;
ALTER TABLE households ADD COLUMN IF NOT EXISTS n_car smallint NOT NULL DEFAULT 0;
ALTER TABLE households ADD COLUMN IF NOT EXISTS has_moped boolean NOT NULL DEFAULT false;

-- trip destinations (1 km zones of the traffic model) with car trips attracted per day
CREATE TABLE IF NOT EXISTS zones (
  zone int PRIMARY KEY,
  district text,
  car_trips_in real NOT NULL,
  geom geometry(Point, 4326) NOT NULL
);

-- added 2026-12-19: rooftop solar. solar_mwh = panels' output, grid_mwh = net load of grid households (negative = export)
ALTER TABLE area_results ADD COLUMN IF NOT EXISTS solar_pct real;
ALTER TABLE hourly_profile ADD COLUMN IF NOT EXISTS solar_mwh real;
ALTER TABLE hourly_profile ADD COLUMN IF NOT EXISTS grid_mwh real;
ALTER TABLE hourly_profile ADD COLUMN IF NOT EXISTS battery_mwh real;   -- home batteries' output (negative = charging)
-- households with rooftop solar per run: the year the panels went up (2026 = already there)
CREATE TABLE IF NOT EXISTS run_solar (
  run_id int NOT NULL REFERENCES runs ON DELETE CASCADE,
  hh_id int NOT NULL,
  year int NOT NULL,
  PRIMARY KEY (run_id, hh_id)
);
-- trip destinations from OpenStreetMap (data/destinations.geojson): schools, hospitals and clinics, government buildings,
-- offices, shops and markets, ports and ferry terminals, mines (gold fields and quarries); m2 = approximate footprint
CREATE TABLE IF NOT EXISTS destinations (
  id serial PRIMARY KEY,
  kind text NOT NULL,
  sub text,
  name text,
  m2 real NOT NULL,
  osm text,
  geom geometry(Point, 4326) NOT NULL
);

-- added 2026-12-19: hourly results per month (1-12) as well as for the whole year (month 0)
ALTER TABLE hourly_profile ADD COLUMN IF NOT EXISTS month smallint NOT NULL DEFAULT 0;
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.key_column_usage
                 WHERE table_name = 'hourly_profile' AND constraint_name = 'hourly_profile_pkey' AND column_name = 'month') THEN
    ALTER TABLE hourly_profile DROP CONSTRAINT hourly_profile_pkey;
    ALTER TABLE hourly_profile ADD PRIMARY KEY (run_id, period, month, day_type, district, hour);
  END IF;
END $$;

-- traffic loaded onto the roads, computed once per run, year, month, day type, weather and cycle paths (api/app/
-- precompute.py fills it after each run; the API computes and stores what is missing): vehicles per hour on every
-- directed road edge, uint16, xz-compressed. data_version: the road network the edges belong to
CREATE TABLE IF NOT EXISTS traffic_cache (
  run_id int NOT NULL REFERENCES runs ON DELETE CASCADE,
  period text NOT NULL, month smallint NOT NULL, day_type text NOT NULL, weather text NOT NULL, bike text NOT NULL,
  data_version text NOT NULL,
  flow bytea NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (run_id, period, month, day_type, weather, bike)
);
CREATE TABLE IF NOT EXISTS fuel_cache (
  run_id int NOT NULL REFERENCES runs ON DELETE CASCADE,
  period text NOT NULL, data_version text NOT NULL, data jsonb NOT NULL,
  PRIMARY KEY (run_id, period)
);

-- every simulated day, hour and district (with --hours full all 365 days a year; with sample 3 a month): the app's
-- timeline shows real dates; a date that was not simulated takes the simulated day of its month and kind
CREATE TABLE IF NOT EXISTS hourly_day (
  run_id int NOT NULL REFERENCES runs ON DELETE CASCADE,
  date date NOT NULL, hour smallint NOT NULL, day_type text NOT NULL, district text NOT NULL,
  electricity_mwh real, solar_mwh real, grid_mwh real, battery_mwh real, home_asleep real, home_awake real, travel real,
  work real, school real, "out" real, away_gold_camp real, car_trips real, moped_trips real, bus_passenger_trips real,
  PRIMARY KEY (run_id, date, district, hour)
);

-- OpenStreetMap buildings (population/osm_buildings_sur.csv: centre and footprint) for the 3D map
CREATE TABLE IF NOT EXISTS buildings (
  lon real NOT NULL, lat real NOT NULL, area_m2 real NOT NULL, kind text
);
