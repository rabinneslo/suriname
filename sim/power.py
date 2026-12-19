"""Electricity: calibration to EBS sales, rooftop solar, tariffs and the grid. Pure functions, unit-tested (sim/tests).

Sources (read 2026-12-19)
  * EBS Jaarverslag 2019: 1,461 GWh sold (1,334 GWh excluding Rosebel); cost of electricity 1.16 SRD/kWh against
    0.57 SRD/kWh revenue, at 7.55 SRD/USD (about USD 0.15 per kWh), state covers the gap.
  * IDB (SU-L1036 / CCREEE report card): residential customers 46% (2014) to 48% (2012) of the kWh sold.
  * Staatsbesluit S.B. 2024 no. 41 (Besluit Elektriciteitstarieven): household blocks 1.785 / 2.664 / 3.140 / 4.944
    SRD/kWh up to 400 / 900 / 1500 / above kWh a month (March 2024), +7% in July, September and November 2024;
    basistarief 212.31 SRD/month (1 phase); teruglevertarief (feed-in) 115% of the verbruikstarief.
  * Staatsbesluit S.B. 2024 no. 42 (subjectsubsidie): households up to 900 kWh/month get SRD 85 / 150 / 225 / 300 / 400
    a month for up to 150 / 300 / 450 / 500 / 900 kWh (set for March-June 2024, to be evaluated: GUESS that it continues).
  * Energie Autoriteit Suriname (Key News, 2026): peak about 230-240 MW in 2025, about 280 MW expected in 2026, shortfall
    of 60-80 MW, tightest around midday and 19:00-21:00. Minister (Rio Times, Nov 2026): up to 290 MW on hot days,
    shortfall about 80 MW, 120-140 MW by 2030 without new plants.
Numbers marked GUESS are assumptions to replace with data.
"""
from __future__ import annotations
import math
import numpy as np

SRD_PER_USD = 41.0                    # same as the economy model (Staatsbegroting 2026)

# ---------------------------------------------------------------- calibration targets (2026)
SYSTEM_PEAK_MW_2026 = 290.0           # minister, Oct 2026 (EAS: about 280 MW)
SYSTEM_LOAD_FACTOR = 0.68             # GUESS (typical for a small grid with airco load)
LOSSES = 0.12                         # GUESS: transmission and distribution losses and own use, share of generation
RESIDENTIAL_SHARE = 0.47              # IDB: 46% (2014) - 48% (2012) of kWh sold
TOTAL_SALES_GWH_2026 = SYSTEM_PEAK_MW_2026 * 8760 * SYSTEM_LOAD_FACTOR * (1 - LOSSES) / 1000   # about 1,520 GWh
RESIDENTIAL_SALES_GWH_2026 = RESIDENTIAL_SHARE * TOTAL_SALES_GWH_2026                         # about 715 GWh
NONRES_SALES_GWH_2026 = TOTAL_SALES_GWH_2026 - RESIDENTIAL_SALES_GWH_2026                     # about 805 GWh
NONRES_GROWTH = 0.03                  # GUESS: business and government use per year
FIRM_CAPACITY_MW = 210.0              # GUESS: 2026 peak 280-290 MW minus the reported 60-80 MW shortfall
GRID_SOURCES = ('grid_EBS', 'grid_government_DEV', 'electricity_via_neighbours')   # households whose kWh EBS sells

# ---------------------------------------------------------------- tariffs (SRD, 2026 prices = the 2024 decree after the 3 x 7% steps)
_STEP = 1.07 ** 3
BLOCK_UPTO = np.array([400.0, 900.0, 1500.0, np.inf])                       # kWh a month
BLOCK_RATE = np.array([1.785, 2.664, 3.140, 4.944]) * _STEP                  # SRD/kWh: 2.19, 3.26, 3.85, 6.06
BASE_FEE = 212.31                     # SRD/month, 1 phase (2 phase 294, 3 phase 350); the same with or without solar
FEED_IN_FACTOR = 1.15                 # S.B. 2024 no. 41, tabel 8: teruglevertarief = 115% of the verbruikstarief
SUBSIDY_UPTO = np.array([150.0, 300.0, 450.0, 500.0, 900.0])                 # S.B. 2024 no. 42
SUBSIDY_SRD = np.array([85.0, 150.0, 225.0, 300.0, 400.0])
TARIFF_DESIGNS = ('decree_115', 'net_metering', 'net_billing')

