import { scaleQuantize, scaleQuantile, interpolateViridis, interpolateYlOrRd, interpolateBlues } from 'd3';
import { AreaRow, HourlyRow } from './models';

export interface Metric {
  key: string;
  label: string;
  unit: string;
  /** hourly metrics colour districts from the hourly profile, the others colour resorts */
  hourly?: boolean;
  /** higher is worse: use a warm palette */
  bad?: boolean;
  digits?: number;
  /** equal steps from 0 to the highest value (for metrics where most areas are near zero) */
  linear?: boolean;
}

export const AREA_METRICS: Metric[] = [
  { key: 'median_inc_pp', label: 'Median income per person', unit: 'SRD / month' },
  { key: 'poverty_pct', label: 'Households in poverty', unit: '%', bad: true, digits: 1 },
  { key: 'unemployment_pct', label: 'Unemployment', unit: '%', bad: true, digits: 1 },
  { key: 'avg_hh_size', label: 'Household size', unit: 'people', digits: 1 },
  { key: 'kwh_month', label: 'Electricity per household', unit: 'kWh / month' },
  { key: 'airco_pct', label: 'Households with airco', unit: '%', digits: 1 },
  { key: 'car_pct', label: 'Households with a car', unit: '%', digits: 1 },
  { key: 'solar_pct', label: 'Households with rooftop solar', unit: '%', digits: 1 },
  { key: 'oil_pct', label: 'Main earner in oil', unit: '%', digits: 1 },
  { key: 'gold_pct', label: 'Main earner in gold', unit: '%', digits: 1 },
  { key: 'gov_pct', label: 'Main earner in government', unit: '%', digits: 1 },
  { key: 'households', label: 'Households', unit: '' },
  { key: 'hg_high_pct', label: 'Mercury: people with high levels (gold scenario)', unit: '%', bad: true, digits: 1, linear: true },
];

export const HOURLY_METRICS: Metric[] = [
  { key: 'h_elec', label: 'Electricity use per household', unit: 'kW', hourly: true, digits: 2, bad: true },
  { key: 'h_solar', label: 'Rooftop solar output per household', unit: 'kW', hourly: true, digits: 3 },
  { key: 'h_grid', label: 'Grid load per household (use minus solar)', unit: 'kW', hourly: true, digits: 2, bad: true },
  { key: 'h_bat', label: 'Home battery output per household (− charging)', unit: 'kW', hourly: true, digits: 3 },
  { key: 'h_home', label: 'People at home', unit: '%', hourly: true, digits: 0 },
  { key: 'h_work', label: 'People at work', unit: '%', hourly: true, digits: 0 },
  { key: 'h_school', label: 'People at school', unit: '%', hourly: true, digits: 0 },
  { key: 'h_travel', label: 'People on the road', unit: '%', hourly: true, digits: 1, bad: true },
  { key: 'h_cars', label: 'Car trips starting this hour', unit: 'trips', hourly: true, bad: true },
];

export const METRICS = [...AREA_METRICS, ...HOURLY_METRICS];
export const metricByKey = (key: string): Metric => METRICS.find((m) => m.key === key) ?? AREA_METRICS[0];

export const SCENARIO_LABEL: Record<string, string> = {
  no_oil: 'No oil',
  oil_balanced: 'Oil money, half saved',
  oil_spend_more: 'Oil money, most spent',
  oil_balanced_solar: 'Oil money, half saved + rooftop solar',
  oil_balanced_solar_battery: 'Oil money, half saved + solar + home batteries',
};
export const SCENARIO_COLOR: Record<string, string> = {
  no_oil: '#6b7280',
  oil_balanced: '#2563eb',
  oil_spend_more: '#d97706',
  oil_balanced_solar: '#16a34a',
  oil_balanced_solar_battery: '#7c3aed',
};

const PEOPLE = ['home_asleep', 'home_awake', 'travel', 'work', 'school', 'out', 'away_gold_camp'] as const;

/** Value of an hourly metric for one district-hour row. households = households in that district. */
export function hourlyValue(row: HourlyRow, key: string, households: number): number {
  const people = PEOPLE.reduce((s, k) => s + (row[k] ?? 0), 0) || 1;
  switch (key) {
    case 'h_elec': return households ? (row.electricity_mwh * 1000) / households : 0;
    case 'h_solar': return households ? ((row.solar_mwh ?? 0) * 1000) / households : 0;
    case 'h_bat': return households ? ((row.battery_mwh ?? 0) * 1000) / households : 0;
    // runs from before solar was modelled have no grid_mwh: their grid load is their use
    case 'h_grid': return households ? ((row.grid_mwh ?? row.electricity_mwh) * 1000) / households : 0;
    case 'h_home': return (100 * (row.home_asleep + row.home_awake)) / people;
    case 'h_work': return (100 * row.work) / people;
    case 'h_school': return (100 * row.school) / people;
    case 'h_travel': return (100 * row.travel) / people;
    case 'h_cars': return row.car_trips;
    default: return 0;
  }
}

