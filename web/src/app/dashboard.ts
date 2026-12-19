import { ChangeDetectionStrategy, Component, computed, inject } from '@angular/core';
import { httpResource } from '@angular/common/http';
import { Store } from './store';
import { LineChart, Series } from './charts/line-chart';
import { SCENARIO_COLOR, SCENARIO_LABEL, periodLabel } from './metrics';

interface NatRow { run_id: number; scenario: string; label: string; year: number; data: Record<string, number>; }

/** a figure on the dashboard: where it comes from in the national results, and how to show it */
interface Figure { key: string; title: string; unit: string; digits?: number; scale?: number; }

export const FIGURES: Figure[] = [
  { key: 'poverty_persons_pct', title: 'People in poverty', unit: '%', digits: 1 },
  { key: 'median_inc_pp', title: 'Median income per person', unit: 'SRD / month' },
  { key: 'unemployment_pct', title: 'Unemployment', unit: '%', digits: 1 },
  { key: 'employed', title: 'People in work', unit: '' },
  { key: 'budget_balance_srd_bn', title: 'State budget balance', unit: 'bn SRD', digits: 1 },
  { key: 'fund_balance_srd_bn', title: 'Oil savings fund', unit: 'bn SRD', digits: 1 },
  { key: 'budget_taxes_paid_by_households_srd_bn', title: 'Taxes households pay', unit: 'bn SRD', digits: 1 },
  { key: 'system_peak_mw', title: 'Electricity peak', unit: 'MW' },
  { key: 'household_electricity_gwh', title: 'Household electricity', unit: 'GWh / year' },
  { key: 'household_co2_kt', title: 'Household CO₂', unit: 'kt / year' },
  { key: 'persons', title: 'Population', unit: 'people' },
  { key: 'car_pct', title: 'Households with a car', unit: '%', digits: 1 },
];
/** the figures in the cards on top */
const CARDS = ['poverty_persons_pct', 'median_inc_pp', 'unemployment_pct', 'budget_balance_srd_bn', 'fund_balance_srd_bn', 'system_peak_mw', 'persons'];

export function fmt(v: number | undefined, f: Figure): string {
  if (v === undefined || v === null || Number.isNaN(v)) return '–';
  const s = v.toLocaleString('en-US', { minimumFractionDigits: f.digits ?? 0, maximumFractionDigits: f.digits ?? 0 });
  return f.unit === '%' ? `${s}%` : f.unit ? `${s} ${f.unit}` : s;
}

/**
 * Charts and figures only, for when the map is not needed: the chosen year's key figures for the chosen scenario, and
 * every scenario over the years. The timeline and scenario picker work as on the map.
 */
@Component({
  selector: 'app-dashboard',
  imports: [LineChart],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="dash" data-testid="dashboard">
      <div class="cards">
        @for (c of cards(); track c.key) {
          <div class="card" [attr.data-testid]="'card-' + c.key"><small>{{ c.title }}</small><b>{{ c.value }}</b><span [class.up]="c.delta > 0" [class.down]="c.delta < 0">{{ c.change }}</span></div>
        }
      </div>
      <p class="sub">{{ scenarioLabel[store.scenario()] }}, {{ year() }}; the change is against no oil in the same year.</p>
      <div class="grid">
        @for (g of charts(); track g.key) {
          <section class="chart">
            <h3>{{ g.title }} <small>{{ g.unit }}</small></h3>
            <app-line-chart [series]="g.series" [xs]="years()" [marker]="String(year())" [title]="g.title" />
          </section>
        }
      </div>
      <div class="keys">
        @for (s of legend(); track s.name) { <span><i [style.background]="s.color"></i>{{ s.name }}</span> }
      </div>
    </div>`,
  styles: `
    .dash { padding: 12px 16px; overflow-y: auto; height: 100%; box-sizing: border-box; }
    .cards { display: grid; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); gap: 8px; }
    .card { background: #f8fafc; border: 1px solid #e5e7eb; border-radius: 6px; padding: 8px 10px; display: flex; flex-direction: column; }
    .card small { color: #6b7280; font-size: 11px; } .card b { font-size: 18px; }
    .card span { font-size: 11px; color: #6b7280; } .card .up { color: #15803d; } .card .down { color: #b91c1c; }
    .sub { color: #6b7280; font-size: 12px; margin: 6px 0 10px; }
    .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); gap: 12px; }
    .chart { border: 1px solid #e5e7eb; border-radius: 6px; padding: 6px 8px; }
    .chart h3 { font-size: 13px; margin: 0 0 4px; } .chart h3 small { color: #6b7280; font-weight: 400; }
    .keys { display: flex; flex-wrap: wrap; gap: 10px; font-size: 12px; margin-top: 10px; }
    .keys i { display: inline-block; width: 10px; height: 10px; border-radius: 2px; margin-right: 4px; }`,
})
export class Dashboard {
  protected readonly store = inject(Store);
  protected readonly scenarioLabel = SCENARIO_LABEL;
  protected readonly String = String;

  private readonly rows = httpResource<NatRow[]>(() => {
    const ids = this.store.scenarios.value().map((r) => r.id);
    return ids.length ? { url: '/api/national-trend', params: { runs: ids.join(',') } } : undefined;
  }, { defaultValue: [] });

  protected readonly year = computed(() => Number(periodLabel(this.store.period())));
  protected readonly years = computed(() => [...new Set(this.rows.value().map((r) => r.year))].sort().map(String));

  protected readonly charts = computed(() => {
    const by = new Map<string, NatRow[]>();
    for (const r of this.rows.value()) by.set(r.scenario, [...(by.get(r.scenario) ?? []), r]);
    return FIGURES.map((f) => ({
      ...f,
      series: [...by].map(([sc, rows]) => ({
        name: SCENARIO_LABEL[sc] ?? sc, color: SCENARIO_COLOR[sc] ?? '#111827',
        points: rows.filter((r) => r.data[f.key] !== undefined).map((r) => ({ x: String(r.year), y: Number(r.data[f.key]) })),
      } as Series)).filter((s) => s.points.length),
    })).filter((g) => g.series.length);
  });

  protected readonly legend = computed(() => this.charts()[0]?.series ?? []);

  protected readonly cards = computed(() => {
    const y = this.year(), rows = this.rows.value();
    const mine = rows.find((r) => r.scenario === this.store.scenario() && r.year === y);
    const base = rows.find((r) => r.scenario === 'no_oil' && r.year === y);
    return CARDS.map((k) => {
      const f = FIGURES.find((x) => x.key === k)!;
      const v = mine?.data[k], b = base?.data[k];
      const delta = v !== undefined && b !== undefined && this.store.scenario() !== 'no_oil' ? v - b : 0;
      // a change in a percentage is in percentage points
      const d = f.unit === '%' ? `${delta.toLocaleString('en-US', { maximumFractionDigits: f.digits ?? 0 })} points` : fmt(delta, f);
      return { key: k, title: f.title, value: fmt(v, f), delta, change: delta ? `${delta > 0 ? '+' : ''}${d}` : '' };
    });
  });
}
