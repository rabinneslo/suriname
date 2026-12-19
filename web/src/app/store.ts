import { Injectable, computed, effect, inject, linkedSignal, signal, untracked } from '@angular/core';
import { HttpClient, HttpResourceRef, httpResource } from '@angular/common/http';
import { firstValueFrom } from 'rxjs';
import { AreaRow, DayType, HourlyRow, IncomeBin, NationalRow, Run, Scenario, SectorRow, SimEvent, TrendRow } from './models';
import { EventsService } from './events.service';
import { areaDomain, hourlyValue, metricByKey, sortPeriods } from './metrics';
import { BikeLevel, DEST_KINDS, TrafficSummary } from './destinations';
import { GoldPolicy, GoldResult, HG_METRIC, withMercury } from './gold';
import { HouseholdDay } from './cars';
import { decodeTraffic } from './arrow';
import { ResponseCache } from './cache';
import { Step, When, endOfYear, hourOf, periodOf, rainy, stepForward, trafficDay, when, yearOf } from './calendar';

/**
 * A resource whose value stays on the last answer while the next one loads (a new year or day type), so the map
 * keeps its colours instead of going blank and being painted again on every step.
 */
function keepLast<T>(r: HttpResourceRef<T>, empty: T) {
  const value = linkedSignal<T | undefined, T>({
    source: () => (r.isLoading() ? undefined : r.hasValue() ? r.value() : empty),
    computation: (v, prev) => (v !== undefined ? v : prev?.value ?? empty),
  });
  return { value: value.asReadonly(), reload: () => r.reload(), isLoading: r.isLoading, ref: r };
}

/** the requests behind the map for one point in time; the resources and the clock's prefetch use the same ones (cache keys) */
export function areasReq(runId: number, period: string) {
  return { url: `/api/runs/${runId}/areas`, params: { period } };
}
/** one real date, hour by hour per district */
export function dayReq(runId: number, date: string) {
  return { url: `/api/runs/${runId}/day`, params: { date } };
}
export type Weather = 'dry' | 'rain';
export function trafficReq(runId: number, period: string, dayType: DayType, hour: number, bike: BikeLevel, month: number, weather: Weather) {
  return { url: `/api/runs/${runId}/traffic`, params: { period, day_type: dayType, hour, bike, month, weather, format: 'arrow' } };
}

/** the day's results as the server sends them: where they come from, and the rows */
export interface DayAnswer { date: string; day_type: string; source: string; simulated_date: string | null; rows: HourlyRow[]; }

/** milliseconds per step when playing, by speed */
export const STEP_MS = { slow: 3000, normal: 1500, fast: 600 };

/** All app state as signals. Data follows the selection automatically (httpResource re-fetches when inputs change). */
@Injectable({ providedIn: 'root' })
export class Store {
  private readonly http = inject(HttpClient);
  private readonly events = inject(EventsService);
  private readonly cache = inject(ResponseCache);