/** Sum district rows of one hour to a national row (counts add up; then hourlyValue works unchanged). */
export function sumHourly(rows: HourlyRow[]): HourlyRow | null {
  if (!rows.length) return null;
  const out = { ...rows[0], district: 'Suriname' } as HourlyRow;
  const keys = ['electricity_mwh', 'solar_mwh', 'grid_mwh', 'battery_mwh', ...PEOPLE, 'car_trips', 'moped_trips', 'bus_passenger_trips'] as const;
  for (const k of keys) (out as unknown as Record<string, number>)[k] = rows.reduce((s, r) => s + (r[k] ?? 0), 0);
  // older runs have no solar columns: keep them missing rather than 0
  for (const k of ['solar_mwh', 'grid_mwh', 'battery_mwh'] as const) if (rows.every((r) => r[k] === null || r[k] === undefined)) out[k] = null;
  return out;
}

export function formatValue(v: number | null | undefined, m: Metric): string {
  if (v === null || v === undefined || Number.isNaN(v)) return '–';
  const d = m.digits ?? 0;
  const s = v.toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d });
  return m.unit === '%' ? `${s}%` : m.unit ? `${s} ${m.unit}` : s;
}

function steps(m: Metric): string[] {
  const interp = m.bad ? interpolateYlOrRd : m.hourly ? interpolateBlues : interpolateViridis;
  return [0.1, 0.25, 0.4, 0.55, 0.7, 0.85, 1].map((t) => (m.bad || m.hourly ? interp(0.12 + 0.88 * t) : interp(t * 0.95)));
}

/**
 * Colour per value with a quantile scale (7 classes), so skewed metrics (income) still show contrast.
 * `values` set the classes: pass the values of every hour of the day, or of several years, and the colours stay put
 * while the hour or year changes, so the map shows the change instead of re-ranking each frame.
 */
export function colorScale(values: number[], m: Metric): (v: number) => string {
  const vals = values.filter((v) => Number.isFinite(v));
  if (!vals.length) return () => '#d1d5db';
  const st = steps(m);
  const lo = Math.min(...vals), hi = Math.max(...vals);
  if (lo === hi) return () => st[3];
  if (m.linear) {
    const z = scaleQuantize<string>().domain([0, hi]).range(st);
    return (v: number) => (Number.isFinite(v) ? z(v) : '#d1d5db');
  }
  const q = scaleQuantile<string>().domain(vals).range(st);
  return (v: number) => (Number.isFinite(v) ? q(v) : '#d1d5db');
}

/** the classes of colorScale for a legend: colour and the lowest value in it */
export function colorClasses(values: number[], m: Metric): { color: string; from: number }[] {
  const vals = values.filter((v) => Number.isFinite(v));
  if (!vals.length) return [];
  const st = steps(m);
  const lo = Math.min(...vals), hi = Math.max(...vals);
  if (lo === hi) return [{ color: st[3], from: lo }];
  const q = scaleQuantile<string>().domain(vals).range(st);
  return [{ color: st[0], from: lo }, ...q.quantiles().map((x, i) => ({ color: st[i + 1], from: x }))];
}

/** MapLibre 'match' expression: ['match', ['get', prop], id1, colour1, ..., fallback] */
export function matchExpression(prop: string, colours: Map<string, string>, fallback = '#e5e7eb'): unknown[] {
  if (!colours.size) return ['literal', fallback] as unknown[];
  const e: unknown[] = ['match', ['get', prop]];
  for (const [id, c] of colours) e.push(id, c);
  e.push(fallback);
  return e;
}

/** colour per resort; `domain` (other years' rows) fixes the classes so colours change from year to year */
export function resortColours(rows: AreaRow[], m: Metric, domain: AreaRow[] = []): Map<string, string> {
  const resorts = rows.filter((r) => r.level === 'resort');
  const scale = colorScale(areaDomain([...rows, ...domain], m), m);
  return new Map(resorts.map((r) => [r.area_id, scale(Number(r[m.key]))]));
}

/** Sort key so the time bar runs Baseline, 2027, 2028, ... */
export function sortPeriods(ps: string[]): string[] {
  return [...new Set(ps)].sort((a, b) => (a === 'Baseline' ? -1 : b === 'Baseline' ? 1 : a.localeCompare(b)));
}

export const periodLabel = (p: string): string => (p === 'Baseline' ? '2026' : p);

/** resort values of an area metric, for colour classes */
export function areaDomain(rows: AreaRow[], m: Metric): number[] {
  return rows.filter((r) => r.level === 'resort').map((r) => Number(r[m.key]));
}