# ---------------------------------------------------------------- cost of supply (2026 SRD per kWh)
AVG_COST_USD = 0.15                   # EBS 2019: 1.16 SRD/kWh at 7.55 SRD/USD. GUESS that it holds in USD
AVOIDED_COST_USD = 0.13               # GUESS: fuel of the thermal plant that solar pushes out at midday (HFO/diesel)
AVG_COST = AVG_COST_USD * SRD_PER_USD
AVOIDED_COST = AVOIDED_COST_USD * SRD_PER_USD

# ---------------------------------------------------------------- rooftop solar
YIELD_KWH_PER_KWP = 1400.0            # GUESS: Paramaribo, Global Solar Atlas order of magnitude (1,350-1,450)
SOLAR_MONTH = {1: 0.90, 2: 0.95, 3: 1.00, 4: 0.95, 5: 0.85, 6: 0.85, 7: 0.95, 8: 1.08, 9: 1.18, 10: 1.18, 11: 1.10, 12: 0.92}  # GUESS: long dry season sunniest
SUNRISE, DAYLEN = 6.3, 12.2           # near the equator: about the same all year
COVER_SHARE = 0.8                     # GUESS: systems sized to cover 80% of the household's yearly use
KWP_MIN, KWP_MAX = 2.0, 10.0          # GUESS
KWP_EXISTING = 2.0                    # GUESS: size of the panels that census households already have
COST_USD_PER_WP = 1.0                 # GUESS: installed rooftop system, 2026
OWNER_TENURE = ('owned_by_member', 'owned_by_family', 'rent_to_buy')
ROOF_DWELLINGS = ('detached', 'semi_detached', 'with_business')
# uptake by 2035 among eligible households: SOLAR_MAX x logistic((income rank - SOLAR_MID) / SOLAR_WIDTH). GUESS:
# about 37% of the top decile, 20% around the 85th percentile, under 3% below the 75th percentile
SOLAR_MAX, SOLAR_MID, SOLAR_WIDTH = 0.40, 0.85, 0.04
SOLAR_START, SOLAR_FULL = 2027, 2035  # uptake grows linearly from 1/9 of the 2035 level in 2027

# ---------------------------------------------------------------- home batteries (scenario oil_balanced_solar_battery)
BATTERY_KWH = 10.0                    # GUESS: one common home battery
BATTERY_KW = 5.0                      # GUESS: its inverter
BATTERY_EFF = 0.90                    # round trip (lithium iron phosphate)
BATTERY_FROM, BATTERY_TO = 17, 21     # evening window (EAS: tightest 19:00-21:00; the model's peak is 18:00-19:00)
BATTERY_MODES = ('grid', 'own')       # grid: an EBS programme empties the battery evenly over the window, into the grid
                                      #       if the house needs less (GUESS: such a programme exists)
                                      # own:  the battery only covers the house's own use from 17:00 until empty
# on its own a household gains nothing from a battery: every design pays at least the tariff for surplus (see tests)
BATTERY_USD_PER_KWH = 450.0           # GUESS: installed, 2026
NEW_CAPACITY_USD_PER_KW = 1100.0      # GUESS: new engine or gas-turbine plant, for comparison with what batteries cost per kW of peak


def calibration_factor(kwh_month: np.ndarray, grid: np.ndarray, target_gwh: float = RESIDENTIAL_SALES_GWH_2026) -> float:
    """Factor on every household's kWh so the grid households together buy the residential sales target."""
    model_gwh = 12 * float(kwh_month[grid].sum()) / 1e6
    return target_gwh / model_gwh if model_gwh > 0 else 1.0


def solar_day(month: int, cloud: float = 1.0) -> np.ndarray:
    """kW per kWp in each of the 24 hours of one day (hour k = k:00-k+1:00). Averages to YIELD_KWH_PER_KWP a year
    when cloud averages 1."""
    h = np.arange(24) + 0.5
    x = (h - SUNRISE) / DAYLEN
    shape = np.where((x > 0) & (x < 1), np.sin(np.pi * np.clip(x, 0, 1)), 0.0) ** 1.3
    shape = shape / shape.sum()
    mean_month = sum(SOLAR_MONTH.values()) / 12
    return shape * (YIELD_KWH_PER_KWP / 365) * SOLAR_MONTH[month] / mean_month * cloud


