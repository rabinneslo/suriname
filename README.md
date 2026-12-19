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
  The hourly day loop runs in Rust (`sim/core`, PyO3, parallel over households; about 7x faster than numba): a year
  with every hour takes ~7 s instead of ~47 s. `sim/kernel.py` is the same loop in numba (`SIM_CORE=numba`); both draw
  the same random numbers per household, and `worker/tests/test_core.py` checks they give the same day.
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
  `/api/runs/{id}/cars?bbox=…` gives every car of the households in view a day plan (`api/app/cars.py`: home-based
  tours from the same hourly trips, parked at the destination in between); `/api/runs/{id}/households/{hh_id}` is one
  household with its destinations and its cars' day. Zoomed in, the map draws every car one to one.
  `/api/runs/{id}/gold?policy=none|retorts|processing|ban` is the gold-mining and mercury scenario (`api/app/gold.py`):
  small-scale miners (calibrated to 15,000; the census finds about 6,650), gold, mercury released (88 t a year today),
  forest cleared and muddy rivers, mercury in river fish (with a lag), health in interior villages that eat that fish
  (high hair mercury, children's IQ, people needing care) and the government budget (small-scale gold royalties, health
  care, the policy's cost). Every assumption is listed at the top of the module and returned with the answer.
* **traffic**: computes every finished run's traffic ahead of time (`api/app/precompute.py`, 4 processes; set
  `TRAFFIC_WORKERS`): for every year the average weekday and Sunday, then every month, plus the year's petrol, stored in
  `traffic_cache` / `fuel_cache` (vehicles per hour per road edge, uint16, xz: ~200 kB a day). The api reads them from
  there; rain and cycle-path variants are computed the first time someone asks and then stored too.
* **web**: map coloured by resort (per year) or district (per hour), one timeline (all years month by month, one year
  hour by hour, or one day) with play, trend per scenario,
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

### Electricity and rooftop solar (`sim/power.py`)

* **Calibration**: every household's kWh is scaled so households on the grid buy 47% (IDB: 46-48%) of about 1,520 GWh of
  sales in 2026 (290 MW peak, load factor 0.68, 12% losses), about 715 GWh. Business use (about 805 GWh, +3% a year) has an
  assumed day shape. With these, the 2026 system peak comes out at about 280 MW (EAS: 280-290 MW) and the shortfall
  against 210 MW firm capacity at about 120 MW in 2030 (government: 120-140 MW).
* **Scenario `oil_balanced_solar`**: as `oil_balanced`, plus owner-occupiers of a house on the grid buy panels by income
  rank: by 2035 about 37% of the top tenth, 20% around the 85th percentile, hardly any below the 75th. Systems cover 80%
  of the household's yearly use (2-10 kWp, 1,400 kWh/kWp). Panels already counted in the census (2 kWp) are in every scenario.
* **Tariffs**: the blocks, basistarief and teruglevertarief (115%) of S.B. 2024 no. 41 and the subjectsubsidie of
  S.B. 2024 no. 42. `--tariff` picks the main design (decree_115, net_metering, net_billing); the others are reported too.
* **Money**: EBS loses the bill difference and saves the fuel it no longer burns (USD 0.13/kWh); today's tariffs are below
  that, so solar lowers the state's cost. Under cost-recovery tariffs (average cost USD 0.15/kWh) the gap is spread over
  all kWh still sold: `cost_recovery_price_rise_pct`.
* **Scenario `oil_balanced_solar_battery`**: as the solar scenario, and every new solar household also has a 10 kWh / 5 kW
  battery (USD 450/kWh) that stores the panels' surplus. `--battery-mode grid` (default): an EBS programme empties it
  evenly over 17:00-21:00, also into the grid. `--battery-mode own`: it only covers the house's own evening use. Owners
  gain nothing on their bill under any of the three designs (surplus already earns the tariff or more), so batteries
  need such a programme or a time-of-use tariff.
* All results per year are in `national_results` (and `/api/runs/{id}/national`); households with panels in `run_solar`.