  // ---- selection
  readonly scenario = signal<Scenario>('oil_balanced');
  readonly metricKey = signal('median_inc_pp');
  /** the clock: hours since Thu 1 Jan 2026 00:00; date, hour, day of the week and holidays follow from it */
  readonly t = signal(hourOf(2026, 1, 1, 20));
  readonly when = computed<When>(() => when(this.t()));
  readonly hour = computed(() => this.when().hour);
  readonly month = computed(() => this.when().month);
  /** the traffic model's day (Saturdays drive like weekdays; Sundays and public holidays like Sundays) */
  readonly dayType = computed<DayType>(() => trafficDay(this.when()));
  readonly selectedArea = signal('Suriname');
  readonly showDots = signal(false);
  readonly showHouses = signal(true);
  /** households with rooftop solar (runs of the solar scenario) */
  readonly showSolar = signal(false);   // off at first: a calmer map (turn on for the solar scenarios)
  readonly basemap = signal<'none' | 'satellite' | 'streets'>('none');
  readonly showVehicles = signal(true);
  /** every home and every car at once on the graphics card (deck.gl), also zoomed out */
  readonly gpu = signal(true);
  /** 3D: a tilted map with buildings raised and the households as hexagon columns (height: households, colour: income) */
  readonly view3d = signal(false);
  /** cars: trips that start at homes of car-owning households, or spread over the roads by the traffic model's volumes */
  readonly carMode = signal<'day' | 'homes' | 'roads'>('day');
  /** household clicked on the map (its house or one of its cars) */
  readonly selectedHh = signal<number | null>(null);
  /** live numbers from the moving-traffic layer on the map */
  readonly trafficStats = signal<{ perDot: number; cars: number; mopeds: number; walkers: number; passings: number; close: number; speedFree: number; speedMixed: number; tripsHour?: number; tripPerDot?: number; tripCars?: number; day?: { driving: number; parked: number; shown: number; total: number }; fleet?: { driving: number; parked: number; home: number } } | null>(null);
  readonly roads = signal<'off' | 'network' | 'traffic' | 'jams'>('jams');
  /** schools, hospitals, offices, ... as icons on the map, and which kinds */
  readonly showDestinations = signal(false);   // off at first: a calmer map
  readonly destKinds = signal<string[]>(DEST_KINDS.map((k) => k.key));
  /** scenario: separated cycle paths (some car and moped trips switch to a bike) */
  readonly bike = signal<BikeLevel>('none');
  /** weather: 'auto' follows the calendar (heavy-rain days fall on dates each month); or every day dry, or rain */
  readonly weatherChoice = signal<'auto' | Weather>('auto');
  readonly weather = computed<Weather>(() => (this.weatherChoice() === 'auto' ? (rainy(this.when()) ? 'rain' : 'dry') : this.weatherChoice() as Weather));
  readonly playing = signal(false);
  /** what one step of play moves forward: an hour, a day, a week or a month of real time */
  readonly step = signal<Step>('hour');
  /** traffic of the date's month (computed ahead of time per month, weekday and Sunday) */
  readonly trafficMonth = computed(() => this.month());
  /** playback speed of the hour and year bars */
  readonly speed = signal<'slow' | 'normal' | 'fast'>('normal');
  /** scenario: small-scale gold and mercury, with a policy ('off' hides it) */
  readonly goldPolicy = signal<GoldPolicy>('off');

  readonly metric = computed(() => metricByKey(this.metricKey()));

  // ---- runs
  readonly scenarios = httpResource<Run[]>(() => '/api/scenarios', { defaultValue: [] });
  readonly runs = httpResource<Run[]>(() => '/api/runs', { defaultValue: [] });
  readonly run = computed(() => this.scenarios.value().find((r) => r.scenario === this.scenario()) ?? null);
  readonly runId = computed(() => this.run()?.id ?? null);

  readonly periodsRes = httpResource<string[]>(() => (this.runId() ? `/api/runs/${this.runId()}/periods` : undefined), { defaultValue: [] });
  readonly periods = computed(() => sortPeriods(this.periodsRes.value()));
  /** the run's years as hours on the clock: from 1 Jan of the first to 31 Dec 23:00 of the last */
  readonly tStart = computed(() => hourOf(yearOf(this.periods()[0] ?? 'Baseline'), 1, 1));
  readonly tEnd = computed(() => endOfYear(yearOf(this.periods()[this.periods().length - 1] ?? 'Baseline')) - 1);
  readonly period = computed(() => {
    const p = periodOf(this.when().year);
    return this.periods().includes(p) ? p : this.periods()[0] ?? 'Baseline';
  });
  readonly periodIndex = computed(() => Math.max(0, this.periods().indexOf(this.period())));

  // ---- results for the selection
  readonly areas = keepLast(httpResource<AreaRow[]>(
    () => (this.runId() && this.periods().length ? areasReq(this.runId()!, this.period()) : undefined),
    { defaultValue: [] },
  ), []);
  readonly sectors = httpResource<SectorRow[]>(
    () => (this.runId() && this.periods().length ? { url: `/api/runs/${this.runId()}/sectors`, params: { period: this.period(), area_id: this.selectedArea() } } : undefined),
    { defaultValue: [] },
  );
  readonly incomeBins = httpResource<IncomeBin[]>(
    () => (this.runId() && this.periods().length ? { url: `/api/runs/${this.runId()}/income-bins`, params: { period: this.period(), area_id: this.selectedArea() } } : undefined),
    { defaultValue: [] },
  );
  /** where the day's results come from: simulated that very date, or a day like it */
  readonly daySource = signal<{ source: string; simulated_date: string | null } | null>(null);
  readonly hourly = keepLast(httpResource<HourlyRow[]>(
    () => (this.runId() && this.periods().length ? dayReq(this.runId()!, this.when().iso) : undefined),
    { defaultValue: [], parse: (d) => { const a = d as DayAnswer; this.daySource.set({ source: a.source, simulated_date: a.simulated_date }); return a.rows; } },
  ), []);
  /** yearly national figures of the selected run (electricity, solar, prices) */
  readonly national = httpResource<NationalRow[]>(() => (this.runId() ? `/api/runs/${this.runId()}/national` : undefined), { defaultValue: [] });
  readonly trend = httpResource<TrendRow[]>(() => {
    const ids = this.scenarios.value().map((r) => r.id);
    return ids.length ? { url: '/api/trend', params: { area_id: this.selectedArea(), runs: ids.join(',') } } : undefined;
  }, { defaultValue: [] });