def cloud_factor(rng: np.random.Generator) -> float:
    """Day-to-day sunshine (same for the whole country): mean 1, from overcast 0.4 to clear 1.2, mostly sunny. GUESS."""
    return float(0.4 + 0.8 * rng.beta(6.0, 2.0))


def system_kwp(kwh_month: np.ndarray) -> np.ndarray:
    """Panel size for a household that buys a system: COVER_SHARE of its yearly use, rounded to 0.5 kWp."""
    k = kwh_month * 12 * COVER_SHARE / YIELD_KWH_PER_KWP
    return np.clip(np.round(k * 2) / 2, KWP_MIN, KWP_MAX)


def eligible_roof(tenure: np.ndarray, dwelling: np.ndarray, grid: np.ndarray) -> np.ndarray:
    """Owners of a house with their own roof, on the grid."""
    return np.isin(tenure, OWNER_TENURE) & np.isin(dwelling, ROOF_DWELLINGS) & grid


def uptake_target(income_rank: np.ndarray, year: int) -> np.ndarray:
    """Share of eligible households with rooftop solar by `year`, given their income rank (0 poorest .. 1 richest)."""
    if year < SOLAR_START:
        return np.zeros_like(income_rank, dtype=float)
    ramp = min(1.0, (year - SOLAR_START + 1) / (SOLAR_FULL - SOLAR_START + 1))
    return SOLAR_MAX * ramp / (1 + np.exp(-(income_rank - SOLAR_MID) / SOLAR_WIDTH))


def adopt(has: np.ndarray, eligible: np.ndarray, income_rank: np.ndarray, draw: np.ndarray, year: int) -> np.ndarray:
    """New adopters this year: an eligible household buys once its fixed draw falls under its target share. Never undone."""
    return ~has & eligible & (draw < uptake_target(income_rank, year))


def blocks(kwh: np.ndarray, k: float = 1.0) -> np.ndarray:
    """Energy charge (SRD) of kWh in one month through the household blocks (all rates times k)."""
    kwh = np.maximum(np.asarray(kwh, float), 0)
    lo = np.r_[0.0, BLOCK_UPTO[:-1]]
    part = np.clip(kwh[..., None] - lo, 0, BLOCK_UPTO - lo)
    return (part * BLOCK_RATE * k).sum(-1)


def marginal_rate(kwh: np.ndarray) -> np.ndarray:
    """The block rate of the last kWh bought (the first block for 0 kWh)."""
    i = np.searchsorted(BLOCK_UPTO, np.maximum(np.asarray(kwh, float), 0), side='left')
    return BLOCK_RATE[np.minimum(i, len(BLOCK_RATE) - 1)]


def subject_subsidy(kwh: np.ndarray) -> np.ndarray:
    """Monthly subjectsubsidie (SRD) by the kWh bought that month; nothing above 900 kWh."""
    kwh = np.asarray(kwh, float)
    i = np.searchsorted(SUBSIDY_UPTO, kwh, side='left')
    return np.where(i < len(SUBSIDY_SRD), SUBSIDY_SRD[np.minimum(i, len(SUBSIDY_SRD) - 1)], 0.0)


def bill(imp: np.ndarray, exp: np.ndarray, design: str = 'decree_115', k: float = 1.0) -> np.ndarray:
    """Monthly bill before subsidy (SRD) for kWh imported and exported that month.
    decree_115:   imports through the blocks; exports credited at 115% of the household's marginal block rate (GUESS:
                  the decree does not say which block). Never below the basistarief (minimumrekening).
    k scales the energy rates (cost-recovery tariffs); the net-billing export price stays the avoided cost.
    net_metering: the month's net kWh through the blocks; a surplus is lost.
    net_billing:  imports through the blocks; exports paid at the avoided fuel cost."""
    imp = np.asarray(imp, float); exp = np.asarray(exp, float)
    if design == 'decree_115':
        energy = blocks(imp, k) - FEED_IN_FACTOR * k * marginal_rate(imp) * exp
    elif design == 'net_metering':
        energy = blocks(np.maximum(imp - exp, 0), k)
    elif design == 'net_billing':
        energy = blocks(imp, k) - AVOIDED_COST * exp
    else:
        raise ValueError(design)
    return BASE_FEE + np.maximum(energy, 0)


def billed_kwh(imp: np.ndarray, exp: np.ndarray, design: str) -> np.ndarray:
    """kWh that count for the subsidy blocks (net kWh under net metering, imports otherwise)."""
    return np.maximum(imp - exp, 0) if design == 'net_metering' else np.asarray(imp, float)


