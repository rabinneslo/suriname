/** Gold-mining and mercury scenario (/api/runs/{id}/gold): types, and merging its per-resort exposure into the area rows. */
import { AreaRow } from './models';

export type GoldPolicy = 'off' | 'none' | 'retorts' | 'processing' | 'ban';

export const GOLD_POLICIES: { key: GoldPolicy; label: string }[] = [
  { key: 'off', label: 'Off' },
  { key: 'none', label: 'Today: no new policy' },
  { key: 'retorts', label: 'Retorts and training' },
  { key: 'processing', label: 'Mercury-free processing centres' },
  { key: 'ban', label: 'Mercury ban with enforcement' },
];

export const HG_METRIC = 'hg_high_pct';

export interface GoldYear {
  year: number;
  workers: number; workers_census_households: number; workers_census_camps: number; workers_not_in_census: number;
  gold_t: number; gold_value_srd_bn: number; miners_pay_srd_bn: number;
  mercury_t: number; mercury_air_t: number; mercury_water_soil_t: number; mercury_kg_per_kg_gold: number;
  forest_cleared_ha_year: number; forest_cleared_ha_total: number; forest_co2_kt: number; turbidity_idx: number;
  fish_mercury_idx: number; people_exposed: number; people_high_mercury: number; high_mercury_pct: number;
  births_high_mercury: number; iq_points_lost: number; future_earnings_lost_srd_m: number;
  people_needing_care: number; miners_needing_care: number; health_cost_srd_m: number; gov_health_cost_srd_m: number;
  recorded_share_pct: number; royalty_srd_bn: number; policy_cost_srd_bn: number; budget_net_srd_bn: number;
}

export interface GoldResort { area_id: string; gold_mines: number; hg_high_pct: number; hg_high_people: number; }

export interface GoldResult {
  policy: Exclude<GoldPolicy, 'off'>;
  label: string;
  note: string;
  year: number;
  now: GoldYear;
  years: GoldYear[];
  today: GoldYear[];
  royalties_all_2026_srd_bn: number;
  resorts: GoldResort[];
  assumptions: string[];
}

/** area rows with hg_high_pct (share of people with high mercury) added: per resort from the scenario, summed for districts and the country */
export function withMercury(rows: AreaRow[], gold: GoldResult | null): AreaRow[] {
  if (!gold) return rows;
  const by = new Map(gold.resorts.map((r) => [r.area_id, r]));
  const people = new Map<string, number>();
  const persons = new Map<string, number>();
  for (const r of rows) {
    if (r.level !== 'resort') continue;
    const g = by.get(r.area_id);
    for (const k of [r.district, 'Suriname']) {
      people.set(k, (people.get(k) ?? 0) + (g?.hg_high_people ?? 0));
      persons.set(k, (persons.get(k) ?? 0) + (r.persons ?? 0));
    }
  }
  return rows.map((r) => {
    if (r.level === 'resort') return { ...r, [HG_METRIC]: by.get(r.area_id)?.hg_high_pct ?? 0 };
    const k = r.level === 'national' ? 'Suriname' : r.district;
    const p = persons.get(k) ?? 0;
    return { ...r, [HG_METRIC]: p ? Math.round((1000 * (people.get(k) ?? 0)) / p) / 10 : 0 };
  });
}
