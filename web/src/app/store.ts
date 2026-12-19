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

/** a point on the timeline: what one step of the clock shows */
export interface TimePoint { period: string; month: number; hour: number; }

/** the requests behind the map for one point in time; the resources and the clock's prefetch use the same ones (cache keys) */
export function areasReq(runId: number, period: string) {
  return { url: `/api/runs/${runId}/areas`, params: { period } };
}
export function hourlyReq(runId: number, period: string, dayType: DayType, month: number) {
  return { url: `/api/runs/${runId}/hourly`, params: { period, day_type: dayType, month } };
}
export type Weather = 'dry' | 'rain';
export function trafficReq(runId: number, period: string, dayType: DayType, hour: number, bike: BikeLevel, month: number, weather: Weather) {
  return { url: `/api/runs/${runId}/traffic`, params: { period, day_type: dayType, hour, bike, month, weather, format: 'arrow' } };
}

/**
 * Where the clock goes from `t`: month by month over the years ('years'), hour by hour on into the next month and
 * year ('year'), or the 24 hours of one day round and round ('day'). Runs without hourly results step a year at a time.
 */
export function nextTime(t: TimePoint, periods: string[], zoom: 'years' | 'year' | 'day', hourly: boolean): TimePoint {
  const i = Math.max(0, periods.indexOf(t.period));
  const nextPeriod = periods.length ? periods[(i + 1) % periods.length] : t.period;
  if (!hourly) return { ...t, period: nextPeriod };
  if (zoom === 'years') return t.month === 12 ? { ...t, period: nextPeriod, month: 1 } : { ...t, month: t.month + 1 };
  const hour = (t.hour + 1) % 24;
  if (hour !== 0 || zoom === 'day') return { ...t, hour };
  return t.month === 12 ? { period: nextPeriod, month: 1, hour } : { ...t, month: t.month + 1, hour };
}

/** milliseconds per step when playing years and hours, by speed */
export const YEAR_MS = { slow: 5000, normal: 2500, fast: 1000 };
export const HOUR_MS = { slow: 3000, normal: 1500, fast: 600 };
export const MONTH_MS = { slow: 3000, normal: 1500, fast: 600 };

/** All app state as signals. Data follows the selection automatically (httpResource re-fetches when inputs change). */
@Injectable({ providedIn: 'root' })
export class Store {
  private readonly http = inject(HttpClient);
  private readonly events = inject(EventsService);
  private readonly cache = inject(ResponseCache);

