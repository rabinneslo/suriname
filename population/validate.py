"""Compare the synthetic population with census 2024 tables and 2026 budget lines.
Usage: python3 -I validate.py census_tables.json OUTDIR"""
import sys, json, os
import numpy as np, pandas as pd
T = json.load(open(sys.argv[1])); OUT = sys.argv[2]
hh = pd.read_csv(os.path.join(OUT, 'households.csv')); P = pd.read_csv(os.path.join(OUT, 'persons.csv'), low_memory=False)
CQ = pd.read_csv(os.path.join(OUT, 'collective_quarters.csv'))
Pp = P[P.living_quarters == 'private_household']
DIST = ["Paramaribo","Wanica","Nickerie","Coronie","Saramacca","Commewijne","Marowijne","Para","Brokopondo","Sipaliwini"]
rows = []
def add(topic, item, census, synth, note=''):
    rows.append(dict(topic=topic, item=item, census_or_benchmark=census, synthetic=synth,
                     diff_pct=round(100 * (synth - census) / census, 1) if census else None, note=note))
for d in DIST:
    add('households', d, T['H01_size'][d][0], int((hh.district == d).sum()))
    add('persons_private', d, None, int((Pp.district == d).sum()))
for k, lab in enumerate(['1','2','3','4','5','6','7','8','9','10+']):
    add('household_size', lab, T['H01_size']['Totaal'][k + 1], int((hh.hh_size.clip(upper=10) == k + 1).sum()))
for k, c in enumerate(['single','couple_no_children','couple_with_children','mother_with_children','father_with_children','extended','composite']):
    add('composition', c, T['H04a_comp']['Totaal'][k + 1], int((hh.composition == c).sum()))
add('head_sex', 'female heads', T['H05a_comp_sex']['Totaal']['Vrouw'][0], int((hh.head_sex == 'F').sum()))
A3 = T['A03_pop']['Totaal']
for g in ['0-4','15-19','30-34','45-49','60-64','75-79']:
    lo = int(g.split('-')[0]); add('age (incl. collective in census)', g, A3[g][0], int(((P.age >= lo) & (P.age < lo + 5)).sum()))
for d in DIST:
    add('employed', d, T['G02a_labour'][d][1], int(((P.district == d) & (P.labour_status == 'employed')).sum()), 'incl. collective quarters and gold-field camps')
add('collective quarters', 'people in institutions and gold-field camps', 10856, int((P.living_quarters != 'private_household').sum()))
add('employed', 'government employees share %', 26.6, round(100 * (P.employment_position == 'employee_government').sum() / (P.labour_status == 'employed').sum(), 1))
slc = dict(education_health=16.1, administrative_services=14.7, other_services=14.0, construction=8.1, manufacturing=7.0, transport=6.6,
           agriculture=6.3, public_administration=6.2, retail=6.1, hospitality=5.4, utilities=3.0, mining=3.7, household_employer=2.8)
sh = P[P.labour_status == 'employed'].sector.value_counts(normalize=True) * 100
for s, v in slc.items(): add('sector share % (SLC 2022)', s, v, round(sh.get(s, 0), 1))
for item, col in [('car','n_car'),('airco','has_airco'),('internet','has_internet'),('fridge','has_fridge')]:
    lab = {'car':'Personenauto/ Mini-bus','airco':'Airconditioner','internet':'Internetaansluiting','fridge':'Koelkast'}[item]
    src = T['J17_transport'] if item == 'car' else T['J16_assets']
    add('ownership share %', item, round(100 * src[lab]['own'][0] / (src[lab]['own'][0] + src[lab]['not'][0]), 1), round(100 * hh[col].mean(), 1))
