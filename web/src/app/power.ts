import { NationalRow } from './models';
import { Series } from './charts/line-chart';
import { periodLabel } from './metrics';

/** Electricity and rooftop solar panel: chart series and figures from the national rows of one run. */

export const POWER_COLORS = { peak: '#dc2626', solarOnly: '#fca5a5', noSolar: '#9ca3af', midday: '#f59e0b', capacity: '#111827' };

const has = (r: NationalRow) => r.system_peak_mw !== undefined && r.system_peak_mw !== null;

/** System peak with and without rooftop solar, the midday peak and the firm capacity, per year. */
export function peakSeries(rows: NationalRow[]): Series[] {
  const rs = rows.filter(has);
  if (!rs.length) return [];
  const pt = (k: keyof NationalRow) => rs.map((r) => ({ x: String(r.year), y: Number(r[k]) }));
  const out: Series[] = [
    { name: 'Peak demand', color: POWER_COLORS.peak, points: pt('system_peak_mw') },
    { name: 'Midday peak (with solar)', color: POWER_COLORS.midday, points: pt('midday_peak_mw') },
    { name: 'Firm capacity', color: POWER_COLORS.capacity, points: pt('firm_capacity_mw') },
  ];
  if (rs.some((r) => (r.solar_mwp ?? 0) > 0 && r.midday_peak_mw_no_solar !== r.midday_peak_mw)) {
    out.splice(2, 0, { name: 'Midday peak without solar', color: POWER_COLORS.noSolar, points: pt('midday_peak_mw_no_solar') });
  }
  if (rs.some((r) => (r.battery_peak_relief_mw ?? 0) > 0)) {
    // years before the first battery have no separate solar-only figure: it equals the peak then
    const pts = rs.map((r) => ({ x: String(r.year), y: Number(r.system_peak_mw_solar_only ?? r.system_peak_mw) }));
    out.splice(1, 0, { name: 'Peak without batteries', color: POWER_COLORS.solarOnly, points: pts });
  }
  return out;
}

export function powerYears(rows: NationalRow[]): string[] {
  return rows.filter(has).map((r) => String(r.year));
}

/** The national row for a period ('Baseline' = 2026). */
export function rowFor(rows: NationalRow[], period: string): NationalRow | null {
  const y = Number(periodLabel(period));
  return rows.find((r) => r.year === y) ?? null;
}

const n0 = (v: number | null | undefined, d = 0) =>
  v === null || v === undefined || Number.isNaN(v) ? '–' : v.toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d });
const signed = (v: number | null | undefined, d = 0, unit = '') =>
  v === null || v === undefined ? '–' : `${v > 0 ? '+' : v < 0 ? '−' : ''}${n0(Math.abs(v), d)}${unit}`;
const hour = (h: number | null | undefined) => (h === null || h === undefined ? '–' : `${h}:00–${h + 1}:00`);

/** Label / value pairs for the selected year. */
export function powerStats(r: NationalRow | null): [string, string][] {
  if (!r || !has(r)) return [];
  return [
    ['Households with rooftop solar', `${n0(r.solar_households)} (${n0(r.solar_mwp, 1)} MWp)`],
    ['Solar output', `${n0(r.solar_gwh, 1)} GWh a year, ${n0(r.solar_exported_gwh, 1)} GWh fed into the grid`],
    ['Peak demand', `${n0(r.system_peak_mw)} MW at ${hour(r.system_peak_hour)} (without solar ${n0(r.system_peak_mw_no_solar)} MW)`],
    ['Midday peak', `${n0(r.midday_peak_mw)} MW (without solar ${n0(r.midday_peak_mw_no_solar)} MW)`],
    ['Shortfall against firm capacity', `${n0(r.shortfall_mw)} MW of ${n0(r.firm_capacity_mw)} MW (without solar ${n0(r.shortfall_mw_no_solar)} MW)`],
    ['Household sales', `${n0(r.residential_sales_gwh)} GWh, business ${n0(r.nonres_sales_gwh)} GWh`],
    ...batteryStats(r),
  ];
}

