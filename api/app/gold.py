"""Gold-mining and mercury scenario: small-scale gold, the mercury it releases, and what that does to health, the
environment and the government budget, with four policy choices.

How it works, per year of a run
1. Workforce. The synthetic population only has the small-scale gold miners the census found at home (about 4,500 in
   private households, plus about 2,100 in gold-field camps). Most miners are not counted there: many are foreign
   (mostly Brazilian garimpeiros) and many Surinamese miners are away at the camps on census day. The scenario
   calibrates the whole workforce to 15,000 people in 2026 (planetGOLD: 10,000-20,000; IUCN 2019: 12,000-15,000) and
   lets it follow the run's small-scale gold activity index (the economic model shrinks or grows small-scale gold with
   prices and the oil boom). The census count is reported next to it.
2. Gold and mercury. Small-scale output 15 t of gold in 2026 (Planning Office: 475,820 oz in 2022 = 14.8 t), and
   88 t of mercury released a year (planetGOLD), so 5.9 kg mercury per kg of gold (whole-ore amalgamation, no
   retorts). 40% goes into the air when amalgam is burned, 60% into soil, creeks and rivers. Policies lower the mercury
   per kg of gold, and some change the output.
3. Environment. Forest cleared by small-scale mining: more than 41,000 ha by 2019 (UNDP), about 2,500 ha a year since
   (GUESS), so about 58,500 ha by 2026; the clearing rate follows gold output. Muddy water (turbidity) downstream
   follows the area dug each year (index, 2026 = 100). CO2 from clearing: 500 t per ha of tropical forest (GUESS).
4. Health. Interior villages that eat river fish (Maroon and Indigenous communities) carry most of the mercury. Fish
   mercury follows the mercury put into the water with a lag of about 8 years (methylmercury builds up in fish over
   years; GUESS). People exposed: each resort's people times a district weight (Sipaliwini and Brokopondo 1.0,
   Marowijne 0.6, Para 0.3, coast 0.02-0.05; GUESS), more where there are gold mines in the resort. Half of the fully
   exposed have hair mercury above the 2 ug/g reference in 2026 (GUESS from Kwakoegron 16 of 22 and the 2018 study of
   five interior villages). From that: children born to highly exposed mothers lose about 1.5 IQ points each (0.18
   points per ug/g maternal hair, Axelrad 2007), worth SRD 55,000 of future earnings per point (2% of discounted
   lifetime earnings, GUESS); 15% of highly exposed adults and 10% of miners (mercury vapour) need care, SRD 8,000 a
   year each (clinic visits, tests, transport from the interior; GUESS); 90% of that is paid by government (Medische
   Zending, RGD).
5. Budget. Small-scale gold royalties SRD 0.99 bn in 2026 (Staatsbegroting 2026; all royalties SRD 4.9 bn). At USD
   3,500 an ounce (GUESS) and a 4.5% royalty, that is only about a third of the gold paying royalty; the rest is sold
   or smuggled without it. Royalties follow output times the share that is recorded. Plus government health costs,
   plus each policy's own cost.
All money in SRD, 2026 prices. Numbers marked GUESS are assumptions to replace with data.
"""
from __future__ import annotations

from dataclasses import dataclass

SRD_PER_USD = 41.0
OZ_PER_KG = 32.1507
GOLD_USD_PER_OZ = 3500.0          # GUESS: 2026 average
WORKERS_2026 = 15000              # planetGOLD 10-20k, IUCN 12-15k
CAMP_WORKERS = 2100               # small-scale miners in gold-field camps in the synthetic population (outside private households)
OUTPUT_KG_2026 = 15000.0          # Planning Office 2022: 475,820 oz
HG_T_2026 = 88.0                  # planetGOLD: mercury released by small-scale gold a year
HG_PER_KG = HG_T_2026 * 1000 / OUTPUT_KG_2026
AIR_SHARE = 0.40                  # GUESS: burning amalgam in the open
CLEARED_HA_2019 = 41000.0         # UNDP
HA_PER_YEAR_2026 = 2500.0         # GUESS
CLEARED_HA_2026 = CLEARED_HA_2019 + 7 * HA_PER_YEAR_2026
CO2_T_PER_HA = 500.0              # GUESS
FISH_LAG_YEARS = 8.0              # GUESS
HIGH_SHARE_2026 = 0.50            # GUESS: share of fully exposed people above 2 ug/g hair mercury
DISTRICT_EXPOSURE = {'Sipaliwini': 1.0, 'Brokopondo': 1.0, 'Marowijne': 0.6, 'Para': 0.3, 'Saramacca': 0.05,
                     'Commewijne': 0.05, 'Nickerie': 0.05, 'Coronie': 0.05, 'Wanica': 0.02, 'Paramaribo': 0.02}   # GUESS