  // ---- selection
  readonly scenario = signal<Scenario>('oil_balanced');
  readonly metricKey = signal('median_inc_pp');
  readonly periodIndex = signal(0);
  readonly hour = signal(20);
  /** month 1-12 of the chosen year (the hourly results differ by month: heat, school holidays, sunshine) */
  readonly month = signal(1);
  readonly dayType = signal<DayType>('weekday');
  readonly selectedArea = signal('Suriname');
  readonly showDots = signal(false);
  readonly showHouses = signal(true);
  /** households with rooftop solar (runs of the solar scenario) */
  readonly showSolar = signal(true);
  readonly basemap = signal<'none' | 'satellite' | 'streets'>('none');
  readonly showVehicles = signal(true);
  /** cars: trips that start at homes of car-owning households, or spread over the roads by the traffic model's volumes */
  readonly carMode = signal<'day' | 'homes' | 'roads'>('day');
  /** household clicked on the map (its house or one of its cars) */
  readonly selectedHh = signal<number | null>(null);
  /** live numbers from the moving-traffic layer on the map */
  readonly trafficStats = signal<{ perDot: number; cars: number; mopeds: number; walkers: number; passings: number; close: number; speedFree: number; speedMixed: number; tripsHour?: number; tripPerDot?: number; tripCars?: number; day?: { driving: number; parked: number; shown: number; total: number } } | null>(null);
  readonly roads = signal<'off' | 'network' | 'traffic' | 'jams'>('jams');
  /** schools, hospitals, offices, ... as icons on the map, and which kinds */
  readonly showDestinations = signal(true);
  readonly destKinds = signal<string[]>(DEST_KINDS.map((k) => k.key));
  /** scenario: separated cycle paths (some car and moped trips switch to a bike) */
  readonly bike = signal<BikeLevel>('none');
  /** scenario: heavy rain in the morning and afternoon rush, low streets flood */
  readonly weather = signal<Weather>('dry');
  /**
   * one clock for the hour and year bars: 'day' loops the hours of the chosen year; 'years' runs through each year's
   * day hour by hour and then moves on to the next year (years only, when the run has no hourly results)
   */
  readonly playing = signal(false);
  /**
   * the timeline's zoom, which is also what play steps through:
   * 'years' month by month over all years (same hour), 'year' hour by hour through every month of the year and on
   * into the next year, 'day' the 24 hours of the chosen month, round and round
   */
  readonly zoom = signal<'years' | 'year' | 'day'>('years');
  /** traffic for the chosen month, or for the average day of the year when stepping month by month (10 s a month) */
  readonly trafficMonth = computed(() => (this.zoom() === 'years' ? 0 : this.month()));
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
  readonly period = computed(() => this.periods()[Math.min(this.periodIndex(), Math.max(0, this.periods().length - 1))] ?? 'Baseline');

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
  readonly hourly = keepLast(httpResource<HourlyRow[]>(
    () => (this.runId() && this.periods().length ? hourlyReq(this.runId()!, this.period(), this.dayType(), this.month()) : undefined),
    { defaultValue: [] },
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
    // keep the year when switching scenario; clamp when a run has fewer periods
    effect(() => {
      const n = this.periods().length;
      const i = untracked(this.periodIndex);
      if (n && i > n - 1) this.periodIndex.set(n - 1);
    });
    // a new speed restarts the timer
    effect(() => {
      clearInterval(this.timer);
      if (!this.playing()) return;
      const yearly = !this.hasHourly();
      this.timer = setInterval(() => this.tick(), yearly ? YEAR_MS[this.speed()] : this.zoom() === 'years' ? MONTH_MS[this.speed()] : HOUR_MS[this.speed()]);
    });
    this.events.on((e) => this.onEvent(e));
  }

  /** one step of the clock (see nextTime), then fetch the step after it while this one shows */
  tick(): void {
    // wait until the map, charts and jams show the time on the timeline before moving on; jams that are still being
    // computed (the first time for a year or month, before the traffic service got to it) hold the clock 3 s at most
    const trafficWaiting = untracked(this.traffic.isLoading) && Date.now() - this.trafficSince < 3000;
    if (untracked(this.areas.isLoading) || untracked(this.hourly.isLoading) || trafficWaiting) return;
    untracked(() => {
      const now = this.now();
      const next = nextTime(now, this.periods(), this.zoom(), this.hasHourly());
      this.goTo(next);
      this.prefetch(nextTime(next, this.periods(), this.zoom(), this.hasHourly()));
    });
  }

  /** the point on the timeline that is showing */
  now(): TimePoint { return { period: this.period(), month: this.month(), hour: this.hour() }; }

  private goTo(t: TimePoint): void {
    const i = this.periods().indexOf(t.period);
    if (i >= 0) this.periodIndex.set(i);
    this.month.set(t.month);
    this.hour.set(t.hour);
  }

  /** start the requests for a coming step, so the clock does not wait for them (answers land in ResponseCache) */
  prefetch(t: TimePoint): void {
    const runId = this.runId();
    if (!runId) return;
    const hourly = this.hasHourly();
    const reqs = [areasReq(runId, t.period)];
    if (hourly) {
      reqs.push(hourlyReq(runId, t.period, this.dayType(), t.month) as never);
      const tr = trafficReq(runId, t.period, this.dayType(), t.hour, this.bike(), this.zoom() === 'years' ? 0 : t.month, this.weather());
      this.http.get(tr.url, { params: tr.params, responseType: 'arraybuffer' }).subscribe({ error: () => undefined });
    }
    for (const r of reqs) this.http.get(r.url, { params: r.params }).subscribe({ error: () => undefined });
  }

  /** next month; after December the next year */
  stepMonth(): void {
    const m = untracked(this.month) % 12 + 1;
    this.month.set(m);
    if (m === 1) this.stepPeriod();
  }

  /** true while the bars have moved on but the data for them is still loading */
  readonly catchingUp = computed(() => this.areas.isLoading() || this.hourly.isLoading() || this.traffic.isLoading());

  stepPeriod(): void {
    const n = this.periods().length;
    if (n) this.periodIndex.update((i) => (i + 1) % n);
  }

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
