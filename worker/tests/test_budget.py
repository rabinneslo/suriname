"""Taxes and the state budget (sim/budget.py)."""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'sim'))
import budget as B  # noqa: E402


def test_wage_tax_follows_the_law():
    # S.B. 2024 no. 2: nothing up to 108,000 + 4,800; then 8% of the first 42,000
    t = B.wage_tax(np.array([100_000, 112_800, 154_800, 300_000]))
    assert t[0] == 0 and t[1] == 0
    assert abs(t[2] - 0.08 * 42_000) < 1e-6
    taxable = 300_000 - 112_800
    want = 0.08 * 42_000 + 0.18 * 42_000 + 0.28 * 42_000 + 0.38 * (taxable - 126_000)
    assert abs(t[3] - want) < 1e-6


def test_budget_starts_at_the_law_and_adds_oil_on_top():
    b = B.Budget()
    model = {'income_tax': 7.5, 'vat': 3.4, 'fuel_excise': 1.3, 'wages': 15.5, 'aov': 3.3, 'child_allowance': 0.28,
             'social_assistance': 1.8, 'electricity_subsidy': 0.37}
    y0 = b.year(model, {}, 0.0, 0.0, 0.0, 0.07)
    assert y0['budget_income_tax_srd_bn'] == 18.27 and y0['budget_balance_srd_bn'] < 0
    y1 = b.year({**model, 'income_tax': 15.0}, {'aov': 1.0}, 40e9, 10e9, 5e9, 0.07)
    assert y1['budget_income_tax_srd_bn'] == round(18.27 * 2, 2)
    assert y1['budget_aov_srd_bn'] == 4.34 and y1['budget_oil_revenue_srd_bn'] == 40.0
    assert y1['budget_interest_srd_bn'] < 5.84
