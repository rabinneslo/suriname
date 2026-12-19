import { Injectable, computed, effect, inject, linkedSignal, signal, untracked } from '@angular/core';
import { HttpClient, httpResource } from '@angular/common/http';
import { firstValueFrom } from 'rxjs';
import { AreaRow, DayType, HourlyRow, IncomeBin, Run, Scenario, SectorRow, SimEvent, TrendRow } from './models';
import { EventsService } from './events.service';
import { metricByKey, sortPeriods } from './metrics';
import { BikeLevel, DEST_KINDS, TrafficSummary } from './destinations';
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
  readonly dayType = signal<DayType>('weekday');
  readonly selectedArea = signal('Suriname');
  readonly showDots = signal(false);
  readonly showHouses = signal(true);
  readonly basemap = signal<'none' | 'satellite' | 'streets'>('none');
  readonly showVehicles = signal(true);
  /** cars: trips that start at homes of car-owning households, or spread over the roads by the traffic model's volumes */
  readonly carMode = signal<'homes' | 'roads'>('homes');
  /** live numbers from the moving-traffic layer on the map */
  readonly trafficStats = signal<{ perDot: number; cars: number; mopeds: number; walkers: number; passings: number; close: number; speedFree: number; speedMixed: number; tripsHour?: number; tripPerDot?: number; tripCars?: number } | null>(null);
  readonly roads = signal<'off' | 'network' | 'traffic' | 'jams'>('jams');
  /** schools, hospitals, offices, ... as icons on the map, and which kinds */
  readonly showDestinations = signal(true);
  readonly destKinds = signal<string[]>(DEST_KINDS.map((k) => k.key));
  /** scenario: separated cycle paths (some car and moped trips switch to a bike) */
  readonly bike = signal<BikeLevel>('none');
  /** scenario: small-scale gold and mercury, with a policy ('off' hides it) */
  readonly goldPolicy = signal<GoldPolicy>('off');
  readonly playing = signal(false);
  readonly hourPlaying = signal(false);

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
  readonly areas = httpResource<AreaRow[]>(
    () => (this.runId() && this.periods().length ? { url: `/api/runs/${this.runId()}/areas`, params: { period: this.period() } } : undefined),
    { defaultValue: [] },
  );
  readonly sectors = httpResource<SectorRow[]>(
    () => (this.runId() && this.periods().length ? { url: `/api/runs/${this.runId()}/sectors`, params: { period: this.period(), area_id: this.selectedArea() } } : undefined),
    { defaultValue: [] },
  );
  readonly incomeBins = httpResource<IncomeBin[]>(
    () => (this.runId() && this.periods().length ? { url: `/api/runs/${this.runId()}/income-bins`, params: { period: this.period(), area_id: this.selectedArea() } } : undefined),
    { defaultValue: [] },
  );
  readonly hourly = httpResource<HourlyRow[]>(
    () => (this.runId() && this.periods().length ? { url: `/api/runs/${this.runId()}/hourly`, params: { period: this.period(), day_type: this.dayType() } } : undefined),
    { defaultValue: [] },
  );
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

  readonly areaRow = computed(() => this.mapAreas().find((a) => a.area_id === this.selectedArea()) ?? null);
  readonly nationalRow = computed(() => this.areas.value().find((a) => a.level === 'national') ?? null);
  readonly hasHourly = computed(() => this.hourly.value().length > 0);
  /** every household's trips loaded onto the roads for the chosen hour: jams, busy roads, people at destinations */
  readonly traffic = httpResource<TrafficSummary | null>(
    () => (this.runId() && this.hasHourly() ? { url: `/api/runs/${this.runId()}/traffic`, params: { period: this.period(), day_type: this.dayType(), hour: this.hour(), bike: this.bike() } } : undefined),
    { defaultValue: null },
  );
  /** the last traffic answer, kept while the next hour loads (so the map does not flash) */
  readonly trafficNow = linkedSignal<TrafficSummary | null, TrafficSummary | null>({
    source: () => (this.traffic.hasValue() ? this.traffic.value() : null),
    computation: (v, prev) => v ?? (this.hasHourly() ? prev?.value ?? null : null),
  });
  readonly activeRuns = computed(() => this.runs.value().filter((r) => r.status === 'running' || r.status === 'queued'));

  /** district of the selected area ('' for the whole country) */
  readonly selectedDistrict = computed(() => {
    const a = this.selectedArea();
    if (a === 'Suriname') return '';
    const row = this.areas.value().find((r) => r.area_id === a);
    return row?.district || a.split('/')[0];
  });

  private timer?: ReturnType<typeof setInterval>;
  private hourTimer?: ReturnType<typeof setInterval>;

  constructor() {
    // keep the year when switching scenario; clamp when a run has fewer periods
    effect(() => {
      const n = this.periods().length;
      const i = untracked(this.periodIndex);
      if (n && i > n - 1) this.periodIndex.set(n - 1);
    });
    effect(() => {
      if (this.playing()) {
        this.timer = setInterval(() => this.stepPeriod(), 1200);
      } else clearInterval(this.timer);
    });
    effect(() => {
      if (this.hourPlaying()) {
        this.hourTimer = setInterval(() => this.hour.update((h) => (h + 1) % 24), 700);
      } else clearInterval(this.hourTimer);
    });
    this.events.on((e) => this.onEvent(e));
  }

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
