"""Taxes and the state budget: what households pay, what the state pays them, and how oil money and extra tax revenue
flow through the budget.

Sources (figures in SRD, 2026):
- Wet Staatsbegroting 2026 (S.B. 2026 no. 82, Ministry of Finance and Planning, Afdeling 7): income and wage tax on
  natural persons 18.27 bn, VAT (BTW) 10.54 bn, fuel excise (verbruiksbelasting motorbrandstoffen) 3.74 bn, import
  duties 5.64 bn, all taxes 42.56 bn, non-tax revenue 13.74 bn; wages and salaries of all ministries 16.56 bn (plus
  1.74 bn social premiums), AOV fund 3.34 bn, child allowance (AKB) 0.29 bn, financial assistance to vulnerable households
  1.07 bn and to people with a disability 1.34 bn, the social programme 3.0 bn, electricity subject subsidy 2.4 bn,
  interest 5.84 bn; operational spending of all ministries 21.9 bn and programmes 55.0 bn.
- Wage tax (Wet Loonbelasting, S.B. 2024 no. 2, unchanged for 2025-2026 by S.B. 2025 no. 129 except overtime): tax-free
  SRD 108,000 a year, fixed deduction SRD 4,800, then 8% up to 42,000, 18% to 84,000, 28% to 126,000, 38% above.
- VAT 10% since 1 January 2023 (Wet BTW).

How the model uses them: household incomes stay as the survey measured them (after tax); the taxes are computed on
those incomes for the budget. Because the survey sees fewer high earners and less self-employed income than the tax
office does, the model's own tax totals are scaled so 2026 matches the budget; from there they move with the model's
incomes, jobs and fuel use. The scale factors are part of the validation (how far the survey is from the budget).
"""
from __future__ import annotations

import numpy as np

# ---- 2026 budget (bn SRD)
BUDGET_2026 = {
    'income_tax': 18.27, 'vat': 10.54, 'fuel_excise': 3.74, 'import_duties': 5.64, 'other_taxes': 4.37,   # 42.56 in all
    'non_tax': 13.74,
    'wages': 16.56 + 1.74, 'aov': 3.34, 'child_allowance': 0.29, 'social_assistance': 1.07 + 1.34 + 3.0,
    'electricity_subsidy': 2.4, 'interest': 5.84,
    'total_spending': 21.93 + 55.04,
}

# ---- tax rules
WAGE_TAX_FREE = 108_000.0
WAGE_TAX_DEDUCTION = 4_800.0
WAGE_TAX_BRACKETS = [(42_000.0, 0.08), (84_000.0, 0.18), (126_000.0, 0.28), (float('inf'), 0.38)]
EMPLOYEE = {'employee_private', 'employee_government', 'employee_parastatal', 'employee_private_household'}
SELF_EMPLOYED_COMPLIANCE = 0.35      # share of own-account and employers' income that is declared. GUESS
VAT_RATE = 0.10
VAT_BASE_SHARE = 0.55                # share of household spending that carries VAT (basic food and rent exempt). GUESS
SAVING_TOP = 0.20                    # richest households save a fifth of their income, the poorest nothing. GUESS
FUEL_EXCISE_SRD_L = 3.74e9 / (262e6 + 397e6)   # the budget's excise over petrol (262 Ml) and diesel (397 Ml), EIA 2023


def wage_tax(annual: np.ndarray) -> np.ndarray:
    taxable = np.maximum(np.asarray(annual, float) - WAGE_TAX_FREE - WAGE_TAX_DEDUCTION, 0.0)
    out = np.zeros(len(taxable)); lo = 0.0
    for hi, rate in WAGE_TAX_BRACKETS:
        out += np.clip(taxable - lo, 0.0, hi - lo) * rate
        lo = hi
    return out


def household_taxes(earn_month: np.ndarray, employee: np.ndarray, ph: np.ndarray, n_hh: int, income_month: np.ndarray,
                    fuel_l_month: np.ndarray) -> dict[str, np.ndarray]:
    """taxes per household per month: income tax (wage tax; self-employed declare part), VAT on spending, fuel excise"""
    t_person = wage_tax(earn_month * 12) / 12 * np.where(employee, 1.0, SELF_EMPLOYED_COMPLIANCE)
    income_tax = np.bincount(ph, weights=t_person, minlength=n_hh)
    rank = (np.argsort(np.argsort(income_month)) + 0.5) / max(1, len(income_month))
    spending = income_month * (1 - SAVING_TOP * rank)
    vat = spending * VAT_BASE_SHARE * VAT_RATE / (1 + VAT_RATE)
    fuel = fuel_l_month * FUEL_EXCISE_SRD_L
    return {'income_tax': income_tax, 'vat': vat, 'fuel_excise': fuel}


class Budget:
    """the state budget year by year: modelled items move with the households; the rest stays at 2026 in real terms"""

    def __init__(self):
        self.scale: dict[str, float] = {}       # budget 2026 / model 2026, per item

    def year(self, model: dict[str, float], extra: dict[str, float], oil_revenue: float, oil_spent: float, debt_repaid: float,
             debt_interest: float) -> dict:
        """model: this year's modelled totals in bn SRD a year (taxes paid, wages, AOV, child allowance, assistance,
        electricity subsidy), scaled so 2026 is the budget; extra: what the oil money adds on top (bn SRD, not scaled)"""
        if not self.scale:
            self.scale = {k: (BUDGET_2026[k] / v if v > 0 else 1.0) for k, v in model.items()}
        b = {k: v * self.scale[k] + extra.get(k, 0.0) for k, v in model.items()}
        b['interest'] = max(0.0, BUDGET_2026['interest'] - debt_interest * debt_repaid / 1e9)
        b['oil_revenue'] = oil_revenue / 1e9
        fixed_rev = BUDGET_2026['import_duties'] + BUDGET_2026['other_taxes'] + BUDGET_2026['non_tax']
        modelled_spend = sum(BUDGET_2026[k] for k in ('wages', 'aov', 'child_allowance', 'social_assistance', 'electricity_subsidy', 'interest'))
        other_spend = BUDGET_2026['total_spending'] - modelled_spend
        b['revenue'] = b['income_tax'] + b['vat'] + b['fuel_excise'] + fixed_rev + b['oil_revenue']
        b['spending'] = (b['wages'] + b['aov'] + b['child_allowance'] + b['social_assistance'] + b['electricity_subsidy']
                         + b['interest'] + other_spend)
        b['balance'] = b['revenue'] - b['spending']
        b['taxes_paid_by_households'] = b['income_tax'] + b['vat'] + b['fuel_excise']
        return {f'budget_{k}_srd_bn': round(v, 2) for k, v in b.items()} | {
            'budget_scale_' + k: round(v, 2) for k, v in self.scale.items()}
