# Suriname household simulation

An agent-based model of Suriname's 171,715 households (Census 2024) and what oil money from 2028 does to incomes,
poverty, jobs, electricity and traffic, with a live map.

```
browser (Angular 22 + MapLibre + D3)
   │  /api/*  REST, GeoJSON, vector tiles        /api/events  Server-Sent Events
   ▼
web (nginx) ──► api (FastAPI) ──► db (PostgreSQL 17 + PostGIS)
                     ▲  LISTEN sim_events            ▲  results per year / hour
                     └──────────── NOTIFY ───────────┤
                                            worker (Python: Polars + numba)
                                            builds the population, seeds the map,
                                            runs queued scenarios year by year
```

* **db**: borders (OCHA COD admin-2), roads (OpenStreetMap), one row per household, runs and their results.
* **worker**: on an empty database it builds the synthetic population (about 2 minutes, deterministic), loads it and
  queues the three default scenarios. It then takes runs from the queue (`FOR UPDATE SKIP LOCKED`), runs `sim/sim.py`,
  and stores every finished year as soon as the model reports it, with a `NOTIFY` so the browser updates live.
  The model stays in Python for now; the hourly loop is a candidate for a Rust rewrite once the rules are stable.
  The worker is its own service with a fixed contract (runs table in, result tables + notifications out), so it can be
  swapped without touching the API or the app.
* **api**: runs, results per period, trends across scenarios, GeoJSON borders, Mapbox vector tiles of households and
  roads straight from PostGIS (`ST_AsMVT`), and `/api/events` for live updates. It also holds the traffic model
  (`api/app/network.py`, `traffic.py`): every household gets fixed destinations (a workplace that fits its main earner's
  sector, a school, a shop, a clinic, a government office: OpenStreetMap buildings, chosen by size and distance), the
  run's car and moped trips per district and hour go there over the quickest route, and vehicles per hour against road
  capacity show busy roads and jams (`/api/runs/{id}/traffic?hour=7`). The first request for a year takes about 10 s.
  `&bike=main|all` is the cycle-path scenario (`api/app/bikes.py`): by trip length and how much of the route gets a
  separated path, some car and moped trips switch to a bike; the rest is routed again, and the new cyclists' health
  gain (WHO HEAT), fuel and CO2 saved are reported.
  `/api/runs/{id}/gold?policy=none|retorts|processing|ban` is the gold-mining and mercury scenario (`api/app/gold.py`):
  small-scale miners (calibrated to 15,000; the census finds about 6,650), gold, mercury released (88 t a year today),
  forest cleared and muddy rivers, mercury in river fish (with a lag), health in interior villages that eat that fish
  (high hair mercury, children's IQ, people needing care) and the government budget (small-scale gold royalties, health
  care, the policy's cost). Every assumption is listed at the top of the module and returned with the answer.
* **web**: map coloured by resort (per year) or district (per hour), year bar and hour bar with play, trend per scenario,
  day profile, income histogram, sectors, resort ranking, and a form to start new runs. Roads coloured by how busy they
  are each hour, a list of the worst jams, and schools, hospitals, government, offices, shops, ports and mines as icons
  (with the people there this hour).

## Run it

```bash
cp .env.example .env            # optional: change ports or the default runs
docker compose up -d --build
open http://localhost:8080
```

The first start builds the population and then simulates three scenarios (2027-2035, hours sampled 3 days a month);
the map shows each year as it is finished. `docker compose logs -f worker` shows progress.
Start more runs from the app (or `POST /api/runs {"scenario": "oil_balanced", "hours": "full", "years": "2027-2035"}`).
`docker compose down -v` wipes the database and starts over. After `data/roads.geojson` or `data/destinations.geojson` changes: `docker compose run --rm worker python -m worker reload-roads`.
`python scripts/fetch_destinations.py` downloads the destinations from OpenStreetMap again.
If port 8080 is taken on your machine, set `WEB_PORT` in `.env` (for example 8090).

On Apple Silicon the PostGIS image runs as amd64 under emulation (there is no arm64 image); the other services are native.
The repository uses SHA-256 object format: clone with a recent git (2.42+).

Behind a TLS-inspecting proxy, copy `docker-compose.override.example.yml` to `docker-compose.override.yml` and point it at
the proxy's CA certificate.

## Tests

```bash
docker compose up -d db                                          # tests use a real PostGIS
export DATABASE_URL=postgresql://sim:sim@localhost:5432/sim
(cd worker && pip install -r requirements-dev.txt && pytest -q)  # transform + queue + storage
(cd api && pip install -r requirements-dev.txt && pytest -q)     # validation + endpoints + tiles
(cd web && npm ci && npm run test:unit)                          # Vitest: metrics, store, live events, charts, app
docker compose up -d --build && (cd web && docker run --rm --network host --ipc=host -v "$PWD":/web -w /web mcr.microsoft.com/playwright:v1.57.0-noble npx playwright test)   # end-to-end
```

GitHub Actions (`.github/workflows/ci.yml`) runs all of these on every pull request.

## Layout

| folder | what |
| --- | --- |
| `population/` | synthetic population builder (census tables, OSM buildings, COD borders) |
| `sim/sim.py` | the yearly economy + hourly activity model (`--progress` streams finished years as JSON lines) |
| `worker/` | seeding, run queue, storing results |
| `api/` | FastAPI app |
| `db/init/` | database schema |
| `web/` | Angular app, unit tests (`src/**/*.spec.ts`) and Playwright tests (`e2e/`) |
| `data/` | static map layers (all OSM roads with modelled traffic per day, trip destinations from OSM, disputed Tigri area) |
| `scripts/` | `fetch_destinations.py`: schools, hospitals, offices, shops, ports, mines from OpenStreetMap |

Model assumptions (oil revenue path, wages, trip rates) are guesses documented in `sim/sim.py` and the project's design doc.
