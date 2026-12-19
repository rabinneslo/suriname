"""Gold-mining and mercury scenario (pure functions, no database)."""
import pytest

from app import gold

YEARS = list(range(2026, 2036))
FLAT = {y: 100.0 for y in YEARS}
CENSUS = {y: 4500 for y in YEARS}
EXPOSED = {y: 30000.0 for y in YEARS}


def run(policy, activity=FLAT):
    return {r['year']: r for r in gold.project(activity, CENSUS, EXPOSED, policy)}


def test_2026_matches_calibration():
    r = run('none')[2026]
    assert r['workers'] == gold.WORKERS_2026
    assert r['gold_t'] == pytest.approx(15.0)
    assert r['mercury_t'] == pytest.approx(88.0)
    assert r['royalty_srd_bn'] == pytest.approx(0.99, abs=0.001)
    assert r['forest_cleared_ha_total'] == round(gold.CLEARED_HA_2026)
    # the census finds only part of the workforce; the rest is reported as not counted
    assert r['workers_census_households'] + r['workers_census_camps'] + r['workers_not_in_census'] == r['workers']


def test_recorded_share_is_about_a_third():
    assert 0.25 < gold.RECORDED_2026 < 0.40


def test_no_policy_and_flat_activity_stays_flat():
    rows = run('none')
    assert rows[2035]['mercury_t'] == rows[2026]['mercury_t']
    assert rows[2035]['fish_mercury_idx'] == pytest.approx(100.0)
    # forest keeps being cleared every year
    assert rows[2035]['forest_cleared_ha_total'] == round(gold.CLEARED_HA_2026 + 9 * gold.HA_PER_YEAR_2026)


def test_activity_index_scales_gold_and_mercury():
    grow = {y: 100.0 + 5 * (y - 2026) for y in YEARS}
    rows = run('none', grow)
    assert rows[2030]['gold_t'] == pytest.approx(15.0 * 1.2)
    assert rows[2030]['mercury_t'] == pytest.approx(88.0 * 1.2, abs=0.1)
    assert rows[2030]['fish_mercury_idx'] > 100


@pytest.mark.parametrize('policy', ['retorts', 'processing', 'ban'])
def test_policies_cut_mercury_and_fish_follows_slowly(policy):
    today, p = run('none'), run(policy)
    assert p[2026] == today[2026]                          # nothing changes before the policy starts
    assert p[2035]['mercury_t'] < today[2035]['mercury_t']
    cut = 1 - p[2035]['mercury_t'] / today[2035]['mercury_t']
    fish_cut = 1 - p[2035]['fish_mercury_idx'] / 100
    assert 0 < fish_cut < cut                              # fish lag behind the river
    assert p[2035]['people_high_mercury'] < today[2035]['people_high_mercury']
    assert p[2035]['gov_health_cost_srd_m'] < today[2035]['gov_health_cost_srd_m']


def test_retorts_change_only_mercury():
    today, p = run('none'), run('retorts')
    assert p[2029]['mercury_kg_per_kg_gold'] == pytest.approx(gold.HG_PER_KG * 0.65, abs=0.01)
    assert p[2029]['gold_t'] == today[2029]['gold_t'] and p[2029]['royalty_srd_bn'] == today[2029]['royalty_srd_bn']
    assert p[2029]['policy_cost_srd_bn'] == pytest.approx(0.12)


def test_processing_raises_royalties_after_investment():
    today, p = run('none'), run('processing')
    assert p[2027]['policy_cost_srd_bn'] > 0.4            # investment years
    assert p[2031]['recorded_share_pct'] == pytest.approx(55.0)
    assert p[2031]['royalty_srd_bn'] > 1.5 * today[2031]['royalty_srd_bn']
    assert p[2035]['budget_net_srd_bn'] > today[2035]['budget_net_srd_bn']


def test_ban_costs_jobs_and_royalties():
    today, p = run('none'), run('ban')
    assert p[2030]['workers'] == round(0.75 * gold.WORKERS_2026)
    assert p[2030]['royalty_srd_bn'] < today[2030]['royalty_srd_bn']
    assert p[2030]['budget_net_srd_bn'] < today[2030]['budget_net_srd_bn']
    assert p[2030]['forest_cleared_ha_year'] < today[2030]['forest_cleared_ha_year']


def test_compare_is_policy_minus_today():
    d = {r['year']: r for r in gold.compare(gold.project(FLAT, CENSUS, EXPOSED, 'ban'), gold.project(FLAT, CENSUS, EXPOSED, 'none'))}
    assert d[2026]['mercury_t'] == 0
    assert d[2030]['workers'] == pytest.approx(-0.25 * gold.WORKERS_2026, abs=1)


def test_exposure_weights_interior_and_mines():
    assert gold.resort_weight('Sipaliwini', 20) == pytest.approx(1.0)
    assert gold.resort_weight('Sipaliwini', 0) == pytest.approx(0.7)
    assert gold.resort_weight('Paramaribo', 0) < 0.05
    rs = [{'area_id': 'Sipaliwini/X', 'district': 'Sipaliwini', 'persons': 1000, 'gold_mines': 10},
          {'area_id': 'Paramaribo/Y', 'district': 'Paramaribo', 'persons': 1000, 'gold_mines': 0}]
    assert gold.exposed_people(rs) == pytest.approx(1000 + 1000 * 0.02 * 0.7)
    out = gold.resort_exposure(rs, 50.0)
    assert out[0]['hg_high_pct'] == 50.0 and out[0]['hg_high_people'] == 500
    assert out[1]['hg_high_pct'] < 1


def test_assumptions_are_listed():
    a = gold.assumptions()
    assert len(a) >= 8 and any('planetGOLD' in x for x in a)
