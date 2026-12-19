export type Scenario = 'no_oil' | 'oil_balanced' | 'oil_spend_more' | 'oil_balanced_solar' | 'oil_balanced_solar_battery';
export type DayType = 'weekday' | 'sunday';

export interface Run {
  id: number;
  scenario: Scenario;
  label: string | null;
  hours: 'off' | 'sample' | 'full';
  years: string;
  seed: number;
  status: 'queued' | 'running' | 'done' | 'failed';
  progress: number;
  message: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  periods?: string[];
}

export interface AreaRow {
  period: string;
  level: 'resort' | 'district' | 'national';
  area_id: string;
  district: string;
  resort: string;
  households: number;
  persons: number;
  income_pp_month: number;
  median_hh_income: number;
  median_inc_pp: number;
  poverty_pct: number;
  avg_hh_size: number;
  kwh_month: number;
  oil_pct: number;
  gold_pct: number;
  gov_pct: number;
  no_grid_pct: number;
  persons_poor_pct: number;
  unemployment_pct: number;
  airco_pct: number;
  car_pct: number;
  solar_pct?: number;
  [k: string]: string | number | undefined;
}

export interface SectorRow { sector_group: string; households: number; }
export interface IncomeBin { bin_from: number; households: number; poor_households: number; }

export interface HourlyRow {
  period: string;
  day_type: DayType;
  district: string;
  hour: number;
  electricity_mwh: number;
  /** rooftop panels' output in this hour (MWh = average MW) */
  solar_mwh?: number | null;
  /** grid households' net load: use minus panel output (negative = feeding in) */
  grid_mwh?: number | null;
  /** home batteries' output (negative while charging) */
  battery_mwh?: number | null;
  home_asleep: number;
  home_awake: number;
  travel: number;
  work: number;
  school: number;
  out: number;
  away_gold_camp: number;
  car_trips: number;
  moped_trips: number;
  bus_passenger_trips: number;
}

/** One year of /api/runs/{id}/national (the simulation's national.csv row). Electricity fields only for runs with hours. */
export interface NationalRow {
  year: number;
  households: number;
  household_electricity_gwh: number;
  solar_households?: number;
  solar_mwp?: number;
  solar_investment_usd_mn?: number;
  residential_sales_gwh?: number;
  nonres_sales_gwh?: number;
  solar_gwh?: number;
  solar_exported_gwh?: number;
  system_peak_mw?: number;
  system_peak_mw_no_solar?: number;
  system_peak_hour?: number;
  evening_peak_mw?: number;
  midday_peak_mw?: number;
  midday_peak_mw_no_solar?: number;
  firm_capacity_mw?: number;
  shortfall_mw?: number;
  shortfall_mw_no_solar?: number;
  peak_relief_mw?: number;
  tariff_design?: string;
  lost_revenue_srd_mn?: number;
  avoided_fuel_srd_mn?: number;
  subject_subsidy_change_srd_mn?: number;
  state_cost_change_srd_mn?: number;
  avg_residential_tariff_srd_kwh?: number;
  cost_recovery_factor?: number;
  cost_recovery_price_rise_pct?: number;
  median_non_solar_kwh?: number;
  median_non_solar_extra_srd_month?: number;
  solar_bill_saving_srd_month?: number;
  solar_payback_years?: number | null;
  battery_households?: number;
  battery_mwh?: number;
  battery_investment_usd_mn?: number;
  system_peak_mw_solar_only?: number;
  evening_peak_mw_solar_only?: number;
  battery_peak_relief_mw?: number;
  battery_saving_srd_month?: number;
  battery_payback_years?: number | null;
  battery_usd_per_kw_peak?: number;
  new_plant_usd_per_kw?: number;
  [k: string]: string | number | null | undefined;
}

export interface TrendRow extends AreaRow { scenario: Scenario; label: string; run_id: number; }

/** Server-sent event from /api/events */
export interface SimEvent {
  run_id: number;
  kind: 'period' | 'hourly' | 'national' | 'status';
  period?: string;
  progress?: number;
  status?: Run['status'];
}
