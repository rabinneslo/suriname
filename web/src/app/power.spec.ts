import { NationalRow } from './models';
import { batteryStats, peakSeries, powerStats, powerYears, priceStats, rowFor, verdict } from './power';

const row = (year: number, over: Partial<NationalRow> = {}): NationalRow => ({
  year, households: 170000, household_electricity_gwh: 720,
  solar_households: 13748, solar_mwp: 44, solar_gwh: 56, solar_exported_gwh: 32,
  system_peak_mw: 386, system_peak_mw_no_solar: 386, system_peak_hour: 18, evening_peak_mw: 386,
  midday_peak_mw: 305, midday_peak_mw_no_solar: 335, firm_capacity_mw: 210, shortfall_mw: 176, shortfall_mw_no_solar: 176,
  peak_relief_mw: 0, residential_sales_gwh: 997, nonres_sales_gwh: 1050,
  lost_revenue_srd_mn: 174, avoided_fuel_srd_mn: 316, subject_subsidy_change_srd_mn: -8.8, state_cost_change_srd_mn: -150.8,
  cost_recovery_price_rise_pct: 0.98, median_non_solar_extra_srd_month: 23.1, solar_bill_saving_srd_month: 1055, solar_payback_years: 10.2,
  ...over,
});

describe('power panel', () => {
  it('draws peak, midday with and without solar and capacity', () => {
    const s = peakSeries([row(2026, { solar_mwp: 7, midday_peak_mw_no_solar: 236, midday_peak_mw: 234 }), row(2035)]);
    expect(s.map((x) => x.name)).toEqual(['Peak demand', 'Midday peak (with solar)', 'Midday peak without solar', 'Firm capacity']);
    expect(s[0].points).toEqual([{ x: '2026', y: 386 }, { x: '2035', y: 386 }]);
    expect(powerYears([row(2026), { year: 2027, households: 1, household_electricity_gwh: 1 }])).toEqual(['2026']);
  });

  it('leaves the panel out for runs without electricity results', () => {
    expect(peakSeries([{ year: 2026, households: 1, household_electricity_gwh: 1 }])).toEqual([]);
    expect(powerStats(null)).toEqual([]);
    expect(priceStats(row(2026, { solar_households: 0 }))).toEqual([]);
    expect(verdict(row(2026, { solar_households: 0 }))).toBe('');
  });

  it('finds the row of the selected period', () => {
    const rows = [row(2026), row(2030)];
    expect(rowFor(rows, 'Baseline')?.year).toBe(2026);
    expect(rowFor(rows, '2030')?.year).toBe(2030);
    expect(rowFor(rows, '2031')).toBeNull();
  });

  it('says whether solar relieves the grid and what it does to prices', () => {
    const v = verdict(row(2035));
    expect(v).toContain('lowers the midday load by 30 MW but not the peak at 18:00–19:00');
    expect(v).toContain('saves the state SRD 151 mn');
    expect(v).toContain('others pay 1.0% more');
    expect(verdict(row(2035, { peak_relief_mw: 12 }))).toContain('lowers the peak by 12 MW');
  });

  it('formats figures with signs and units', () => {
    const p = Object.fromEntries(priceStats(row(2035)));
    expect(p['State cost, today\'s tariffs']).toBe('−151 SRD mn a year');
    expect(p['Price for others, cost-recovery tariffs']).toBe('+0.98% (median household without panels +23 SRD a month)');
    expect(Object.fromEntries(powerStats(row(2035)))['Peak demand']).toBe('386 MW at 18:00–19:00 (without solar 386 MW)');
  });

  it('shows what home batteries take off the evening peak', () => {
    const r = row(2035, { battery_households: 9421, battery_mwh: 94.2, battery_investment_usd_mn: 42.4, system_peak_mw: 364,
      system_peak_mw_solar_only: 386, battery_peak_relief_mw: 22, peak_relief_mw: 22, shortfall_mw: 154, shortfall_mw_no_solar: 176,
      battery_saving_srd_month: -152, battery_usd_per_kw_peak: 1927, new_plant_usd_per_kw: 1100 });
    expect(peakSeries([row(2030), r]).map((s) => s.name)).toContain('Peak without batteries');
    expect(peakSeries([row(2030), r]).find((s) => s.name === 'Peak without batteries')!.points[0].y).toBe(386);
    const b = Object.fromEntries(batteryStats(r));
    expect(b['Peak taken off by batteries']).toBe('22 MW (peak without them 386 MW)');
    expect(b["Battery owner's bill"]).toContain('+152 SRD a month');
    expect(verdict(r)).toContain('home batteries take 22 MW off the peak at 18:00–19:00, so the shortfall is 154 MW instead of 176 MW');
    expect(batteryStats(row(2035))).toEqual([]);
  });
});