Zoomed out, every home and every car in the country is drawn at once on the graphics card (deck.gl over MapLibre):
`/api/geo/households.arrow` and `/api/runs/{id}/fleet` (every car's tours for the day; ~2 MB) give the browser what it
needs to place all ~140,000 cars at home, driving or parked for any minute. Zoomed in, every car follows its real route.

3D (a checkbox under Traffic): the map tilts and turns; zoomed out the households stand as hexagon columns (height: how
many live there, colour: income per person), zoomed in the ~282,000 OpenStreetMap buildings are raised by a guessed
height (`/api/geo/buildings.arrow`; one storey for most homes, more for big buildings and flats).

Big answers go to the browser as Apache Arrow (`format=arrow` on `/traffic` and `/cars`): road loads and car routes
as typed columns, the rest as JSON in the metadata; about 40% smaller than JSON for the cars, and read without parsing.

## Taxes and the state budget (`sim/budget.py`)

Households pay wage and income tax (the law's schedule: tax-free SRD 108,000 a year, then 8 / 18 / 28 / 38%), VAT (10%)
and fuel excise; the state pays wages, AOV, child allowance, assistance and the electricity subsidy, and interest. 2026
starts at the budget law (Wet Staatsbegroting 2026); later years move with the households and the oil money. Extra tax
revenue the oil boom brings in (compared with no oil, a year later) is spent the same way as the oil money. The budget
lines are in the national results (`budget_*`) and on the Overview tab. How the model compares with official figures:
[docs/validation.md](docs/validation.md).

## One set of numbers across the models

* **Car trips.** The household simulation (`sim/sim.py`) makes about 290,000 car trips on a weekday in 2026; the
  traffic model loads exactly those onto the roads, plus 20% for lorries, buses and taxis. The first traffic model (the
  `daily_vehicles` in `data/roads.geojson` and `car_trips_in` in `data/zones.csv`) had about 478,000. Its volumes are
  no longer shown: 'Vehicles per day' and the moving traffic come from the household model of the chosen run and time;
  its zones only weigh where 'other workplaces' are. Check: the Jules Wijdenbosch bridge gets about 24,600 vehicles a
  day in the household model; press reports say about 26,800.
* **Small-scale gold miners.** 4,500 in the simulation's private households, 2,100 in gold-field camps (6,650 in the
  census), and 15,000 in the gold scenario: the rest (about 8,400) are not counted by the census (mostly foreign
  garimpeiros). Only the census miners earn household income in the simulation.
* **Fuel.** The traffic model now also has long trips (30 km+, to family in the districts, the beach, the interior:
  0.05 a car on a weekday, 0.25 on a Sunday, GUESS) and counts the whole year (250 weekdays, 52 Saturdays between a
  weekday and a Sunday, 63 Sundays and holidays). Household cars then drive about 1.7 billion km a year (13,000 km a car)
  and burn about 164 million litres of petrol at 9 l/100 km (`/api/runs/{id}/fuel`); before, with weekday short trips
  only, it was 87. For comparison: households report about 237 million litres (survey spending), and Suriname uses about
  262 million litres of petrol a year in all (EIA, 2023), including taxis, boats, generators and gold-field machines.
  With long trips the Wijdenbosch bridge gets about 29,000 vehicles a day (press: about 26,800).
* **Rain.** `weather=rain` (traffic, trips, cars, road volumes): heavy showers in the morning and afternoon rush (6-9 and
  14-18), every road loses 15% capacity, and the low minor streets of North Paramaribo and the old centre flood (half
  capacity, 40% speed). About 1-6 such days a month (most in May-June). GUESSES until there is a flood map of the city.
* **Population growth** (`sim/demography.py`, on by default; `--demography off` gives the old weights by district).
  Every person gets a year older each year; babies are born (17.3 per 1,000) and people die (6.65 per 1,000), scaled to
  Suriname's 2023 rates with the usual age patterns; about 1,000 people emigrate a year (net, mostly young adults, and
  a few whole households); grown children leave home with their partner and children and start a household, a third of
  them in the growing suburbs (Wanica, Para, Commewijne). AOV, child allowance, the poverty line and electricity follow
  the household's people; at 65 half of the workers retire and a young person in the district takes the job.
  Result (oil, half saved): 627,000 people in 2026, 673,000 in 2035 (+0.8% a year), households +1.4% a year, people
  60+ from 14% to 17%. New households are in the results per resort but not on the map (the map shows 2026's homes).
