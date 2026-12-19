# How the model compares with official figures (2026)

The model's starting year (2026, no oil yet) next to published numbers. "Model" is what the synthetic households add
up to; "official" is the source in the last column. Money in SRD, 2026 prices.

## Checked and close

| What | Model | Official | Source |
| --- | --- | --- | --- |
| Households | 171,715 | 171,715 | Census 2024 (by construction) |
| People | 627,152 | 627,152 (private households) | Census 2024 (by construction) |
| People in poverty | 17.1% | about 17% | Survey of Living Conditions 2022 (calibrated) |
| Electricity peak (system) | 252 MW | 280-290 MW | EBS / EAS 2025-2026: 282 MW before the population step; needs recalibrating |
| Vehicles a day, Wijdenbosch bridge | ~29,000 | ~26,800 | press reports |
| Child allowance (AKB) | 0.28 bn | 0.29 bn | Budget 2026, Social Affairs 12404 |
| AOV paid to households | 3.34 bn | 3.34 bn (AOV fund) | Budget 2026, Social Affairs 12403 |
| Government wage bill | 15.5 bn | 16.6 bn (+1.7 bn premiums) | Budget 2026, all ministries, cost category 610 |
| Population growth | +0.8% a year | about +0.9% a year | births 17.3 and deaths 6.65 per 1,000, net migration -1,000 (World Bank / OWID 2023) |
| Household petrol | 164 Ml (trips) / 237 Ml (survey) | 262 Ml petrol in all | EIA 2023 |

## Too low: the survey sees less income than the tax office

| What | Model | Budget 2026 | Model / budget |
| --- | --- | --- | --- |
| Income and wage tax, natural persons | 7.5 bn | 18.27 bn | 41% |
| VAT (BTW) | 3.4 bn | 10.54 bn | 33% |
| Fuel excise | 1.3 bn | 3.74 bn | 36% |
| Social assistance (FB, disability, social programme) | 1.8 bn | 5.41 bn | 33% |
| Electricity subject subsidy | 0.37 bn | 2.4 bn | 15% |

- **Income tax**: the model applies the wage tax law (S.B. 2024 no. 2: tax-free SRD 108,000 a year, then 8 / 18 / 28 /
  38%) to every worker's earnings, with a third of self-employed income declared. It reaches 41% of the budget. The
  Survey of Living Conditions, like most household surveys, has few high earners, and people report their income after
  tax. Business owners and the self-employed also pay more than the survey suggests.
- **VAT and fuel excise**: the model counts only what households pay. Businesses, the government and visitors pay the
  rest (VAT on purchases that are not refunded, diesel for trucks, generators and mining).
- **Social assistance**: the budget's SRD 3.0 bn social programme (koopkrachtversterking and others) is larger than the
  supplements households report.
- **Electricity subsidy**: the household subject subsidy by kWh block (S.B. 2024 no. 42) gives 0.37 bn; the budget's 2.4 bn
  probably also covers part of EBS's cost gap.

What the model does with this: the budget lines start at the 2026 budget (each line scaled by budget / model) and then
move with the households' incomes, jobs and fuel use. What the oil money adds is not scaled.

**Next step**: give the richest households a heavier tail (a Pareto top fitted to the income tax), so incomes, taxes and
spending agree without scale factors.

## The 2026 budget in the model

Revenue (excluding loans) SRD 56.3 bn: income tax 18.3, VAT 10.5, import duties 5.6, fuel excise 3.7, other taxes 4.4,
non-tax revenue 13.7. Spending SRD 77.0 bn: operational 21.9, programmes 55.0. Balance **-20.7 bn**.

With oil money (half saved), 2030: revenue 121 bn (oil 49 bn), spending 107 bn, balance +14 bn before 24.6 bn goes into
the savings fund and 7.4 bn into paying off debt. So the oil money covers today's deficit first: about 40% of it.

## Not checked yet

- Income and spending by income group against the 2022 survey's deciles (the population is built from them).
- Prices: the model works in real 2026 prices; ABS CPI (12-month inflation 10% in late 2024) is not modelled.
- Employment by industry against ABS labour statistics.
- Traffic counts on other roads (none published), flooded streets (no flood map yet).