# money
pp = 100 * (hh.below_poverty_line * hh.hh_size).sum() / hh.hh_size.sum()
add('poverty', 'persons below national line % (WB 2022, consumption)', 17.6, round(pp, 1), 'calibrated per region via non-cash + informal income')
pc = 100 * ((hh.income_cash < hh.poverty_line) * hh.hh_size).sum() / hh.hh_size.sum()
add('poverty', 'persons below line on cash income only %', None, round(pc, 1))
add('income', 'non-cash + informal as % of total household income', None, round(100 * (hh.income_inkind + hh.income_informal).sum() / hh.income_total.sum(), 1))
add('budget 2026 (SRD m/yr)', 'AOV fund', 3335.5, round((hh.aov.sum() + 1000 * (hh.aov > 0).astype(int).mul(hh.n_elderly_60plus).sum()) * 12 / 1e6, 1), 'AOV 2,250 + SRD 1,000 supplement')
add('budget 2026 (SRD m/yr)', 'Algemene Kinderbijslag', 291.7, round(hh.akb.sum() * 12 / 1e6, 1))
add('budget 2026 (SRD m/yr)', 'Fin. bijstand mensen met beperking', 1366.1, round(hh.fbmmeb.sum() * 12 / 1e6, 1))
add('budget 2026 (SRD m/yr)', 'Fin. bijstand zwakke huishoudens', 1070.1, round(hh.fbhh.sum() * 12 / 1e6, 1))
add('budget 2026 (SRD m/yr)', 'KKV SRD 1,800 if eligible', 3000.0, round(hh.kkv_eligible.sum() * 1800 * 12 / 1e6, 1))
add('benefit clients', 'FBMMEB clients Q1 2026', 23734, int((P.fbmmeb > 0).sum()))
F = 2.126  # ABS CPI 2022 average -> Jul-Sep 2026
add('SLC 2022 x CPI', 'mean total income per person vs mean consumption per person', round(5042 * F), round(hh.income_total.sum() / hh.hh_size.sum()))
add('SLC 2022 x CPI', 'remittances: share of households %', 25.7, round(100 * (hh.remittances > 0).mean(), 1))
add('SLC 2022 x CPI', 'home production: share of households %', 60.7, round(100 * (hh.income_inkind > 0).mean(), 1))
add('SLC 2022 x CPI', 'other pensions: share of households %', 16.4, round(100 * (hh.occ_pension > 0).mean(), 1))
add('SLC 2022 x CPI', 'AOV: share of households %', 33.8, round(100 * (hh.aov > 0).mean(), 1))
add('SLC 2022 x CPI', 'median household cash income (SLC = reported, a lower bound)', round(6654 * F), int(hh.income_cash.median()))
# ---- ABS statistics ----
emp = P[P.labour_status == 'employed']
gov = emp[emp.employment_position == 'employee_government']
add('ABS civil servants (Dec 2025)', 'headcount (excl. hospitals, foundations, parastatals)', 55684, len(gov))
add('ABS civil servants (Dec 2025)', 'average gross salary SRD/month', 21327, round(gov.earnings.mean()), 'synthetic = 2026 level')
add('ABS civil servants (Dec 2025)', 'salary bill SRD m/month', 1187.6, round(gov.earnings.sum() / 1e6, 1))
big = emp[emp.mining_subsector.isin(['oil_state_company','oil_private_contractor','large_scale_gold'])]
add('ABS large enterprises (2024)', 'mining employees', 4836, len(big))
add('ABS large enterprises (2024)', 'government employees', 61017, len(gov) + 0)
# labour cost per employee 2024 (Table 2.1) /12, x1.18 wage growth to 2026, /1.15 employer costs => x1.026
for sec, lc in [('manufacturing', 264161), ('construction', 91613), ('retail', 243570), ('transport', 275224), ('hospitality', 109482)]:
    e = emp[(emp.sector == sec) & (emp.employment_position == 'employee_private')]
    add('ABS large enterprises (2024) avg wage SRD/month, 2026 terms', sec, round(lc / 12 * 1.026), round(e.earnings.mean()), 'large firms only (10+ staff); synthetic = all private employees')
ebs = hh.energy_source.isin(['grid_EBS', 'electricity_via_neighbours'])
add('EBS / EAS (2024)', 'household electricity sales MWh/month', 64705, round(hh.electricity_kwh_month[ebs].sum() / 1000), 'calibrated')
add('EBS / EAS (2024)', 'household connections (Nov 2024)', 172318, int(ebs.sum()), 'synthetic = census households on EBS grid')
add('EBS / EAS (2024)', 'kWh per connection per month', 376, round(hh.electricity_kwh_month[ebs].mean()))
# ABS Environment Statistics compendium 2024 (UN-hosted), 2023 values
piped = hh.drinking_water.str.startswith('piped')
add('ABS Environment Statistics 2024', 'SWM household water m3/year (2023)', 24.2e6, round(hh.water_m3_month.sum() * 12, -5), 'house + yard + standpipe use')
add('ABS Environment Statistics 2024', 'SWM connections (2023)', 142731, int((piped | (hh.drinking_water == 'bottled')).sum()), 'synthetic = piped or bottled drinking water; piped only = %d' % piped.sum())
add('ABS Environment Statistics 2024', 'LPG cooking gas tonnes/year (2023)', 22361, round(hh.lpg_kg_month.sum() * 12 / 1000), 'synthetic covers households only')
add('ABS Environment Statistics 2024', 'insured passenger cars (2023)', 166921, int(hh.n_car.sum()), 'second cars added for best-off owners; rest = company and rental cars')
add('ABS Environment Statistics 2024', 'insured mopeds (2023)', 37497, int(hh.has_scooter.sum()))
ssg = P[P.mining_subsector == 'small_scale_gold']
add('ABS Environment Statistics 2024', 'gold exports SRD bn/year (USD 1.83bn x 41)', 75.0, round(ssg.earnings.sum() * 12 / 1e9, 2), 'synthetic = yearly earnings of %d small-scale gold workers; census likely undercounts gold fields' % len(ssg))
V = pd.DataFrame(rows); V.to_csv(os.path.join(OUT, 'validation.csv'), index=False)
pd.set_option('display.width', 200); pd.set_option('display.max_rows', 200)
print(V.to_string(index=False))
print('\nmedian hh income', hh.income_total.median(), 'mean', round(hh.income_total.mean()), 'median earnings of workers', P[P.earnings > 0].earnings.median())
print(hh.groupby('residence_type').apply(lambda x: round(100*(x.below_poverty_line*x.hh_size).sum()/x.hh_size.sum(),1)))
