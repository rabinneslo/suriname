"""Electricity, rooftop solar and tariff rules of the simulation (sim/power.py)."""
import pathlib
import sys

import numpy as np
import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'sim'))
import power as P  # noqa: E402


def test_calibration_hits_the_residential_sales_target():
    kwh = np.array([300.0, 500.0, 0.0, 400.0])
    grid = np.array([True, True, False, True])
    f = P.calibration_factor(kwh, grid, target_gwh=0.0144)        # 1,200 kWh/month = 0.0144 GWh/yr
    assert f == pytest.approx(1.0)
    assert 12 * (kwh[grid] * P.calibration_factor(kwh, grid, 0.0288)).sum() / 1e6 == pytest.approx(0.0288)


def test_targets_follow_from_the_sources():
    assert 1450 < P.TOTAL_SALES_GWH_2026 < 1600                  # EBS sold 1,461 GWh in 2019
    assert P.RESIDENTIAL_SALES_GWH_2026 == pytest.approx(0.47 * P.TOTAL_SALES_GWH_2026)


def test_solar_day_shape_and_yearly_yield():
    d = P.solar_day(10)
    assert d[:6].sum() == 0 and d[19:].sum() == 0                 # dark before 6:00 and after 19:00
    assert d.argmax() in (11, 12)
    year = sum(P.solar_day(m).sum() * n for m, n in zip(range(1, 13), [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]))
    assert year == pytest.approx(P.YIELD_KWH_PER_KWP, rel=0.01)
    assert P.solar_day(10).sum() > P.solar_day(6).sum()             # dry season sunnier than the rainy season


def test_cloud_factor_bounded_with_mean_one():
    rng = np.random.default_rng(1)
    c = np.array([P.cloud_factor(rng) for _ in range(5000)])
    assert c.min() >= 0.4 and c.max() <= 1.21
    assert c.mean() == pytest.approx(1.0, abs=0.02)


def test_system_size_rounded_and_clipped():
    assert P.system_kwp(np.array([100.0, 500.0, 5000.0])).tolist() == [2.0, 3.5, 10.0]


def test_only_owners_with_a_roof_on_the_grid_are_eligible():
    ok = P.eligible_roof(np.array(['owned_by_member', 'rent_private_or_company', 'owned_by_family', 'owned_by_member']),
                         np.array(['detached', 'detached', 'apartment', 'detached']),
                         np.array([True, True, True, False]))
    assert ok.tolist() == [True, False, False, False]


def test_uptake_rises_with_income_and_over_time():
    rank = np.array([0.5, 0.8, 0.9, 0.99])
    t35 = P.uptake_target(rank, 2035)
    assert np.all(np.diff(t35) > 0)
    assert t35[0] < 0.001 and 0.3 < t35[-1] <= P.SOLAR_MAX
    assert np.all(P.uptake_target(rank, 2030) < t35)
    assert P.uptake_target(rank, 2026).sum() == 0


def test_adoption_is_permanent_and_only_eligible():
    rank = np.array([0.99, 0.99, 0.99, 0.2])
    draw = np.array([0.01, 0.01, 0.9, 0.01])
    new = P.adopt(np.array([False, True, False, False]), np.array([True, True, True, True]), rank, draw, 2035)
    assert new.tolist() == [True, False, False, False]          # already has panels / draw too high / too poor
    assert not P.adopt(np.zeros(1, bool), np.zeros(1, bool), np.array([0.99]), np.array([0.0]), 2035)[0]


def test_tariff_blocks_follow_the_2024_decree():
    assert P.BLOCK_RATE[0] == pytest.approx(1.785 * 1.07 ** 3)
    assert P.blocks(np.array([400.0]))[0] == pytest.approx(400 * P.BLOCK_RATE[0])
    assert P.blocks(np.array([1000.0]))[0] == pytest.approx(400 * P.BLOCK_RATE[0] + 500 * P.BLOCK_RATE[1] + 100 * P.BLOCK_RATE[2])
    assert P.marginal_rate(np.array([0.0, 400.0, 401.0, 2000.0])).tolist() == pytest.approx(
        [P.BLOCK_RATE[0], P.BLOCK_RATE[0], P.BLOCK_RATE[1], P.BLOCK_RATE[3]])


def test_subject_subsidy_blocks():
    assert P.subject_subsidy(np.array([100.0, 150.0, 151.0, 480.0, 900.0, 901.0])).tolist() == [85, 85, 150, 300, 400, 0]