def price_effect(use: np.ndarray, imp: np.ndarray, exp: np.ndarray, gen: np.ndarray, w: np.ndarray, grid: np.ndarray,
                 nonres_gwh: float, design: str = 'decree_115', subsidy: bool = True, kwp: np.ndarray | None = None) -> dict:
    """What rooftop solar does to the money, for one year. Monthly kWh per household: use (consumption), imp/exp (from
    the grid / to the grid, hour by hour), gen (solar output); w = household weights. Compared with the same households
    without panels (imp = use, exp = 0).

    * EBS loses the bills' difference and saves the fuel of the kWh it no longer generates (self-use also saves the
      losses on the way). Under today's tariffs (below cost) the state covers EBS's gap: the change is extra subsidy.
    * The subjectsubsidie changes when a household's billed kWh drop into a subsidised block.
    * Cost-recovery tariffs (no state money, as agreed with the IMF): every tariff is scaled up to the average cost;
      the gap solar opens must then be paid by all kWh still sold: price_rise_pct."""
    g = grid & (use > 0)
    ww = w[g]; u = use[g]; i = imp[g]; e = exp[g]; s = gen[g]
    has = s > 0
    bill0 = bill(u, np.zeros_like(u), design); bill1 = bill(i, e, design)
    lost = 12 * float(((bill0 - bill1) * ww).sum())                                      # SRD/yr
    own = np.maximum(u - i, 0)                                                          # use not bought (panels, battery)
    avoided_kwh = 12 * float(((own / (1 - LOSSES) + e) * ww).sum())                     # generated kWh no longer needed
    avoided = avoided_kwh * AVOIDED_COST
    sub0 = subject_subsidy(u) if subsidy else np.zeros_like(u)
    sub1 = subject_subsidy(billed_kwh(i, e, design)) if subsidy else np.zeros_like(u)
    d_sub = 12 * float(((sub1 - sub0) * ww).sum())
    res_rev0 = 12 * float(((bill0 - BASE_FEE) * ww).sum())
    res_kwh0 = 12 * float((u * ww).sum())
    avg_tariff = res_rev0 / res_kwh0 if res_kwh0 else 0.0
    k = AVG_COST / avg_tariff if avg_tariff else 1.0                                    # cost recovery: all rates x k
    sales_after = res_kwh0 - 12 * float(((u - np.maximum(i - e, 0) if design == 'net_metering' else u - i) * ww).sum()) + nonres_gwh * 1e6
    lost_cr = 12 * float(((bill(u, np.zeros_like(u), design, k) - bill(i, e, design, k)) * ww).sum())
    rise = (lost_cr - avoided) / (AVG_COST * sales_after) if sales_after else 0.0
    med = float(np.median(u[~has])) if (~has).any() else float(np.median(u))
    bill_med_cr = BASE_FEE + k * float(blocks(np.array([med]))[0])
    solar_hh = float(ww[has].sum())
    return {'design': design,
            'lost_revenue_srd_mn': round(lost / 1e6, 1),
            'avoided_fuel_srd_mn': round(avoided / 1e6, 1),
            'subject_subsidy_change_srd_mn': round(d_sub / 1e6, 1),
            'state_cost_change_srd_mn': round((lost - avoided + d_sub) / 1e6, 1),
            'avg_residential_tariff_srd_kwh': round(avg_tariff, 2),
            'cost_recovery_factor': round(k, 2),
            'cost_recovery_price_rise_pct': round(100 * rise, 2),
            'median_non_solar_kwh': round(med),
            'median_non_solar_extra_srd_month': round(rise * bill_med_cr, 1),
            'solar_bill_saving_srd_month': round(float(((bill0 - bill1)[has] * ww[has]).sum()) / solar_hh, 0) if solar_hh else 0.0,
            'solar_payback_years': payback_years(kwp[g][has], (bill0 - bill1)[has], ww[has]) if kwp is not None and solar_hh else None}


def payback_years(kwp: np.ndarray, saving_month: np.ndarray, w: np.ndarray) -> float | None:
    """Simple payback of the panels (investment / yearly bill saving), all solar households together."""
    saving = 12 * float((saving_month * w).sum())
    cost = float((kwp * w).sum()) * 1000 * COST_USD_PER_WP * SRD_PER_USD
    return round(cost / saving, 1) if saving > 0 else None