MINES_FULL = 10                   # resorts with 10+ gold mines get the full district weight, none get 70% of it. GUESS
ADULT_SHARE = 0.55
BIRTH_RATE = 0.025                # births per person a year in the interior. GUESS
IQ_LOSS_PER_CHILD = 1.5
SRD_PER_IQ_POINT = 55000.0
CARE_SHARE_EXPOSED = 0.15
CARE_SHARE_MINERS = 0.10
COST_PER_CASE = 8000.0
GOV_HEALTH_SHARE = 0.9
ROYALTY_2026 = 0.99e9             # Staatsbegroting 2026
ROYALTIES_ALL_2026 = 4.9e9
ROYALTY_RATE = 0.045
MINER_PAY_MONTH = 18000.0         # GUESS, as in the population builder's camp miners
START = 2027


@dataclass(frozen=True)
class Policy:
    label: str
    note: str
    hg_cut: float = 0.0           # share of mercury per kg gold removed at full effect
    output_change: float = 0.0    # change in gold output (and workforce) at full effect
    recorded: float | None = None # share of gold paying royalty at full effect (None: unchanged)
    cost_bn: float = 0.0          # government cost a year at full effect, SRD bn
    capex_bn: float = 0.0         # one-off investment, spread over the ramp years
    ramp: int = 1                 # years to full effect


POLICIES = {
    'none': Policy('Today: no new policy', 'Mercury use goes on as now; activity follows the economy.'),
    'retorts': Policy('Retorts and training', 'Miners get retorts (capture mercury when burning amalgam) and training to stop '
                      'whole-ore amalgamation, as in the GEF GOLD+ and planetGOLD projects. Mercury per kg gold -35% '
                      'over 3 years; output unchanged. Cost SRD 0.12 bn a year (GUESS).',
                      hg_cut=0.35, cost_bn=0.12, ramp=3),
    'processing': Policy('Mercury-free processing centres', 'State-backed processing centres (gravity concentration, no '
                         'mercury) where miners bring ore; gold is weighed and bought there, so more of it pays royalty. '
                         'Mercury per kg gold -75% and output +8% (better recovery) over 5 years; recorded share up to 55%. '
                         'SRD 1.2 bn investment over the first 3 years and SRD 0.25 bn a year to run (GUESS).',
                         hg_cut=0.75, output_change=0.08, recorded=0.55, cost_bn=0.25, capex_bn=1.2, ramp=5),
    'ban': Policy('Mercury ban with enforcement', 'Mercury banned, border and river checks, raids on camps. Smuggling goes '
                  'on, so mercury per kg gold -60%; a quarter of miners stop or move to French Guiana or Guyana; more gold '
                  'is sold informally (recorded share 28%). Enforcement SRD 0.6 bn a year (GUESS). Over 2 years.',
                  hg_cut=0.60, output_change=-0.25, recorded=0.28, cost_bn=0.6, ramp=2),
}


def gold_value_srd(kg: float) -> float:
    return kg * OZ_PER_KG * GOLD_USD_PER_OZ * SRD_PER_USD


RECORDED_2026 = ROYALTY_2026 / (ROYALTY_RATE * gold_value_srd(OUTPUT_KG_2026))