  /** gold and mercury for the chosen policy (also loaded when the map shows mercury) */
  readonly gold = httpResource<GoldResult | null>(() => {
    const policy = this.goldPolicy() === 'off' ? (this.metricKey() === HG_METRIC ? 'none' : null) : this.goldPolicy();
    return this.runId() && this.periods().length && policy ? { url: `/api/runs/${this.runId()}/gold`, params: { policy, period: this.period() } } : undefined;
  }, { defaultValue: null });
  /** area rows plus the mercury share per resort, district and country when the gold scenario is loaded */
  readonly mapAreas = computed(() => withMercury(this.areas.value(), this.gold.hasValue() ? this.gold.value() : null));

  // first and last year: the colour classes of a per-resort map span the whole run, so colours change with the year
  readonly areasFirst = httpResource<AreaRow[]>(
    () => (this.runId() && this.periods().length > 1 && this.period() !== this.periods()[0]
      ? { url: `/api/runs/${this.runId()}/areas`, params: { period: this.periods()[0] } } : undefined),
    { defaultValue: [] },
  );
  readonly areasLast = httpResource<AreaRow[]>(
    () => (this.runId() && this.periods().length > 1 && this.period() !== this.periods()[this.periods().length - 1]
      ? { url: `/api/runs/${this.runId()}/areas`, params: { period: this.periods()[this.periods().length - 1] } } : undefined),
    { defaultValue: [] },
  );
  /** values that set the map's colour classes: for an hourly metric every hour of the day, for a yearly one all years */
  readonly colorDomain = computed(() => {
    const m = this.metric();
    if (m.hourly) {
      const hh = new Map(this.mapAreas().filter((a) => a.level === 'district').map((a) => [a.district, a.households]));
      return this.hourly.value().map((r) => hourlyValue(r, m.key, hh.get(r.district) ?? 0));
    }
    const ok = (r: { hasValue(): boolean; value(): AreaRow[] }) => (r.hasValue() ? r.value() : []);
    // mercury comes with the gold scenario for the chosen year only
    const other = m.key === HG_METRIC ? [] : [...ok(this.areasFirst), ...ok(this.areasLast)];
    return areaDomain([...this.mapAreas(), ...other], m);
  });
  readonly areaRow = computed(() => this.mapAreas().find((a) => a.area_id === this.selectedArea()) ?? null);
  readonly nationalRow = computed(() => this.areas.value().find((a) => a.level === 'national') ?? null);
  readonly hasHourly = computed(() => this.hourly.value().length > 0);
  /** every household's trips loaded onto the roads for the chosen hour: jams, busy roads, people at destinations */
  readonly traffic = httpResource.arrayBuffer<TrafficSummary | null>(
    () => (this.runId() && this.hasHourly() ? trafficReq(this.runId()!, this.period(), this.dayType(), this.hour(), this.bike(), this.trafficMonth(), this.weather()) : undefined),
    { defaultValue: null, parse: decodeTraffic },   // binary (Arrow): a few times smaller and quicker to read
  );
  /** when the traffic resource started loading (the clock waits for it a little while) */
  private trafficSince = 0;
  private readonly trafficStart = effect(() => { if (this.traffic.isLoading()) this.trafficSince = Date.now(); });
  /** the last traffic answer, kept while the next hour loads (so the map does not flash) */
  readonly trafficNow = linkedSignal<TrafficSummary | null, TrafficSummary | null>({
    source: () => (this.traffic.hasValue() ? this.traffic.value() : null),
    computation: (v, prev) => v ?? (this.hasHourly() ? prev?.value ?? null : null),
  });
  /** household petrol over the year (all day types, short and long trips) */
  readonly fuel = httpResource<{ petrol_ml_year: number; long_share_pct: number; with_long: { car_km_year_mn: number; co2_kt_year: number }; compare: { household_survey_ml: number; eia_petrol_all_uses_ml: number } } | null>(
    () => (this.runId() && this.hasHourly() ? { url: `/api/runs/${this.runId()}/fuel`, params: { period: this.period() } } : undefined),
    { defaultValue: null },
  );
  readonly householdDay = httpResource<HouseholdDay | null>(
    () => (this.selectedHh() !== null && this.runId()
      ? { url: `/api/runs/${this.runId()}/households/${this.selectedHh()}`, params: { period: this.period(), day_type: this.dayType(), bike: this.bike(), month: this.trafficMonth() } }
      : undefined),
    { defaultValue: null },
  );
  readonly activeRuns = computed(() => this.runs.value().filter((r) => r.status === 'running' || r.status === 'queued'));