def test_bill_designs():
    imp, exp = np.array([600.0]), np.array([200.0])
    decree = P.bill(imp, exp, 'decree_115')[0]
    assert decree == pytest.approx(P.BASE_FEE + P.blocks(imp)[0] - 1.15 * P.BLOCK_RATE[1] * 200)
    assert P.bill(imp, exp, 'net_metering')[0] == pytest.approx(P.BASE_FEE + P.blocks(np.array([400.0]))[0])
    assert P.bill(imp, exp, 'net_billing')[0] == pytest.approx(P.BASE_FEE + P.blocks(imp)[0] - P.AVOIDED_COST * 200)
    assert P.bill(np.array([0.0]), np.array([900.0]), 'decree_115')[0] == P.BASE_FEE    # minimumrekening
    # cost-recovery rates: energy rates scale, the net-billing export price does not
    assert P.bill(imp, exp, 'net_billing', k=2)[0] == pytest.approx(P.BASE_FEE + 2 * P.blocks(imp)[0] - P.AVOIDED_COST * 200)
    assert P.bill(imp, exp, 'decree_115', k=2)[0] - P.BASE_FEE == pytest.approx(2 * (decree - P.BASE_FEE))
    with pytest.raises(ValueError):
        P.bill(imp, exp, 'free')


def _households():
    use = np.array([1200.0, 900.0, 300.0, 250.0])
    gen = np.array([700.0, 0.0, 0.0, 0.0])
    exp = np.array([400.0, 0.0, 0.0, 0.0])
    imp = use - (gen - exp)
    return use, imp, exp, gen, np.full(4, 1000.0), np.ones(4, bool)   # each stands for 1,000 households


def test_no_panels_no_effect():
    use = np.array([500.0, 300.0]); z = np.zeros(2)
    e = P.price_effect(use, use, z, z, np.ones(2), np.ones(2, bool), 800.0)
    assert e['lost_revenue_srd_mn'] == 0 and e['avoided_fuel_srd_mn'] == 0 and e['cost_recovery_price_rise_pct'] == 0


def test_price_effect_accounting():
    use, imp, exp, gen, w, grid = _households()
    e = P.price_effect(use, imp, exp, gen, w, grid, 0.0, 'net_billing', subsidy=False)
    lost = 12000 * (P.bill(use[:1], np.zeros(1), 'net_billing')[0] - P.bill(imp[:1], exp[:1], 'net_billing')[0])
    assert e['lost_revenue_srd_mn'] == pytest.approx(lost / 1e6, abs=0.05)
    avoided = 12000 * (300 / (1 - P.LOSSES) + 400) * P.AVOIDED_COST
    assert e['avoided_fuel_srd_mn'] == pytest.approx(avoided / 1e6, abs=0.05)
    assert e['state_cost_change_srd_mn'] == pytest.approx(e['lost_revenue_srd_mn'] - e['avoided_fuel_srd_mn'], abs=0.1)


def test_below_cost_tariffs_make_solar_save_the_state_money_but_cost_recovery_tariffs_raise_prices():
    use, imp, exp, gen, w, grid = _households()
    e = P.price_effect(use, imp, exp, gen, w, grid, 0.0, 'net_metering', subsidy=False)
    assert e['avg_residential_tariff_srd_kwh'] < P.AVOIDED_COST < P.AVG_COST
    assert e['state_cost_change_srd_mn'] < 0                # fuel saved is worth more than the bills lost
    assert e['cost_recovery_price_rise_pct'] > 0            # once every kWh pays its full cost, others pay more
    assert e['median_non_solar_extra_srd_month'] > 0


def test_subsidy_changes_when_net_use_drops_into_a_block():
    use, imp, exp, gen, w, grid = _households()
    e = P.price_effect(use, imp, exp, gen, w, grid, 0.0, 'net_metering', subsidy=True)
    # 1,200 kWh use, 900 imported, 400 exported -> 500 kWh net: from no subsidy to SRD 300 a month
    assert e['subject_subsidy_change_srd_mn'] == pytest.approx(12000 * 300 / 1e6, abs=0.05)


def test_payback():
    assert P.payback_years(np.array([4.0]), np.array([1000.0]), np.ones(1)) == pytest.approx(4000 * P.SRD_PER_USD / 12000, abs=0.1)
    assert P.payback_years(np.array([4.0]), np.array([0.0]), np.ones(1)) is None


