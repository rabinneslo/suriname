export type Scenario = 'no_oil' | 'oil_balanced' | 'oil_spend_more';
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
  [k: string]: string | number;
}

export interface SectorRow { sector_group: string; households: number; }
export interface IncomeBin { bin_from: number; households: number; poor_households: number; }

export interface HourlyRow {
  period: string;
  day_type: DayType;
  district: string;
  hour: number;
  electricity_mwh: number;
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

export interface TrendRow extends AreaRow { scenario: Scenario; label: string; run_id: number; }

/** Server-sent event from /api/events */
export interface SimEvent {
  run_id: number;
  kind: 'period' | 'hourly' | 'national' | 'status';
  period?: string;
  progress?: number;
  status?: Run['status'];
}