  /** district of the selected area ('' for the whole country) */
  readonly selectedDistrict = computed(() => {
    const a = this.selectedArea();
    if (a === 'Suriname') return '';
    const row = this.areas.value().find((r) => r.area_id === a);
    return row?.district || a.split('/')[0];
  });

  private timer?: ReturnType<typeof setInterval>;

  constructor() {
    // keep the date when switching scenario; keep it inside the run's years
    effect(() => {
      if (!this.periods().length) return;
      const t = untracked(this.t), a = this.tStart(), b = this.tEnd();
      if (t < a || t > b) this.t.set(Math.min(b, Math.max(a, t)));
    });
    // a new speed restarts the timer
    effect(() => {
      clearInterval(this.timer);
      if (!this.playing()) return;
      this.timer = setInterval(() => this.tick(), STEP_MS[this.speed()]);
    });
    this.events.on((e) => this.onEvent(e));
  }

  /** one step of the clock forward in real time, then fetch the step after it while this one shows */
  tick(): void {
    // wait until the map, charts and jams show the time on the timeline before moving on; jams that are still being
    // computed (the first time for a year or month, before the traffic service got to it) hold the clock 3 s at most
    const trafficWaiting = untracked(this.traffic.isLoading) && Date.now() - this.trafficSince < 3000;
    if (untracked(this.areas.isLoading) || untracked(this.hourly.isLoading) || trafficWaiting) return;
    untracked(() => {
      const next = this.nextT(this.t());
      this.t.set(next);
      this.prefetch(this.nextT(next));
    });
  }

  /** where the clock goes from t: one step forward (a year at a time when the run has yearly results only); after the
   * last year it starts again at the first */
  nextT(t: number): number {
    const w = when(t);
    let n = this.hasHourly() ? stepForward(t, this.step()) : hourOf(w.year + 1, w.month, Math.min(w.day, 28), w.hour);
    if (n > this.tEnd()) n = this.tStart() + w.hour;
    return n;
  }

  /** start the requests for a coming step, so the clock does not wait for them (answers land in ResponseCache) */
  prefetch(t: number): void {
    const runId = this.runId();
    if (!runId) return;
    const w = when(t), period = periodOf(w.year);
    const reqs = [areasReq(runId, period)];
    if (this.hasHourly()) {
      reqs.push(dayReq(runId, w.iso) as never);
      const weather: Weather = this.weatherChoice() === 'auto' ? (rainy(w) ? 'rain' : 'dry') : this.weatherChoice() as Weather;
      const tr = trafficReq(runId, period, trafficDay(w), w.hour, this.bike(), w.month, weather);
      this.http.get(tr.url, { params: tr.params, responseType: 'arraybuffer' }).subscribe({ error: () => undefined });
    }
    for (const r of reqs) this.http.get(r.url, { params: r.params }).subscribe({ error: () => undefined });
  }

  /** jump to the first hour of a year (the year bar) */
  goToYear(period: string): void {
    const w = this.when();
    this.t.set(hourOf(yearOf(period), w.month, Math.min(w.day, 28), w.hour));
  }

  /** true while the bars have moved on but the data for them is still loading */
  readonly catchingUp = computed(() => this.areas.isLoading() || this.hourly.isLoading() || this.traffic.isLoading());


  /** Live update: a run finished another year, or changed status. */
  onEvent(e: SimEvent): void {
    this.cache.dropRun(e.run_id);
    this.runs.reload();
    if (e.kind === 'status') {
      this.scenarios.reload();
      return;
    }
    if (e.kind === 'period') {
      if (!this.scenarios.value().some((r) => r.id === e.run_id)) this.scenarios.reload();
      if (e.run_id === this.runId()) {
        this.periodsRes.reload();
        this.trend.reload();
        this.national.reload();
      }
    }
    if (e.kind === 'hourly' && e.run_id === this.runId() && e.period === this.period()) this.hourly.reload();
  }

  async startRun(scenario: Scenario, hours: Run['hours'], years: string): Promise<Run> {
    const run = await firstValueFrom(this.http.post<Run>('/api/runs', { scenario, hours, years }));
    this.runs.reload();
    return run;
  }
}