def test_nonres_load_adds_up_to_its_sales():
    days = 5 * P.nonres_mw(0, 1.0, 2026).sum() + P.nonres_mw(1, 1.0, 2026).sum() + P.nonres_mw(2, 1.0, 2026).sum()
    assert days / 7 * 365 / 1000 == pytest.approx(P.NONRES_SALES_GWH_2026, rel=0.001)
    wk = P.nonres_mw(0, 1.0, 2026)
    assert wk[11] > wk[3] and wk[11] > P.nonres_mw(2, 1.0, 2026)[11]
    assert P.nonres_mw(0, 1.0, 2030).sum() > wk.sum()


def test_grid_summary_evening_peak_is_not_relieved_by_solar():
    hours = [{'hour': 12, 'res_gross_mw': 100, 'solar_mw': 30, 'nonres_mw': 120},
             {'hour': 19, 'res_gross_mw': 150, 'solar_mw': 0, 'nonres_mw': 100}]
    g = P.grid_summary(hours, capacity_mw=200)
    assert g['system_peak_hour'] == 19
    assert g['system_peak_mw'] == g['system_peak_mw_no_solar'] == round(250 / (1 - P.LOSSES))
    assert g['peak_relief_mw'] == 0
    assert g['midday_peak_mw_no_solar'] - g['midday_peak_mw'] == round(220 / (1 - P.LOSSES)) - round(190 / (1 - P.LOSSES))
    assert g['shortfall_mw'] == g['system_peak_mw'] - 200


def test_grid_summary_midday_peak_is_relieved():
    hours = [{'hour': 12, 'res_gross_mw': 100, 'solar_mw': 50, 'nonres_mw': 200},
             {'hour': 19, 'res_gross_mw': 120, 'solar_mw': 0, 'nonres_mw': 100}]
    g = P.grid_summary(hours, capacity_mw=500)
    assert g['peak_relief_mw'] > 0 and g['shortfall_mw'] == 0


def test_battery_shifts_the_evening_peak():
    hours = [{'hour': 12, 'res_gross_mw': 100, 'solar_mw': 40, 'battery_mw': -20, 'nonres_mw': 120},
             {'hour': 18, 'res_gross_mw': 150, 'solar_mw': 0, 'battery_mw': 18, 'nonres_mw': 100}]
    g = P.grid_summary(hours, capacity_mw=200)
    assert g['system_peak_mw_solar_only'] == round(250 / (1 - P.LOSSES))
    assert g['system_peak_mw'] == round(232 / (1 - P.LOSSES))
    assert g['battery_peak_relief_mw'] == g['system_peak_mw_solar_only'] - g['system_peak_mw'] > 0
    assert 'battery_peak_relief_mw' not in P.grid_summary([{'hour': 18, 'res_gross_mw': 1, 'solar_mw': 0, 'nonres_mw': 1}])


def test_battery_economics_depend_on_the_feed_in_price():
    # without battery: 300 kWh exported, 500 imported; with it 270 of the 300 come back in the evening (90%)
    imp0, exp0 = np.array([500.0, 400.0]), np.array([300.0, 0.0])
    imp, exp = np.array([230.0, 400.0]), np.array([0.0, 0.0])
    bat, w = np.array([10.0, 0.0]), np.ones(2)
    e = P.battery_economics(imp0, exp0, imp, exp, bat, w, 'decree_115')
    # exports earn at least the tariff in every design (115%, fuel cost, or netted 1:1), so storing them only loses the
    # battery's 10%: the owner never earns the battery back
    assert e['battery_saving_srd_month'] < 0 and e['battery_payback_years'] is None
    assert e['net_billing_battery_saving_srd_month'] < 0
    assert e['battery_saving_srd_month'] < e['net_metering_battery_saving_srd_month'] < 0
    assert P.battery_economics(imp0, exp0, imp, exp, np.zeros(2), w) == {}


def test_avoided_fuel_counts_battery_losses():
    use = np.array([1000.0]); gen = np.array([600.0]); w = np.full(1, 1000.0); grid = np.ones(1, bool)
    no_bat = P.price_effect(use, np.array([700.0]), np.array([300.0]), gen, w, grid, 0.0, 'net_billing', subsidy=False)
    # battery stores the 300 kWh and gives back 270: imports fall by 270, nothing exported
    with_bat = P.price_effect(use, np.array([430.0]), np.array([0.0]), gen, w, grid, 0.0, 'net_billing', subsidy=False)
    assert with_bat['avoided_fuel_srd_mn'] == pytest.approx(12000 * 570 / (1 - P.LOSSES) * P.AVOIDED_COST / 1e6, abs=0.05)
    assert no_bat['avoided_fuel_srd_mn'] == pytest.approx(12000 * (300 / (1 - P.LOSSES) + 300) * P.AVOIDED_COST / 1e6, abs=0.05)