def resort_weight(district: str, gold_mines: int) -> float:
    """share of a resort's people that eat river fish from mining areas, relative to the most exposed villages"""
    return DISTRICT_EXPOSURE.get(district, 0.02) * (0.7 + 0.3 * min(1.0, gold_mines / MINES_FULL))


def exposed_people(resorts: list[dict]) -> float:
    """resorts: {district, persons, gold_mines}"""
    return sum(r['persons'] * resort_weight(r['district'], r.get('gold_mines', 0)) for r in resorts)


def ramp(policy: Policy, year: int) -> float:
    if year < START:
        return 0.0
    return min(1.0, (year - START + 1) / policy.ramp)


def project(activity: dict[int, float], census_workers: dict[int, int], exposed: dict[int, float], policy_key: str) -> list[dict]:
    """One row per year. activity: year -> small-scale gold activity index (2026 = 100) from the run;
    census_workers: year -> small-scale miners in the run's households; exposed: year -> exposed people (see exposed_people)."""
    p = POLICIES[policy_key]
    years = sorted(activity)
    rows = []
    E = 1.0                                   # fish mercury relative to 2026
    cleared = CLEARED_HA_2026
    water0 = HG_T_2026 * (1 - AIR_SHARE)
    for y in years:
        a = activity[y] / 100.0
        r = ramp(p, y)
        size = a * (1 + r * p.output_change)
        workers = WORKERS_2026 * size
        kg = OUTPUT_KG_2026 * size
        hg_kg = HG_PER_KG * (1 - r * p.hg_cut)
        hg = kg * hg_kg / 1000
        water = hg * (1 - AIR_SHARE)
        if y > years[0]:
            E += (water / water0 - E) / FISH_LAG_YEARS
            cleared += HA_PER_YEAR_2026 * kg / OUTPUT_KG_2026
        ha = HA_PER_YEAR_2026 * kg / OUTPUT_KG_2026
        high_share = min(0.95, HIGH_SHARE_2026 * E)
        exp_people = exposed.get(y, exposed.get(years[0], 0.0))
        high = exp_people * high_share
        births = high * BIRTH_RATE
        iq = births * IQ_LOSS_PER_CHILD * E
        miners_care = workers * CARE_SHARE_MINERS * (hg_kg / HG_PER_KG)
        care = high * ADULT_SHARE * CARE_SHARE_EXPOSED + miners_care
        health = care * COST_PER_CASE
        recorded = RECORDED_2026 + r * ((p.recorded if p.recorded is not None else RECORDED_2026) - RECORDED_2026)
        value = gold_value_srd(kg)
        royalty = ROYALTY_RATE * value * recorded
        capex = p.capex_bn * 1e9 / min(3, p.ramp) if p.capex_bn and START <= y < START + min(3, p.ramp) else 0.0
        policy_cost = r * p.cost_bn * 1e9 + capex
        gov_health = GOV_HEALTH_SHARE * health
        cw = census_workers.get(y, 0)
        rows.append({
            'year': y,
            'workers': round(workers), 'workers_census_households': cw, 'workers_census_camps': round(CAMP_WORKERS * a),
            'workers_not_in_census': max(0, round(workers - cw - CAMP_WORKERS * a)),
            'gold_t': round(kg / 1000, 2), 'gold_value_srd_bn': round(value / 1e9, 1),
            'miners_pay_srd_bn': round(workers * MINER_PAY_MONTH * 12 / 1e9, 2),
            'mercury_t': round(hg, 1), 'mercury_air_t': round(hg * AIR_SHARE, 1), 'mercury_water_soil_t': round(water, 1),
            'mercury_kg_per_kg_gold': round(hg_kg, 2),
            'forest_cleared_ha_year': round(ha), 'forest_cleared_ha_total': round(cleared),
            'forest_co2_kt': round(ha * CO2_T_PER_HA / 1000), 'turbidity_idx': round(100 * kg / OUTPUT_KG_2026, 1),
            'fish_mercury_idx': round(100 * E, 1),
            'people_exposed': round(exp_people), 'people_high_mercury': round(high), 'high_mercury_pct': round(100 * high_share, 1),
            'births_high_mercury': round(births), 'iq_points_lost': round(iq), 'future_earnings_lost_srd_m': round(iq * SRD_PER_IQ_POINT / 1e6, 1),
            'people_needing_care': round(care), 'miners_needing_care': round(miners_care),
            'health_cost_srd_m': round(health / 1e6, 1), 'gov_health_cost_srd_m': round(gov_health / 1e6, 1),
            'recorded_share_pct': round(100 * recorded, 1),
            'royalty_srd_bn': round(royalty / 1e9, 3), 'policy_cost_srd_bn': round(policy_cost / 1e9, 3),
            'budget_net_srd_bn': round((royalty - gov_health - policy_cost) / 1e9, 3),
        })
    return rows