/** Home batteries: size, what they take off the peak, cost per kW against a new plant, and the owner's bill. */
export function batteryStats(r: NationalRow | null): [string, string][] {
  if (!r || !(r.battery_households ?? 0)) return [];
  return [
    ['Home batteries', `${n0(r.battery_households)} (${n0(r.battery_mwh, 1)} MWh, USD ${n0(r.battery_investment_usd_mn, 1)} mn)`],
    ['Peak taken off by batteries', `${n0(r.battery_peak_relief_mw)} MW (peak without them ${n0(r.system_peak_mw_solar_only)} MW)`],
    ['Battery cost per kW of peak', `USD ${n0(r.battery_usd_per_kw_peak)} (new plant about USD ${n0(r.new_plant_usd_per_kw)})`],
    ['Battery owner\'s bill', `${signed(-(r.battery_saving_srd_month ?? 0), 0)} SRD a month (surplus already earns the tariff or more)`],
  ];
}

/** Money: what the panels do to the state's cost today and to everyone else's price under cost-recovery tariffs. */
export function priceStats(r: NationalRow | null): [string, string][] {
  if (!r || !has(r) || !(r.solar_households ?? 0)) return [];
  return [
    ['Solar household saves', `SRD ${n0(r.solar_bill_saving_srd_month)} a month (payback ${n0(r.solar_payback_years, 1)} years)`],
    ['EBS bills lost', `SRD ${n0(r.lost_revenue_srd_mn)} mn a year`],
    ['Fuel EBS no longer burns', `SRD ${n0(r.avoided_fuel_srd_mn)} mn a year`],
    ['Subject subsidy', `${signed(r.subject_subsidy_change_srd_mn, 1)} SRD mn a year`],
    ['State cost, today\'s tariffs', `${signed(r.state_cost_change_srd_mn, 0)} SRD mn a year`],
    ['Price for others, cost-recovery tariffs', `${signed(r.cost_recovery_price_rise_pct, 2, '%')} (median household without panels ${signed(r.median_non_solar_extra_srd_month, 0)} SRD a month)`],
  ];
}

/** One sentence that answers "does it relieve the grid, does it raise prices?" for the selected year. */
export function verdict(r: NationalRow | null): string {
  if (!r || !has(r) || !(r.solar_households ?? 0)) return '';
  const midday = (r.midday_peak_mw_no_solar ?? 0) - (r.midday_peak_mw ?? 0);
  const relief = r.peak_relief_mw ?? 0;
  const bat = r.battery_peak_relief_mw ?? 0;
  const solarOnly = relief - bat;
  const grid = bat > 0
    ? `Solar alone lowers the midday load by ${midday} MW but ${solarOnly > 0 ? `the peak by only ${solarOnly} MW` : 'not the evening peak'}; home batteries take ${bat} MW off the peak at ${hour(r.system_peak_hour)}, so the shortfall is ${n0(r.shortfall_mw)} MW instead of ${n0(r.shortfall_mw_no_solar)} MW.`
    : relief > 0
      ? `Solar lowers the peak by ${relief} MW.`
      : `Solar lowers the midday load by ${midday} MW but not the peak at ${hour(r.system_peak_hour)}, after sunset, so the shortfall stays.`;
  const state = (r.state_cost_change_srd_mn ?? 0) < 0
    ? `With today's tariffs (below cost) it saves the state SRD ${n0(-(r.state_cost_change_srd_mn ?? 0))} mn a year`
    : `With today's tariffs it costs the state SRD ${n0(r.state_cost_change_srd_mn)} mn a year`;
  const price = (r.cost_recovery_price_rise_pct ?? 0) > 0
    ? `; once tariffs cover the full cost, others pay ${n0(r.cost_recovery_price_rise_pct, 1)}% more.`
    : '; with cost-recovery tariffs it does not raise prices for others.';
  return `${grid} ${state}${price}`;
}
