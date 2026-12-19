import { Injectable, computed, effect, inject, linkedSignal, signal, untracked } from '@angular/core';
import { HttpClient, HttpResourceRef, httpResource } from '@angular/common/http';
import { firstValueFrom } from 'rxjs';
import { AreaRow, DayType, HourlyRow, IncomeBin, NationalRow, Run, Scenario, SectorRow, SimEvent, TrendRow } from './models';
import { EventsService } from './events.service';
import { areaDomain, hourlyValue, metricByKey, sortPeriods } from './metrics';
import { BikeLevel, DEST_KINDS, TrafficSummary } from './destinations';
import { HouseholdDay } from './cars';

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

/** milliseconds per step when playing years and hours, by speed */
export const YEAR_MS = { slow: 5000, normal: 2500, fast: 1000 };
export const HOUR_MS = { slow: 3000, normal: 1500, fast: 600 };
export const MONTH_MS = { slow: 3000, normal: 1500, fast: 600 };
import { GoldPolicy, GoldResult, HG_METRIC, withMercury } from './gold';

/** All app state as signals. Data follows the selection automatically (httpResource re-fetches when inputs change). */
@Injectable({ providedIn: 'root' })
export class Store {
  private readonly http = inject(HttpClient);
  private readonly events = inject(EventsService);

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
  readonly weather = signal<'dry' | 'rain'>('dry');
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
    () => (this.runId() && this.periods().length ? { url: `/api/runs/${this.runId()}/areas`, params: { period: this.period() } } : undefined),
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
    () => (this.runId() && this.periods().length ? { url: `/api/runs/${this.runId()}/hourly`, params: { period: this.period(), day_type: this.dayType(), month: this.month() } } : undefined),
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
  readonly traffic = httpResource<TrafficSummary | null>(
    () => (this.runId() && this.hasHourly() ? { url: `/api/runs/${this.runId()}/traffic`, params: { period: this.period(), day_type: this.dayType(), hour: this.hour(), bike: this.bike(), month: this.trafficMonth(), weather: this.weather() } } : undefined),
    { defaultValue: null },
  );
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

  /** one step of the clock: the next hour, and after 23:00 the next year when playing years */
  tick(): void {
    // wait until the map, charts and jams show the time on the timeline before moving on
    if (untracked(this.areas.isLoading) || untracked(this.hourly.isLoading) || untracked(this.traffic.isLoading)) return;
    if (!untracked(this.hasHourly)) { this.stepPeriod(); return; }    // a run with yearly results only
    const zoom = untracked(this.zoom);
    if (zoom === 'years') { this.stepMonth(); return; }
    const h = (untracked(this.hour) + 1) % 24;
    if (h === 12) this.prefetchNext();
    this.hour.set(h);
    if (h === 0 && zoom === 'year') this.stepMonth();
  }

  /** next month; after December the next year */
  stepMonth(): void {
    const m = untracked(this.month) % 12 + 1;
    this.month.set(m);
    if (m === 1) this.stepPeriod();
  }

  /** where the clock goes after this day: the same hour of the next month (zoom 'year') */
  private nextTime(): { period: string; month: number } {
    const ps = this.periods(), i = ps.indexOf(this.period()), m = this.month();
    return m === 12 ? { period: ps[(i + 1) % ps.length], month: 1 } : { period: this.period(), month: m + 1 };
  }

  /** start the next month's traffic in the background, so the change does not wait for it */
  private prefetchNext(): void {
    if (!this.runId() || untracked(this.zoom) !== 'year') return;
    const next = this.nextTime();
    const q = new URLSearchParams({ period: next.period, month: String(next.month), day_type: this.dayType(), hour: '0', bike: this.bike() });
    void fetch(`/api/runs/${this.runId()}/traffic?${q}`).catch(() => undefined);
  }

  /** true while the bars have moved on but the data for them is still loading */
  readonly catchingUp = computed(() => this.areas.isLoading() || this.hourly.isLoading() || this.traffic.isLoading());

  stepPeriod(): void {
    const n = this.periods().length;
    if (n) this.periodIndex.update((i) => (i + 1) % n);
  }

  /** Live update: a run finished another year, or changed status. */
  onEvent(e: SimEvent): void {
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