def compare(policy_rows: list[dict], today_rows: list[dict]) -> list[dict]:
    """per year: policy minus today, for the numbers that matter for the budget, health and environment"""
    keys = ['mercury_t', 'people_high_mercury', 'iq_points_lost', 'gov_health_cost_srd_m', 'royalty_srd_bn',
            'policy_cost_srd_bn', 'budget_net_srd_bn', 'forest_cleared_ha_year', 'workers', 'miners_pay_srd_bn']
    t = {r['year']: r for r in today_rows}
    return [{'year': r['year'], **{k: round(r[k] - t[r['year']][k], 3) for k in keys}} for r in policy_rows if r['year'] in t]


def resort_exposure(resorts: list[dict], high_share_pct: float) -> list[dict]:
    """per resort: people with high mercury this year (for the map)"""
    out = []
    for r in resorts:
        wgt = resort_weight(r['district'], r.get('gold_mines', 0))
        out.append({'area_id': r['area_id'], 'gold_mines': r.get('gold_mines', 0),
                    'hg_high_pct': round(wgt * high_share_pct, 1), 'hg_high_people': round(r['persons'] * wgt * high_share_pct / 100)})
    return out


def assumptions() -> list[str]:
    return [
        f'Workforce {WORKERS_2026:,} in 2026 (planetGOLD 10,000-20,000; IUCN 12,000-15,000); the census finds about 6,650 of them.',
        f'Output {OUTPUT_KG_2026 / 1000:.0f} t gold in 2026 (Planning Office 2022); gold price USD {GOLD_USD_PER_OZ:,.0f}/oz (GUESS).',
        f'Mercury {HG_T_2026:.0f} t a year released (planetGOLD), {HG_PER_KG:.1f} kg per kg gold; {AIR_SHARE:.0%} to air (GUESS).',
        f'Forest cleared: 41,000 ha by 2019 (UNDP), {HA_PER_YEAR_2026:,.0f} ha a year since (GUESS); {CO2_T_PER_HA:.0f} t CO2 per ha (GUESS).',
        f'Fish mercury follows river mercury with an {FISH_LAG_YEARS:.0f}-year lag (GUESS).',
        f'{HIGH_SHARE_2026:.0%} of fully exposed villagers above 2 ug/g hair mercury in 2026 (GUESS from interior studies); district weights GUESS.',
        f'{IQ_LOSS_PER_CHILD} IQ points lost per child of a highly exposed mother (Axelrad 2007), SRD {SRD_PER_IQ_POINT:,.0f} per point (GUESS).',
        f'{CARE_SHARE_EXPOSED:.0%} of highly exposed adults and {CARE_SHARE_MINERS:.0%} of miners need care, SRD {COST_PER_CASE:,.0f} a year each, {GOV_HEALTH_SHARE:.0%} paid by government (GUESS).',
        f'Royalties SRD 0.99 bn in 2026 (Staatsbegroting 2026, of SRD 4.9 bn royalties in all); {ROYALTY_RATE:.1%} rate, so {RECORDED_2026:.0%} of the gold pays royalty.',
        'Policy costs and effects are GUESSES in the range of the GEF GOLD+ and planetGOLD projects.',
    ]