def battery_economics(imp0: np.ndarray, exp0: np.ndarray, imp: np.ndarray, exp: np.ndarray, bat: np.ndarray, w: np.ndarray,
                      design: str = 'decree_115') -> dict:
    """What the battery does to its owner's bill: monthly kWh from / to the grid without (imp0, exp0) and with it."""
    has = bat > 0
    if not has.any():
        return {}
    ww = w[has]; n = float(ww.sum())
    saving = bill(imp0[has], exp0[has], design) - bill(imp[has], exp[has], design)
    per = float((saving * ww).sum()) / n
    cost = float((bat[has] * ww).sum()) * BATTERY_USD_PER_KWH * SRD_PER_USD
    out = {'battery_saving_srd_month': round(per),
           'battery_payback_years': round(cost / (12 * per * n), 1) if per > 0 else None}
    for other in TARIFF_DESIGNS:
        if other != design:
            s2 = bill(imp0[has], exp0[has], other) - bill(imp[has], exp[has], other)
            out[f'{other}_battery_saving_srd_month'] = round(float((s2 * ww).sum()) / n)
    return out


def nonres_day(dtype: int, month_heat: float) -> np.ndarray:
    """Business, government and industry load in each hour, relative to its yearly average (GUESS shape): offices,
    shops and airco between 8 and 17 on weekdays, a flatter base of industry, pumps and street lights."""
    h = np.arange(24) + 0.5
    day = np.where((h >= 8) & (h < 17), 1.0, np.where((h >= 7) & (h < 19), 0.55, 0.0))
    lights = np.where((h >= 18.5) & (h < 23), 0.25, 0.0)
    scale = (1.0, 0.75, 0.55)[dtype]
    return 0.72 + 0.12 * (month_heat - 1) + scale * 0.48 * day + lights


def nonres_mw(dtype: int, month_heat: float, year: int) -> np.ndarray:
    """Business load at the customers' meters (MW) in each hour of a day of this type, from the yearly sales."""
    norm = (5 * nonres_day(0, 1.0).mean() + nonres_day(1, 1.0).mean() + nonres_day(2, 1.0).mean()) / 7
    avg_mw = NONRES_SALES_GWH_2026 * 1000 * (1 + NONRES_GROWTH) ** (year - 2026) / 8760
    return avg_mw * nonres_day(dtype, month_heat) / norm


def grid_summary(hours: list[dict], capacity_mw: float = FIRM_CAPACITY_MW) -> dict:
    """System load at the power plants per simulated hour: households' net grid load + business load, plus losses.
    hours: dicts with res_gross_mw (grid households' use), solar_mw (rooftop output), battery_mw (home batteries' output,
    negative while charging; optional), nonres_mw, hour."""
    gross = np.array([(d['res_gross_mw'] + d['nonres_mw']) / (1 - LOSSES) for d in hours])
    sol_only = np.array([(d['res_gross_mw'] - d['solar_mw'] + d['nonres_mw']) / (1 - LOSSES) for d in hours])
    net = sol_only - np.array([d.get('battery_mw', 0.0) for d in hours]) / (1 - LOSSES)
    hr = np.array([d['hour'] for d in hours])
    eve = (hr >= 18) & (hr < 22); mid = (hr >= 10) & (hr < 16)
    out = {'system_peak_mw_no_solar': round(float(gross.max())), 'system_peak_mw': round(float(net.max())),
           'system_peak_hour': int(hr[int(net.argmax())]),
           'evening_peak_mw': round(float(net[eve].max())) if eve.any() else None,
           'midday_peak_mw': round(float(net[mid].max())) if mid.any() else None,
           'midday_peak_mw_no_solar': round(float(gross[mid].max())) if mid.any() else None,
           'firm_capacity_mw': capacity_mw}
    out['shortfall_mw'] = round(max(0.0, out['system_peak_mw'] - capacity_mw))
    out['shortfall_mw_no_solar'] = round(max(0.0, out['system_peak_mw_no_solar'] - capacity_mw))
    out['peak_relief_mw'] = out['system_peak_mw_no_solar'] - out['system_peak_mw']
    if any(d.get('battery_mw', 0.0) for d in hours):
        out['system_peak_mw_solar_only'] = round(float(sol_only.max()))
        out['battery_peak_relief_mw'] = out['system_peak_mw_solar_only'] - out['system_peak_mw']
        out['evening_peak_mw_solar_only'] = round(float(sol_only[eve].max())) if eve.any() else None
    return out
