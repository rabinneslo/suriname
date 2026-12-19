import { DecimalPipe } from '@angular/common';
import { ChangeDetectionStrategy, Component, computed, inject, signal, viewChild } from '@angular/core';
import * as d3 from 'd3';
import { Store } from './store';
import { EventsService } from './events.service';
import { MapView } from './map';
import { BarChart, Bar } from './charts/bar-chart';
import { Histogram } from './charts/histogram';
import { LineChart, Series } from './charts/line-chart';
import { colorClasses, AREA_METRICS, HOURLY_METRICS, SCENARIO_COLOR, SCENARIO_LABEL, formatValue, hourlyValue, periodLabel, sumHourly } from './metrics';
import { Run, Scenario } from './models';
import { POWER_COLORS, peakSeries, powerStats, powerYears, priceStats, rowFor, verdict } from './power';
import { BIKE_LEVELS, DEST_KINDS, TrafficHour } from './destinations';
import { CarPlan, dayLines } from './cars';
import { GOLD_POLICIES, GoldPolicy, GoldYear, HG_METRIC } from './gold';

@Component({
  selector: 'app-root',
  imports: [MapView, BarChart, Histogram, LineChart, DecimalPipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './app.html',
  styleUrl: './app.css',
})
export class App {
  protected readonly store = inject(Store);
  protected readonly events = inject(EventsService);
  protected readonly mapView = viewChild(MapView);

  protected readonly areaMetrics = AREA_METRICS;
  protected readonly hourlyMetrics = HOURLY_METRICS;
  protected readonly scenarioIds: Scenario[] = ['no_oil', 'oil_balanced', 'oil_spend_more', 'oil_balanced_solar', 'oil_balanced_solar_battery'];
  protected readonly scenarioLabel = SCENARIO_LABEL;
  protected readonly periodLabel = periodLabel;
  protected readonly hours = Array.from({ length: 24 }, (_, i) => i);
  protected readonly Math = Math;
  protected readonly destKinds = DEST_KINDS;
  protected readonly bikeLevels = BIKE_LEVELS;
  protected readonly purposeOrder = ['work', 'school', 'shop', 'health', 'gov'];
  protected readonly purposeLabel: Record<string, string> = { work: 'Work', school: 'School', shop: 'Shop', health: 'Clinic', gov: 'Government' };
  protected carLines(c: CarPlan): string[] { return dayLines(c); }
  protected readonly String = String;
  protected readonly goldPolicies = GOLD_POLICIES;

  /** gold scenario: a value per year for today (grey) and the chosen policy */
  private goldLines(key: keyof GoldYear, scale = 1): Series[] {
    const g = this.store.gold.value();
    if (!g) return [];
    const line = (name: string, color: string, rows: GoldYear[]) => ({ name, color, points: rows.map((r) => ({ x: periodLabel(r.year === 2026 ? 'Baseline' : String(r.year)), y: Number(r[key]) * scale })) });
    return g.policy === 'none' ? [line('Today', '#ca8a04', g.today)] : [line('Today: no new policy', '#9ca3af', g.today), line(g.label, '#16a34a', g.years)];
  }
  protected readonly goldXs = computed(() => (this.store.gold.value()?.years ?? []).map((r) => (r.year === 2026 ? '2026' : String(r.year))));
  protected readonly mercurySeries = computed(() => this.goldLines('mercury_t'));
  protected readonly fishSeries = computed(() => this.goldLines('fish_mercury_idx'));
  protected readonly budgetSeries = computed(() => this.goldLines('budget_net_srd_bn'));
  /** the chosen policy's numbers for the shown year, and today's for the same year */
  protected readonly goldToday = computed(() => {
    const g = this.store.gold.value();
    return g?.today.find((r) => r.year === g.year) ?? null;
  });

  protected setGold(p: GoldPolicy): void {
    const was = this.store.goldPolicy();
    this.store.goldPolicy.set(p);
    if (p !== 'off' && was === 'off') {
      this.store.metricKey.set(HG_METRIC);
      if (!this.store.destKinds().includes('mine_gold')) this.store.destKinds.update((ks) => [...ks, 'mine_gold']);
    }
    if (p === 'off' && this.store.metricKey() === HG_METRIC) this.store.metricKey.set('median_inc_pp');
  }

  // new-run form
  protected readonly newScenario = signal<Scenario>('oil_balanced');
  protected readonly newHours = signal<Run['hours']>('sample');
  protected readonly newYears = signal('2027-2035');
  protected readonly starting = signal(false);
  protected readonly runError = signal('');

  protected readonly areaTitle = computed(() => {
    const a = this.store.selectedArea();
    if (a === 'Suriname') return 'Suriname';
    const [d, r] = a.split('/');
    return r ? `${r} (${d})` : d;
  });

  protected readonly selectedValue = computed(() => {
    const m = this.store.metric();
    if (m.hourly) {
      const row = this.dayRows().find((r) => r.hour === this.store.hour());
      return formatValue(row ? hourlyValue(row, m.key, this.dayHouseholds()) : null, m);
    }
    const row = this.store.areaRow();
    return formatValue(row ? Number(row[m.key]) : null, m);
  });

  protected readonly stats = computed(() => {
    const r = this.store.areaRow();
    if (!r) return [];
    const f = (key: string) => formatValue(Number(r[key]), AREA_METRICS.find((m) => m.key === key)!);
    return [
      ['Households', r.households.toLocaleString('en-US')],
      ['People', r.persons?.toLocaleString('en-US') ?? '–'],
      ['Median income per person', f('median_inc_pp')],
      ['Households in poverty', f('poverty_pct')],
      ['Unemployment', f('unemployment_pct')],
      ['Electricity per household', f('kwh_month')],
    ];
  });

  protected readonly sectorBars = computed<Bar[]>(() => this.store.sectors.value().map((s) => ({ label: s.sector_group, value: s.households })));

  protected readonly trendSeries = computed<Series[]>(() => {
    const m = this.store.metric();
    const key = m.hourly ? 'median_inc_pp' : m.key;
    const by = d3.group(this.store.trend.value(), (r) => r.scenario);
    return [...by].map(([sc, rows]) => ({
      name: SCENARIO_LABEL[sc] ?? sc,
      color: SCENARIO_COLOR[sc] ?? '#111827',
      points: rows.map((r) => ({ x: periodLabel(r.period), y: Number(r[key]) })),
    }));
  });
  protected readonly trendXs = computed(() => [...new Set(this.store.trend.value().map((r) => periodLabel(r.period)))].sort());
  protected readonly trendTitle = computed(() => (this.store.metric().hourly ? AREA_METRICS[0] : this.store.metric()).label);

  /** hourly rows of the selected district (or the whole country), one per hour */
  protected readonly dayRows = computed(() => {
    const d = this.store.selectedDistrict();
    const rows = this.store.hourly.value();
    return this.hours.map((h) => {
      const at = rows.filter((r) => r.hour === h && (!d || r.district === d));
      return sumHourly(at);
    }).filter((r) => r !== null);
  });
  private readonly dayHouseholds = computed(() => {
    const d = this.store.selectedDistrict();
    const areas = this.store.areas.value();
    return (d ? areas.find((a) => a.level === 'district' && a.district === d) : areas.find((a) => a.level === 'national'))?.households ?? 0;
  });
  protected readonly dayMetric = computed(() => (this.store.metric().hourly ? this.store.metric() : HOURLY_METRICS[0]));
  protected readonly daySeries = computed<Series[]>(() => {
    const m = this.dayMetric();
    return [{ name: m.label, color: '#2563eb', points: this.dayRows().map((r) => ({ x: String(r.hour), y: hourlyValue(r, m.key, this.dayHouseholds()) })) }];
  });

  // electricity and rooftop solar
  protected readonly powerColors = POWER_COLORS;
  protected readonly powerRow = computed(() => rowFor(this.store.national.value(), this.store.period()));
  protected readonly peakSeries = computed(() => peakSeries(this.store.national.value()));
  protected readonly powerYears = computed(() => powerYears(this.store.national.value()));
  protected readonly powerStats = computed(() => powerStats(this.powerRow()));
  protected readonly priceStats = computed(() => priceStats(this.powerRow()));
  protected readonly verdict = computed(() => verdict(this.powerRow()));
  protected readonly solarRun = computed(() => (this.store.national.value().at(-1)?.solar_households ?? 0) > 5000);

  protected readonly ranking = computed(() => {
    const m = this.store.metric();
    if (m.hourly) return [];
    return this.store.mapAreas().filter((a) => a.level === 'resort')
      .sort((a, b) => Number(b[m.key]) - Number(a[m.key]))
      .map((a) => ({ id: a.area_id, name: a.resort, district: a.district, value: formatValue(Number(a[m.key]), m) }));
  });

  /** colour classes of the map for the legend */
  protected readonly scaleKey = computed(() => {
    const m = this.store.metric();
    return colorClasses(this.store.colorDomain(), m).map((c) => ({ color: c.color, label: formatValue(c.from, m) }));
  });

  protected readonly MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  private yearIdx(): number { return Math.max(0, this.store.periods().indexOf(this.store.period())); }

  /** the one timeline: its range and position at the chosen zoom */
  protected readonly tl = computed(() => {
    const ps = this.store.periods(), n = Math.max(1, ps.length), y = this.yearIdx(), m = this.store.month() - 1, h = this.store.hour();
    if (this.store.zoom() === 'year') {
      return { max: 12 * 24 - 1, value: m * 24 + h, ticks: this.MONTHS.map((x, i) => (i % 2 === 0 ? x : '·')), aria: 'Month and hour of the year' };
    }
    if (this.store.zoom() === 'day') {
      return { max: 23, value: h, ticks: ['0:00', '6:00', '12:00', '18:00', '23:00'], aria: 'Hour of the day' };
    }
    return { max: n * 12 - 1, value: y * 12 + m, ticks: ps.map((p, i) => (i % 2 === 0 ? periodLabel(p) : '·')), aria: 'Year and month' };
  });

  protected slide(v: number): void {
    const z = this.store.zoom();
    if (z === 'years') {
      this.store.periodIndex.set(Math.floor(v / 12));
      this.store.month.set((v % 12) + 1);
    } else if (z === 'year') {
      this.store.month.set(Math.floor(v / 24) + 1);
      this.store.hour.set(v % 24);
    } else this.store.hour.set(v);
  }

  protected readonly timeLabel = computed(() =>
    this.store.hasHourly() ? `${this.MONTHS[this.store.month() - 1]} ${periodLabel(this.store.period())} · ${this.store.hour()}:00` : periodLabel(this.store.period()));

  protected readonly playHint = computed(() => {
    if (!this.store.hasHourly()) return 'Play steps through the years.';
    const z = this.store.zoom();
    return z === 'years' ? `Play steps month by month through all years, at ${this.store.hour()}:00 (traffic: the year's average day).`
      : z === 'year' ? 'Play steps hour by hour through every month, then the next year.'
      : `Play loops the 24 hours of ${this.MONTHS[this.store.month() - 1]} ${periodLabel(this.store.period())}.`;
  });

  protected readonly jamSeries = computed<Series[]>(() => {
    const t = this.store.trafficNow();
    const hrs = t?.hours ?? [];
    return [
      ...(t?.today ? [{ name: 'km in a jam today', color: '#9ca3af', points: t.today.hours.map((h) => ({ x: String(h.hour), y: h.jam_km })) }] : []),
      { name: 'km busy', color: '#f97316', points: hrs.map((h) => ({ x: String(h.hour), y: h.busy_km })) },
      { name: 'km in a jam', color: '#dc2626', points: hrs.map((h) => ({ x: String(h.hour), y: h.jam_km })) },
    ];
  });

  constructor() {
    this.events.connect();
  }

  protected sumDelay(hours: TrafficHour[]): number { return hours.reduce((a, h) => a + h.delay_hours, 0); }

  protected toggleKind(key: string): void {
    this.store.destKinds.update((ks) => (ks.includes(key) ? ks.filter((k) => k !== key) : [...ks, key]));
  }

  protected selectArea(id: string): void {
    this.store.selectedArea.set(id);
    if (id !== 'Suriname') this.mapView()?.zoomTo(id);
  }

  protected async startRun(): Promise<void> {
    this.starting.set(true);
    this.runError.set('');
    try {
      await this.store.startRun(this.newScenario(), this.newHours(), this.newYears());
    } catch (e: unknown) {
      this.runError.set((e as { error?: { detail?: string } })?.error?.detail ?? 'Could not start the run.');
    } finally {
      this.starting.set(false);
    }
  }

  protected value(e: Event): string { return (e.target as HTMLInputElement | HTMLSelectElement).value; }
  protected pct(p: number): string { return `${Math.round(100 * p)}%`; }
}
