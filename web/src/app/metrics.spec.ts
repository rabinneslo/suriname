import { colorClasses, colorScale, formatValue, hourlyValue, matchExpression, metricByKey, resortColours, sortPeriods, sumHourly, periodLabel } from './metrics';
import { AreaRow, HourlyRow } from './models';

const hr = (over: Partial<HourlyRow> = {}): HourlyRow => ({
  period: 'Baseline', day_type: 'weekday', district: 'Para', hour: 8, electricity_mwh: 2, home_asleep: 10, home_awake: 30,
  travel: 10, work: 30, school: 20, out: 0, away_gold_camp: 0, car_trips: 50, moped_trips: 5, bus_passenger_trips: 3, ...over,
});

describe('metrics', () => {
  it('orders periods with the 2026 baseline first', () => {
    expect(sortPeriods(['2028', 'Baseline', '2027', '2027'])).toEqual(['Baseline', '2027', '2028']);
    expect(periodLabel('Baseline')).toBe('2026');
    expect(periodLabel('2030')).toBe('2030');
  });

  it('computes hourly metrics as shares of people and kW per household', () => {
    const r = hr();
    expect(hourlyValue(r, 'h_home', 0)).toBe(40);
    expect(hourlyValue(r, 'h_work', 0)).toBe(30);
    expect(hourlyValue(r, 'h_elec', 1000)).toBe(2); // 2 MWh in one hour over 1,000 households = 2 kW each
    expect(hourlyValue(r, 'h_elec', 0)).toBe(0);
    expect(hourlyValue(r, 'h_cars', 0)).toBe(50);
  });

  it('computes solar output and net grid load per household', () => {
    const r = hr({ electricity_mwh: 2, solar_mwh: 0.5, grid_mwh: 1.5 });
    expect(hourlyValue(r, 'h_solar', 1000)).toBe(0.5);
    expect(hourlyValue(r, 'h_grid', 1000)).toBe(1.5);
    expect(hourlyValue(hr(), 'h_grid', 1000)).toBe(2);   // run without solar columns: grid load = use
    const s = sumHourly([hr({ solar_mwh: 1, grid_mwh: 1 }), hr({ solar_mwh: 2, grid_mwh: -1 })])!;
    expect(s.solar_mwh).toBe(3);
    expect(s.grid_mwh).toBe(0);
    expect(sumHourly([hr(), hr()])!.grid_mwh).toBeNull();
  });

  it('adds district rows up to a national row', () => {
    const s = sumHourly([hr(), hr({ district: 'Wanica', work: 70, car_trips: 10 })])!;
    expect(s.district).toBe('Suriname');
    expect(s.work).toBe(100);
    expect(s.car_trips).toBe(60);
    expect(sumHourly([])).toBeNull();
  });

  it('formats values with units', () => {
    expect(formatValue(17.123, metricByKey('poverty_pct'))).toBe('17.1%');
    expect(formatValue(12345, metricByKey('median_inc_pp'))).toBe('12,345 SRD / month');
    expect(formatValue(null, metricByKey('median_inc_pp'))).toBe('–');
    expect(metricByKey('nope').key).toBe('median_inc_pp');
  });

  it('colours low and high values differently and handles flat or empty data', () => {
    const s = colorScale([1, 2, 3, 4, 5, 6, 7, 100], metricByKey('median_inc_pp'));
    expect(s(1)).not.toBe(s(100));
    expect(colorScale([], metricByKey('poverty_pct'))(3)).toBe('#d1d5db');
    const flat = colorScale([5, 5], metricByKey('poverty_pct'));
    expect(flat(5)).toBe(flat(5));
  });

  it('uses equal steps for mercury, so areas near zero stay pale', () => {
    const s = colorScale([0.5, 0.6, 0.7, 0.8, 30, 50], metricByKey('hg_high_pct'));
    expect(s(0.5)).toBe(s(0.8));
    expect(s(0.5)).not.toBe(s(50));
  });

  it('builds a MapLibre match expression per resort', () => {
    const rows = [
      { level: 'resort', area_id: 'Para/Zanderij', median_inc_pp: 5000 },
      { level: 'resort', area_id: 'Para/Bigi Poika', median_inc_pp: 9000 },
      { level: 'national', area_id: 'Suriname', median_inc_pp: 7000 },
    ] as unknown as AreaRow[];
    const colours = resortColours(rows, metricByKey('median_inc_pp'));
    expect([...colours.keys()]).toEqual(['Para/Zanderij', 'Para/Bigi Poika']);
    const e = matchExpression('area_id', colours);
    expect(e.slice(0, 3)).toEqual(['match', ['get', 'area_id'], 'Para/Zanderij']);
    expect(e.at(-1)).toBe('#e5e7eb');
    expect(matchExpression('area_id', new Map())).toEqual(['literal', '#e5e7eb']);
  });
});

describe('fixed colour classes', () => {
  it('keeps colours put when the domain spans the day', () => {
    const m = metricByKey('h_elec');
    const day = [0.2, 0.3, 0.4, 0.5, 0.8, 1.2, 1.6];
    const s = colorScale(day, m);
    expect(s(0.2)).not.toBe(s(1.6));     // night and evening peak get different colours
    const cls = colorClasses(day, m);
    expect(cls.length).toBe(7);
    expect(cls[0].from).toBe(0.2);
    expect(cls.map((c) => c.from)).toEqual([...cls.map((c) => c.from)].sort((a, b) => a - b));
  });
});
