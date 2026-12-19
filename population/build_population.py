"""Build a synthetic population of Suriname's private households (Census 2024 structure,
money amounts in 2026 SRD). Usage:
    python3 -I build_population.py census_tables.json OUTDIR [seed]
Writes households.csv, persons.csv and validation.csv to OUTDIR."""
import sys, json, os, math
import numpy as np, pandas as pd
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from resort_anchors import A as ANCHORS

T = json.load(open(sys.argv[1])); OUT = sys.argv[2]
SEED = int(sys.argv[3]) if len(sys.argv) > 3 else 2024
rng = np.random.default_rng(SEED)
os.makedirs(OUT, exist_ok=True)

DIST = ["Paramaribo","Wanica","Nickerie","Coronie","Saramacca","Commewijne","Marowijne","Para","Brokopondo","Sipaliwini"]
RES_TYPE = {d: 'urban' for d in DIST[:2]}
RES_TYPE.update({d: 'rural_coastal' for d in ["Nickerie","Coronie","Saramacca","Commewijne","Para"]})
RES_TYPE.update({d: 'rural_interior' for d in ["Marowijne","Brokopondo","Sipaliwini"]})
AGES = ['0-4','5-9','10-14','15-19','20-24','25-29','30-34','35-39','40-44','45-49','50-54','55-59',
        '60-64','65-69','70-74','75-79','80-84','85-89','90-94','95+']
LO = np.array([5*i for i in range(len(AGES))]); MID = LO + 2.5
NA = len(AGES)
COMPS = ['single','couple_no_children','couple_with_children','mother_with_children',
         'father_with_children','extended','composite']

# ---------- helpers ----------
def ipf(seed, rowm, colm, it=200):
    M = seed.astype(float).copy()
    for _ in range(it):
        r = M.sum(1); M *= np.where(r > 0, rowm / np.where(r > 0, r, 1), 0)[:, None]
        c = M.sum(0); M *= np.where(c > 0, colm / np.where(c > 0, c, 1), 0)[None, :]
    return M

def integerise(M, total):
    """round a non-negative matrix to integers that sum to total (largest remainder)."""
    f = M.flatten(); base = np.floor(f).astype(int); rem = int(round(total)) - base.sum()
    if rem > 0:
        idx = np.argsort(-(f - base))[:rem]; base[idx] += 1
    return base.reshape(M.shape)

def wsample_exact(weights, k):
    """indices of k items drawn without replacement with prob ~ weights (Efraimidis-Spirakis)."""
    w = np.asarray(weights, float); k = int(min(k, (w > 0).sum()))
    if k <= 0: return np.array([], int)
    keys = np.where(w > 0, np.log(rng.random(len(w))) / np.where(w > 0, w, 1), -np.inf)
    return np.argpartition(-keys, k - 1)[:k]

def assign_ordered(score, shares, cats):
    """give categories (ordered worst->best) to items by score so category shares match."""
    n = len(score); counts = integerise(np.array(shares) / np.sum(shares) * n, n)
    order = np.argsort(score); out = np.empty(n, dtype=object); pos = 0
    for c, k in zip(cats, counts):
        out[order[pos:pos + k]] = c; pos += k
    return out

def latent(base, rho):
    return rho * base + math.sqrt(1 - rho ** 2) * rng.standard_normal(len(base))

def nscore(x):
    r = pd.Series(x).rank(method='first').values
    from statistics import NormalDist
    nd = NormalDist(); return np.array([nd.inv_cdf((v - 0.5) / len(x)) for v in r])

def age_vec(tab, sex, d):
    """5-year age vector (20 groups, 95+ folded into 90-94 -> handled) for a district column."""
    j = 1 + DIST.index(d); t = tab[sex]
    return t, j

# ---------- resorts (A.05) ----------
RES_LIST = {}; cur = None
for lab, v in T['A05_resorts']:
    if lab == 'Totaal': continue
    if lab in DIST and cur != lab and lab not in [r for r, _ in RES_LIST.get(cur, [])]:
        cur = lab; RES_LIST[cur] = []; continue
    RES_LIST[cur].append((lab, v))
for d in DIST:
    assert abs(sum(v[0] for _, v in RES_LIST[d]) - [v for l, v in T['A05_resorts'] if l == d][0][0]) < 100, d
    for r, _ in RES_LIST[d]: assert (d, r) in ANCHORS, (d, r)

# ---------- private population by district x sex x age ----------
def pop_private(d):
    j = 1 + DIST.index(d); out = np.zeros((2, NA))
    for si, sx in enumerate(['Man', 'Vrouw']):
        a3 = T['A03_pop'][sx]; a4 = T['A04_coll'][sx]
        tot = np.array([a3[g][j] for g in AGES[:-1]] + [a3['95+'][j]], float)
        coll = np.array([a4[g][j] if g in a4 else 0 for g in AGES], float)
        old = sum(tot[15:]);  c75 = a4['75+'][j]
        if old > 0: coll[15:] = c75 * tot[15:] / old
        out[si] = np.maximum(tot - coll, 0)
    # Commewijne male 15-19 in A.03 is inconsistent (1,026 vs total 3,901 - female 1,874): use total - female
    if d == 'Commewijne':
        out[0, 3] = 3901 - 1874 - 0.5 * (47)  # minus approx collective males
    return out

def heads(d):
    j = 1 + DIST.index(d); out = np.zeros((2, NA))
    hm = T['H03_heads']['Totaal']; hf = T['H03_heads']['Vrouw']
    groups = AGES[3:17] + ['85+']
    for gi, g in enumerate(groups):
        tot, f = hm[g][j], hf[g][j]
        if g == '85+':
            out[1, 17] += f; out[0, 17] += tot - f
        else:
            out[1, 3 + gi] = f; out[0, 3 + gi] = tot - f
    return out

# ---------- 1. households: size x composition x head sex x head age ----------
hh_rows = []
for d in DIST:
    j = 1 + DIST.index(d)
    size_m = np.array(T['H01_size'][d][1:], float)              # sizes 1..9, 10+
    comp_m = np.array(T['H04a_comp'][d][1:], float)            # 7 compositions
    S = np.arange(1, 11)
    seed = np.zeros((10, 7))
    seed[0, 0] = 1
    seed[1, 1] = 1
    seed[2:, 2] = [1, 1, .6, .3, .15, .07, .03, .02]
    seed[1:, 3] = [1, .9, .6, .35, .2, .1, .05, .03, .02]
    seed[1:, 4] = [1, .8, .5, .3, .15, .07, .03, .02, .01]
    seed[1:, 5] = [.15, .6, .8, 1, 1, .8, .6, .4, .5]
    seed[1:, 6] = [.3, .6, .8, .8, .7, .5, .4, .3, .3]
    M = integerise(ipf(seed, size_m, comp_m), size_m.sum())
    # persons in 10+ households: calibrate so total persons = private population
    privpop = pop_private(d).sum()
    hh_total = int(size_m.sum())
    sizes, comps = [], []
    for si in range(10):
        for ci in range(7):
            sizes += [si + 1] * M[si, ci]; comps += [ci] * M[si, ci]
    sizes = np.array(sizes); comps = np.array(comps)
    big = np.where(sizes == 10)[0]
    extra = int(round(privpop - sizes.sum()))
    if len(big) and extra > 0:
        sizes[big] += rng.multinomial(extra, rng.dirichlet(np.ones(len(big)) * 1.5))
    # head sex | composition (H.05a, district)
    h05 = T['H05a_comp_sex']; keys = list(h05.keys())[1:]  # skip Totaal
    pf = np.array([h05[k]['Vrouw'][j] / max(h05[k]['Totaal'][j], 1) for k in keys])
    # H.05a labels 'Koppel zonder kinderen' twice: 2nd is couple with children (PDF typo); order matches COMPS
    female = rng.random(len(sizes)) < pf[comps]
    # head age: IPF over (comp x sex) x age with plausible seed, margins from H.03
    H = heads(d)
    agepref = {
        0: np.interp(MID, [15, 30, 60, 80, 95], [.3, .6, 1, 1.4, 1.2]),
        1: np.interp(MID, [15, 25, 45, 65, 85, 95], [.6, 1, .5, 1.3, 1, .6]),
        2: np.interp(MID, [15, 25, 35, 45, 60, 75, 95], [.1, .7, 1, 1, .4, .1, .02]),
        3: np.interp(MID, [15, 25, 35, 50, 65, 80, 95], [.5, 1, 1, .8, .4, .2, .1]),
        4: np.interp(MID, [15, 25, 35, 50, 65, 80, 95], [.2, .6, 1, 1, .5, .2, .1]),
        5: np.interp(MID, [15, 25, 40, 55, 70, 85, 95], [.3, .5, .7, 1, 1.2, 1, .8]),
        6: np.ones(NA)}
    head_age_grp = np.zeros(len(sizes), int)
    for sx in (0, 1):
        idx_s = np.where(female == bool(sx))[0]
        cnt = np.array([(comps[idx_s] == c).sum() for c in range(7)], float)
        seed2 = np.array([agepref[c] for c in range(7)]); seed2[:, :3] = 0
        target_age = H[sx] / max(H[sx].sum(), 1) * cnt.sum()
        P = ipf(seed2, cnt, target_age)
        for c in range(7):
            ii = idx_s[comps[idx_s] == c]
            if len(ii) == 0: continue
            p = P[c] / P[c].sum() if P[c].sum() > 0 else target_age / target_age.sum()
            head_age_grp[ii] = rng.choice(NA, size=len(ii), p=p)
    # resort: proportional to resort population within district
    res = [(r, v[0]) for r, v in RES_LIST[d]]
    rnames = [r for r, _ in res]; rw = np.array([w for _, w in res], float)
    resort = rng.choice(rnames, size=len(sizes), p=rw / rw.sum())
    for k in range(len(sizes)):
        hh_rows.append((d, resort[k], int(sizes[k]), COMPS[comps[k]], 'F' if female[k] else 'M', int(head_age_grp[k])))
    print(d, 'households', len(sizes), 'persons', sizes.sum(), 'private pop', int(privpop))


hh = pd.DataFrame(hh_rows, columns=['district','resort','hh_size','composition','head_sex','head_agegrp'])
hh.insert(0, 'hh_id', np.arange(1, len(hh) + 1))
hh['residence_type'] = hh.district.map(RES_TYPE)

# ---------- 2. household members (age/sex drawn from census pool, by role likelihood) ----------
def gauss(x, mu, sd): return np.exp(-0.5 * ((x - mu) / sd) ** 2)
EXT_ROLES = ['child','grandchild','child_in_law','parent','other_relative','grandparent']
EXT_P = np.array([.40, .27, .07, .065, .19, .005])

def role_like(role, head_age, head_sex):
    a = MID
    if role == 'partner':   return gauss(a, head_age + (-3 if head_sex == 'M' else 3), 6) * (a >= 15)
    if role == 'child':     return gauss(head_age - a, 28, 7) * ((head_age - a) >= 14)
    if role == 'grandchild':return gauss(head_age - a, 50, 9) * ((head_age - a) >= 30)
    if role == 'child_in_law': return gauss(head_age - a, 26, 7) * (a >= 15)
    if role == 'parent':    return gauss(a - head_age, 27, 7) * ((a - head_age) >= 14)
    if role == 'grandparent': return gauss(a - head_age, 50, 8)
    if role == 'other_relative': return np.interp(a, [0, 20, 40, 70, 95], [.8, 1, .8, .5, .2])
    if role == 'non_relative':   return np.interp(a, [0, 15, 25, 45, 70, 95], [.2, .6, 1, .8, .4, .1])
    return np.ones(NA)

def roles_for(comp, size, head_sex, head_age):
    k = size - 1
    if comp == 'single': return []
    if comp == 'couple_no_children': return ['partner']
    if comp == 'couple_with_children': return ['partner'] + ['child'] * (k - 1)
    if comp in ('mother_with_children', 'father_with_children'): return ['child'] * k
    roles = []
    if comp in ('extended', 'composite'):
        p_partner = (0.5 if head_sex == 'M' else 0.2) * (head_age < 80)
        if k >= 2 and rng.random() < p_partner: roles.append('partner')
        rest = k - len(roles)
        if comp == 'composite':
            roles.append('non_relative'); rest -= 1
        if rest > 0:
            draw = list(rng.choice(EXT_ROLES, size=rest, p=EXT_P))
            if comp == 'extended' and all(r == 'child' for r in draw):
                draw[0] = rng.choice(['grandchild', 'other_relative', 'parent'], p=[.55, .3, .15])
            roles += draw
    return roles[:k]

persons = []
pid = 0
for d in DIST:
    pool = pop_private(d) - heads(d); pool = np.maximum(np.round(pool), 0)
    sub = hh[hh.district == d]
    order = rng.permutation(len(sub))
    hrows = sub.iloc[order]
    for r in hrows.itertuples(index=False):
        g = r.head_agegrp
        hage = int(LO[g] + rng.integers(0, 5)); sx = 0 if r.head_sex == 'M' else 1
        pool[sx, g] = max(pool[sx, g], 0)
        pid += 1; persons.append((pid, r.hh_id, 'head', r.head_sex, hage))
        # largest-roles-first is not needed; draw sequentially
        for role in roles_for(r.composition, r.hh_size, r.head_sex, hage):
            L = role_like(role, hage, r.head_sex)
            W = pool * L[None, :]
            if role == 'partner': W[sx] = 0
            if W.sum() <= 0:
                W = pool.copy()
                if W.sum() <= 0: W = np.ones_like(pool)
            flat = W.flatten() / W.sum(); c = rng.choice(len(flat), p=flat)
            s2, g2 = divmod(c, NA); pool[s2, g2] = max(pool[s2, g2] - 1, 0)
            age = int(LO[g2] + rng.integers(0, 5))
            pid += 1; persons.append((pid, r.hh_id, role, 'M' if s2 == 0 else 'F', age))
    print(d, 'members done; pool left', int(pool.sum()))
P = pd.DataFrame(persons, columns=['person_id','hh_id','relation','sex','age'])
P = P.merge(hh[['hh_id','district','residence_type']], on='hh_id')
hh['head_age'] = P[P.relation == 'head'].set_index('hh_id').loc[hh.hh_id, 'age'].values
P.to_pickle('/tmp/P_stage2.pkl'); hh.to_pickle('/tmp/hh_stage2.pkl')

# ---------- 3. labour market ----------
G01 = T['G01_labour_age']['Totaal']
G01_GROUPS = ['15-19','20-24','25-29','30-34','35-39','40-44','45-49','50-54','55-59','60-64','65-69','70-74','75-79','80-84','85+']
def g01_idx(age):
    return np.minimum((np.asarray(age) - 15) // 5, 14)
p_emp = np.zeros((2, 15)); p_une = np.zeros((2, 15))
for gi, g in enumerate(G01_GROUPS):
    v = G01[g]
    for s, off in ((0, 4), (1, 8)):
        tot = max(v[off], 1); p_emp[s, gi] = v[off + 1] / tot
        p_une[s, gi] = v[off + 2] / max(v[off + 2] + v[off + 3], 1)
p_emp[:, 13:] = np.maximum(p_emp[:, 13:], 0.02)   # 80+ cells are suppressed ('-') in G.01

P['labour_status'] = 'not_applicable'
adult = P.age >= 15
P.loc[adult, 'labour_status'] = 'inactive'
for d in DIST:
    jj = 1 + DIST.index(d); g2 = T['G02a_labour'][d]
    for s, sx, off in ((0, 'M', 4), (1, 'F', 8)):
        sel = np.where((P.district == d) & (P.sex == sx) & adult)[0]
        coll15 = sum(v[jj] for k, v in T['A04_coll']['Man' if s == 0 else 'Vrouw'].items()
                     if k not in ('ALL', '0-4', '5-9', '10-14'))
        # collective households / gold fields: assume 80% of their adults are employed (assumption)
        emp_target = max(g2[off + 1] - 0.8 * coll15, 0) * len(sel) / max(g2[off] - coll15, 1)
        une_target = g2[off + 2] * len(sel) / max(g2[off], 1)
        gi = g01_idx(P.age.values[sel])
        e = sel[wsample_exact(p_emp[s, gi], round(emp_target))]
        P.loc[P.index[e], 'labour_status'] = 'employed'
        rest = np.setdiff1d(sel, e)
        u = rest[wsample_exact(p_une[s, g01_idx(P.age.values[rest])], round(une_target))]
        P.loc[P.index[u], 'labour_status'] = 'unemployed'

# position in employment (G.03, by age group and sex)
POS = ['employer','own_account','unpaid_family_worker','employee_government','employee_parastatal',
       'employee_private','employee_private_household','other']
G03_GROUPS = ['15-19','20-24','25-29','30-34','35-39','40-44','45-49','50-54','55-59','60-64','65-69','70-74','75+']
pos_p = np.zeros((2, 13, 8))
for s, sx in ((0, 'Man'), (1, 'Vrouw')):
    for gi, g in enumerate(G03_GROUPS):
        v = np.array(T['G03_position'][sx][g][1:], float); pos_p[s, gi] = v / v.sum()
P['employment_position'] = ''
emp = np.where(P.labour_status == 'employed')[0]
gi = np.minimum((P.age.values[emp] - 15) // 5, 12); si = (P.sex.values[emp] == 'F').astype(int)
cum = pos_p[si, gi].cumsum(1); u = rng.random(len(emp))[:, None]
P.loc[P.index[emp], 'employment_position'] = np.array(POS)[(u > cum).sum(1)]

# sector (WB/IDB Suriname Survey of Living Conditions 2022 categories) | position, with district tilts
SECT = ['education_health','administrative_services','other_services','construction','manufacturing',
        'transport','agriculture','public_administration','retail','hospitality','utilities','mining',
        'household_employer']
SP = {
 'employee_government':   dict(education_health=.42, public_administration=.30, administrative_services=.10, other_services=.06, utilities=.03, transport=.03, agriculture=.03, construction=.03),
 'employee_parastatal':   dict(utilities=.30, administrative_services=.15, transport=.15, agriculture=.12, mining=.10, manufacturing=.08, education_health=.05, other_services=.05),
 'employee_private':      dict(education_health=.07, administrative_services=.22, other_services=.12, construction=.11, manufacturing=.12, transport=.07, agriculture=.05, retail=.10, hospitality=.09, mining=.04, utilities=.01),
 'employee_private_household': dict(household_employer=1.0),
 'own_account':           dict(agriculture=.14, construction=.16, retail=.14, transport=.12, other_services=.20, mining=.08, manufacturing=.06, hospitality=.06, administrative_services=.04),
 'employer':              dict(retail=.20, construction=.15, administrative_services=.15, manufacturing=.10, hospitality=.10, agriculture=.10, transport=.08, other_services=.07, mining=.05),
 'unpaid_family_worker':  dict(agriculture=.35, retail=.35, hospitality=.10, other_services=.10, manufacturing=.10),
 'other':                 dict(other_services=.40, agriculture=.15, mining=.15, construction=.15, retail=.15)}
TILT = {d: {} for d in DIST}
for d in ['Nickerie','Saramacca','Coronie']: TILT[d]['agriculture'] = 2.5
TILT['Commewijne']['agriculture'] = 1.6; TILT['Paramaribo']['agriculture'] = 0.4
for d in ['Sipaliwini','Brokopondo']: TILT[d]['mining'] = 4.0; TILT[d]['agriculture'] = 1.8
for d in ['Marowijne','Para']: TILT[d]['mining'] = 2.5
TILT['Paramaribo']['mining'] = 0.4
P['sector'] = ''
for d in DIST:
    for pos, dist_ in SP.items():
        idx = np.where((P.district == d) & (P.employment_position == pos))[0]
        if not len(idx): continue
        w = np.array([dist_.get(s, 0) * TILT[d].get(s, 1) for s in SECT]); w /= w.sum()
        P.loc[P.index[idx], 'sector'] = rng.choice(SECT, size=len(idx), p=w)

# mining sub-sector (for the oil-revenue scenario): oil/bauxite/large gold vs small-scale gold (assumption)
P['mining_subsector'] = ''
m = P.sector == 'mining'
# v2: by district. Oil (Staatsolie fields, refinery, offices) sits in Saramacca, Commewijne, Wanica and Paramaribo;
# large-scale gold (Rosebel, Merian, Grassalco) in Brokopondo, Sipaliwini, Marowijne and Para. Shares are guesses.
OIL_D = ['Saramacca','Commewijne','Wanica','Paramaribo']; GOLD_D = ['Brokopondo','Sipaliwini','Marowijne','Para']
par = m & (P.employment_position == 'employee_parastatal')
P.loc[par & P.district.isin(OIL_D), 'mining_subsector'] = 'oil_state_company'
P.loc[par & P.district.isin(GOLD_D), 'mining_subsector'] = 'large_scale_gold'
prv = m & P.employment_position.isin(['employee_private','employer'])
p_oil = P.district.map(lambda d: 0.6 if d in OIL_D else 0.0).to_numpy()
P.loc[prv, 'mining_subsector'] = np.where(rng.random(len(P))[prv.to_numpy()] < p_oil[prv.to_numpy()], 'oil_private_contractor', 'large_scale_gold')
P.loc[prv & P.district.isin(['Nickerie','Coronie']), 'mining_subsector'] = 'other_mining'  # sand, shell, clay: no oil or gold there
P.loc[m & P.employment_position.isin(['own_account','unpaid_family_worker','other']), 'mining_subsector'] = 'small_scale_gold'
P.loc[m & (P.mining_subsector == ''), 'mining_subsector'] = 'other_mining'

# ---------- 4. income (gross, SRD per month, 2026 prices) ----------
INCOME_SCALE = float(os.environ.get('INCOME_SCALE', '1.0'))  # multiplies all earnings medians
EARN = {  # (median, log-sd): see methods doc
 'employee_government': (20000, .45), 'employee_parastatal': (20000, .50), 'employee_private': (15500, .55),
 'employee_private_household': (8500, .40), 'own_account': (8000, .90), 'employer': (22000, .90),  # self-employment lowered to SLC 2022 reported levels
 'unpaid_family_worker': (0, 0), 'other': (10000, .70)}
SECT_MULT = dict(mining=1.6, utilities=1.3, administrative_services=1.15, agriculture=0.8,
                 manufacturing=1.3, transport=1.35, retail=1.15, construction=0.65, hospitality=0.7)  # relative pay from ABS large-enterprise labour costs 2024
REG_MULT = dict(urban=1.0, rural_coastal=1.0, rural_interior=0.84)
med = P.employment_position.map(lambda x: EARN.get(x, (0, 0))[0]).astype(float)
sd = P.employment_position.map(lambda x: EARN.get(x, (0, 0))[1]).astype(float)
mult = P.sector.map(lambda x: SECT_MULT.get(x, 1.0)) * P.residence_type.map(REG_MULT)
mult *= np.where(P.sex == 'F', 0.88, 1.0) * (1 + 0.015 * (np.minimum(P.age, 50) - 35))
P['earnings'] = np.round(INCOME_SCALE * med * mult * np.exp(sd * rng.standard_normal(len(P))), -1)
# large-scale mining employees (oil, bauxite, industrial gold): ABS Economic Statistics 2020-2024,
# Table 2.1: labour cost per employee in mining SRD 1,784,570/yr (2024) = ~148,700/month incl. employer
# costs; minus ~15% employer costs, plus ~18% price/wage growth to 2026 => mean ~150,000. Median set 115,000.
big = P.mining_subsector.isin(['oil_state_company','oil_private_contractor','large_scale_gold'])
P.loc[big, 'earnings'] = np.round(115000 * np.exp(0.7 * rng.standard_normal(big.sum())), -1)
# v2: large-scale mining staff who live in interior villages are local hires (operators, drivers, security);
# skilled and expat staff live in company camps or Paramaribo. Local hires: median SRD 40,000 (guess).
# All large-scale mining pay capped at SRD 250,000/month to remove the extreme log-normal tail.
loc = big & (P.residence_type == 'rural_interior')
P.loc[loc, 'earnings'] = np.round(40000 * np.exp(0.4 * rng.standard_normal(loc.sum())), -1)
P.loc[big, 'earnings'] = np.minimum(P.loc[big, 'earnings'], 250000)
P.loc[P.labour_status != 'employed', 'earnings'] = 0

AOV = 2250; SUPP = 1000; AKB = 200; FBMMEB = 2750; FBHH = 1750; KKV = 1800; KKV_MAX_INCOME = 6600
P['aov'] = np.where(P.age >= 60, AOV, 0)
# occupational pension: G.09 share with 'pension' as main income, by age group & sex (55+)
G09 = T['G09_incometype']; P['occ_pension'] = 0.0
for s, sx in ((0, 'Man'), (1, 'Vrouw')):
    for g, lo, hi in (('55-59',55,60),('60-64',60,65),('65-69',65,70),('70-74',70,75),('75+',75,200)):
        v = G09[sx][g]; p = v[5] / v[0]
        idx = np.where((P.sex == ('M' if s == 0 else 'F')) & (P.age >= lo) & (P.age < hi))[0]
        got = idx[rng.random(len(idx)) < p * 1.15]   # main-income share understates receipt (+15%, assumption)
        P.loc[P.index[got], 'occ_pension'] = np.round(7000 * np.exp(.6 * rng.standard_normal(len(got))), -1)
# disability (E.02 rates by district, sex, age) -> FBMMEB
E02 = T['E02_disab']; P['disability'] = False
E_GROUPS = ['5-9','10-14','15-19','20-24','25-29','30-34','35-39','40-44','45-49','50-54','55-59','60-64','65-69','70-74','75-79','80-84','85+']
for d in DIST:
    jj = 1 + DIST.index(d)
    for sx, key in (('M', 'Man'), ('F', 'Vrouw')):
        for gi_, g in enumerate(E_GROUPS):
            lo = 5 + 5 * gi_; hi = lo + 5 if g != '85+' else 200
            idx = np.where((P.district == d) & (P.sex == sx) & (P.age >= lo) & (P.age < hi))[0]
            k = E02[key][g][jj] if g in E02[key] else 0
            if len(idx) and k: P.loc[P.index[idx[wsample_exact(np.ones(len(idx)), k)]], 'disability'] = True
P['fbmmeb'] = np.where(P.disability, FBMMEB, 0)
# property income (G.09 'uit eigendom' ~0.75% of adults main income; assume 1.5% receive some)
P['property_income'] = np.where((P.age >= 30) & (rng.random(len(P)) < 0.015), np.round(6000 * np.exp(.8 * rng.standard_normal(len(P))), -1), 0)

agg = P.groupby('hh_id').agg(n_children_0_14=('age', lambda a: (a < 15).sum()),
                             n_children_0_17=('age', lambda a: (a < 18).sum()),
                             n_adults_15_59=('age', lambda a: ((a >= 15) & (a < 60)).sum()),
                             n_elderly_60plus=('age', lambda a: (a >= 60).sum()),
                             n_employed=('labour_status', lambda s: (s == 'employed').sum()),
                             n_unemployed=('labour_status', lambda s: (s == 'unemployed').sum()),
                             n_disabled=('disability', 'sum'),
                             earnings=('earnings', 'sum'), occ_pension=('occ_pension', 'sum'),
                             aov=('aov', 'sum'), fbmmeb=('fbmmeb', 'sum'), property_income=('property_income', 'sum'),
                             gov_worker=('employment_position', lambda s: s.isin(['employee_government','employee_parastatal']).any()))
hh = hh.merge(agg, left_on='hh_id', right_index=True)
# main income source of household: largest component
P_main = P[P.earnings > 0].sort_values('earnings', ascending=False).drop_duplicates('hh_id')
hh = hh.merge(P_main[['hh_id','sector','employment_position']].rename(columns={'sector':'main_earner_sector','employment_position':'main_earner_position'}), on='hh_id', how='left')
hh['akb'] = np.where(~hh.gov_worker, np.minimum(hh.n_children_0_17, 4) * AKB, 0)
# remittances from abroad: SLC 2022 share of households receiving by region; amount median 433 / mean 1,330
# (2022 SRD) indexed x2.08 (CPI Jun-2022 453.2 -> mid-2026 ~978 incl. 2022 average) => median ~900, mean ~2,770
CPI_2022_TO_2026 = 2.126  # ABS CPI: 2022 average 460.2 -> Jul-Sep 2026 average 978.2
REM_SHARE = dict(urban=0.298, rural_coastal=0.203, rural_interior=0.101)
gets = rng.random(len(hh)) < hh.residence_type.map(REM_SHARE).values
hh['remittances'] = np.where(gets, np.round(433 * CPI_2022_TO_2026 * np.exp(1.5 * rng.standard_normal(len(hh))), -1), 0)
pre = hh.earnings + hh.occ_pension + hh.property_income + hh.remittances
hh['income_market'] = pre
# FBHH: 21,717 client households (budget 2026); assign to lowest per-capita income households, coast + city
pc = pre / hh.hh_size
cand = np.where(hh.residence_type != 'rural_interior')[0]
w = np.exp(-pc.values[cand] / 1500.0) + 1e-9
hh['fbhh'] = 0; hh.loc[hh.index[cand[wsample_exact(w, 21717)]], 'fbhh'] = FBHH
# koopkrachtversterking: SRD 1,000/month from July 2026 for each AOV recipient, person with a disability
# (FBMMEB) and each FBHH household (dagblad De West, 9 Mar 2026)
hh['koopkracht_supplement'] = SUPP * ((hh.aov > 0) * hh.n_elderly_60plus + hh.n_disabled + (hh.fbhh > 0))
hh['income_total'] = pre + hh.aov + hh.akb + hh.fbmmeb + hh.fbhh + hh.koopkracht_supplement
hh['kkv_eligible'] = (hh.income_total <= KKV_MAX_INCOME) & (hh.head_age >= 21)  # declared cash income
POV_1ADULT = 8200   # ABS line Dec-2025 SRD 7,810 for one adult, +5% to mid-2026 (assumption)
hh['poverty_line'] = np.round(POV_1ADULT * hh.hh_size ** 0.6, -1)
hh['income_cash'] = hh.income_total.copy()
# ---- non-cash and informal income (Rabin's choice, 2026-12-18) ----
# Amount = k_region * size^0.6 * noise * f(cash income per person), f falls as cash income rises.
# k_region is calibrated so the share of people below the poverty line matches the World Bank
# 2022 Survey of Living Conditions by region: urban 16.8%, coastal 15.6%, interior 26.9%.
POV_TARGET = dict(urban=0.168, rural_coastal=0.156, rural_interior=0.269)
# home production (SLC 2022 module 14): share of households by region and median value, indexed to 2026
HP_SHARE = dict(urban=0.541, rural_coastal=0.704, rural_interior=0.846)
HP_MED = dict(urban=371, rural_coastal=528, rural_interior=652)
hp = (rng.random(len(hh)) < hh.residence_type.map(HP_SHARE).values) * hh.residence_type.map(HP_MED).values \
     * CPI_2022_TO_2026 * (hh.hh_size / 3.6) ** 0.5 * np.exp(1.0 * rng.standard_normal(len(hh)))
hh['income_inkind'] = np.round(hp, -1).astype(int)
hh['income_cash_plus_inkind'] = hh.income_cash + hh.income_inkind
noise = np.exp(0.6 * rng.standard_normal(len(hh)))
f = 1.0 / (1.0 + (hh.income_cash / hh.hh_size) / 8000.0)
shape = hh.hh_size ** 0.6 * noise * f
noncash = np.zeros(len(hh))
for rt, tgt in POV_TARGET.items():
    ii = np.where(hh.residence_type == rt)[0]
    lo_, hi_ = 0.0, 200000.0
    for _ in range(60):
        k = (lo_ + hi_) / 2
        poor = (hh.income_cash_plus_inkind.values[ii] + k * shape.values[ii]) < hh.poverty_line.values[ii]
        rate = (poor * hh.hh_size.values[ii]).sum() / hh.hh_size.values[ii].sum()
        if rate > tgt: lo_ = k
        else: hi_ = k
    noncash[ii] = k * shape.values[ii]
    print('non-cash scale', rt, round(k), 'poverty', round(rate, 3))
hh['income_informal'] = np.round(noncash, -1).astype(int)
hh['income_total'] = hh.income_cash + hh.income_inkind + hh.income_informal
hh['below_poverty_line'] = hh.income_total < hh.poverty_line
P.to_pickle('/tmp/P_stage4.pkl'); hh.to_pickle('/tmp/hh_stage4.pkl')
print('employed', (P.labour_status=='employed').sum(), 'unemployed', (P.labour_status=='unemployed').sum())
print('persons below poverty line %.1f%%' % (100*(hh.below_poverty_line*hh.hh_size).sum()/hh.hh_size.sum()))
print('kkv eligible hh', hh.kkv_eligible.sum(), 'median hh income', hh.income_total.median())
print((P[P.sector!=''].sector.value_counts(normalize=True)*100).round(1))

# ---------- 5. housing, services and assets (district shares from census, rank-linked to wealth) ----------
hh['wealth_score'] = 0.0
for d in DIST:
    ii = np.where(hh.district == d)[0]
    hh.loc[hh.index[ii], 'wealth_score'] = nscore((hh.income_total.values[ii] / hh.hh_size.values[ii]) + rng.random(len(ii)))

def shares(tab, d, start=1):
    return np.array(T[tab][d][start:], float)

def cat_rows(tab, labels):
    rows = dict((l, v) for l, v in T[tab])
    return rows, labels

def assign(col, d, ii, base, rho, cats, sh):
    z = latent(base, rho) if rho is not None else rng.standard_normal(len(ii))
    hh.loc[hh.index[ii], col] = assign_ordered(z, sh, cats)

TEN_C = ['owned_by_member','owned_by_family','rent_government','rent_private_or_company','rent_to_buy','free_government','free_private','squatted','other']
TEN_ORDER = ['squatted','rent_private_or_company','rent_government','free_private','free_government','other','rent_to_buy','owned_by_family','owned_by_member']
LAND_C = ['owned_by_member','owned_by_family','government_land','rented_private','use_with_permission','use_without_permission','other']
LAND_ORDER = ['use_without_permission','rented_private','use_with_permission','other','government_land','owned_by_family','owned_by_member']
WALL_C = ['wood','wood_and_brick','wood_and_concrete_board','wood_and_zinc','brick','concrete_board','zinc','other']
WALL_ORDER = ['zinc','other','wood_and_zinc','wood','wood_and_concrete_board','wood_and_brick','concrete_board','brick']
FLOOR_C = ['earth','dung','wood_planks','palm_bamboo','parquet','vinyl','ceramic_tiles','cement','carpet']
FLOOR_ORDER = ['earth','dung','palm_bamboo','wood_planks','cement','vinyl','carpet','ceramic_tiles','parquet']
REPAIR_C = ['none','minor','major','beyond_repair']; REPAIR_ORDER = ['beyond_repair','major','minor','none']
ENERGY_C = ['grid_EBS','grid_government_DEV','electricity_via_neighbours','own_generator','kerosene_candle','solar','other','none']
ENERGY_ORDER = ['none','kerosene_candle','other','electricity_via_neighbours','own_generator','solar','grid_government_DEV','grid_EBS']
COOK_C = ['wood_charcoal','kerosene','electricity','gas_propane','solar','biogas','does_not_cook','other']
COOK_ORDER = ['wood_charcoal','kerosene','other','does_not_cook','biogas','solar','gas_propane','electricity']
WASTE_C = ['collected_1x_week','collected_2x_week','collected_3plus_week','container','burned','buried','taken_to_dump','river_or_ditch','dumped_elsewhere','other']
WATER_L = [('Leidingwater in huis','piped_in_dwelling'),('Leidingwater buitenshuis, <=200m','piped_outside_<=200m'),
           ('Leidingwater buitenshuis, >200m','piped_outside_>200m'),('Regenwater in ton/bak/tank','rainwater_tank'),
           ('Put','well'),('Kreek of rivier','river_creek'),('Levering met watertank/truck','water_truck'),
           ('Gebotteld water','bottled'),('Andere drinkwatervoorziening','other')]
WATER_ORDER = ['river_creek','other','well','rainwater_tank','water_truck','piped_outside_>200m','piped_outside_<=200m','piped_in_dwelling','bottled']
TOIL_L = [('WC met waterspoeling','flush_toilet'),('Plee (privaat)','pit_latrine'),('Open put of gat in de grond','open_pit'),
          ('Rivier of kreek','river_creek'),('Bos of veld','open_defecation_bush'),('Anders','other')]
TOIL_ORDER = ['open_defecation_bush','river_creek','open_pit','other','pit_latrine','flush_toilet']
DWELL_C = ['detached','upper_floor','ground_floor','room','semi_detached','apartment','with_business','barracks','other']

def reorder(sh, cats, order): return [sh[cats.index(c)] for c in order]

for d in DIST:
    ii = np.where(hh.district == d)[0]; j = 1 + DIST.index(d)
    W = hh.wealth_score.values[ii]
    agez = nscore(hh.head_age.values[ii] + rng.random(len(ii)))
    sizez = nscore(hh.hh_size.values[ii] + rng.random(len(ii)))
    tenure_base = 0.6 * agez + 0.2 * W
    assign('tenure', d, ii, tenure_base / np.std(tenure_base), .7, TEN_ORDER, reorder(shares('J06_tenure', d), TEN_C, TEN_ORDER))
    assign('land_tenure', d, ii, tenure_base / np.std(tenure_base), .7, LAND_ORDER, reorder(shares('J07_land', d), LAND_C, LAND_ORDER))
    assign('wall_material', d, ii, W, .5, WALL_ORDER, reorder(shares('J02_walls', d), WALL_C, WALL_ORDER))
    assign('floor_material', d, ii, W, .5, FLOOR_ORDER, reorder(shares('J04_floor', d), FLOOR_C, FLOOR_ORDER))
    assign('repair_need', d, ii, W, .4, REPAIR_ORDER, reorder(shares('J08_repair', d), REPAIR_C, REPAIR_ORDER))
    assign('energy_source', d, ii, W, .3, ENERGY_ORDER, reorder(shares('J18_energy', d), ENERGY_C, ENERGY_ORDER))
    assign('cooking_fuel', d, ii, W, .3, COOK_ORDER, reorder(shares('J20_cook', d), COOK_C, COOK_ORDER))
    hh.loc[hh.index[ii], 'waste_disposal'] = rng.choice(WASTE_C, size=len(ii), p=shares('J21_waste', d) / shares('J21_waste', d).sum())
    hh.loc[hh.index[ii], 'dwelling_type'] = rng.choice(DWELL_C, size=len(ii), p=shares('J05_dwelling', d) / shares('J05_dwelling', d).sum())
    wr = dict(T['J14_water']); wsh = [wr[k][j] for k, _ in WATER_L]
    assign('drinking_water', d, ii, W, .5, WATER_ORDER, reorder(wsh, [c for _, c in WATER_L], WATER_ORDER))
    tr = dict(T['J15_toilet']); tsh = [tr[k][j] for k, _ in TOIL_L]
    assign('toilet', d, ii, W, .5, TOIL_ORDER, reorder(tsh, [c for _, c in TOIL_L], TOIL_ORDER))
    rb = 0.6 * sizez + 0.4 * W
    assign('rooms', d, ii, rb / np.std(rb), .8, list(range(1, 11)), shares('J09_rooms', d))
    assign('bedrooms', d, ii, rb / np.std(rb), .8, list(range(1, 11)), shares('J11_bedrooms', d))

ASSETS = {  # census label -> (column, correlation with wealth)
 'Koelkast': ('has_fridge', .5), 'Diepvries': ('has_freezer', .4), 'Wasmachine': ('has_washing_machine', .5),
 'Airconditioner': ('has_airco', .7), 'Internetaansluiting': ('has_internet', .6), 'Laptop': ('has_laptop', .6),
 'Computer': ('has_desktop_computer', .5), 'Mobiele telefoon/cellulair /smart phone': ('has_mobile_phone', .3),
 'Microwave': ('has_microwave', .5), 'Boiler/ Geiser': ('has_water_heater', .6), 'Lichtmotor/generator': ('has_generator', .1),
 'Waterpomp/hydrofoor': ('has_water_pump', .4), 'Smart TV': ('has_smart_tv', .5), 'Kooktoestel (gas of elektrisch)': ('has_stove', .4),
 'Wasdroger (droogtrommel)': ('has_dryer', .6), 'Alarm systeem': ('has_alarm', .6)}
TRANSPORT = {'Personenauto/ Mini-bus': ('n_car', .7), 'Pickup': ('has_pickup', .5), 'Bromfiets/ scooter': ('has_scooter', 0.0),
 'Motorfiets': ('has_motorcycle', .1), 'Fiets': ('has_bicycle', -.2), 'E-Bike / E-Scooter / E-Step': ('has_ebike', .2),
 'Bus, meer dan 8 personen': ('has_bus', .3), 'Truck': ('has_truck', .3), 'Boot /korjaal met motor': ('has_motorboat', .1),
 'Boot /korjaal zonder motor': ('has_boat_no_motor', -.1)}
for tab, spec in (('J16_assets', ASSETS), ('J17_transport', TRANSPORT)):
    for lab, (col, rho) in spec.items():
        v = T[tab][lab]; hh[col] = 0
        for d in DIST:
            ii = np.where(hh.district == d)[0]; j = 1 + DIST.index(d)
            share = v['own'][j] / (v['own'][j] + v['not'][j])
            z = latent(hh.wealth_score.values[ii], abs(rho)) * (1 if rho >= 0 else -1)
            k = int(round(share * len(ii)))
            hh.loc[hh.index[ii[np.argsort(-z)[:k]]], col] = 1
# second cars: CBvS/ABS insured passenger cars 166,921 (2023); assume 85% are household-owned (guess)
# -> ~141,900 household cars; extra cars go to the best-off car-owning households
owners = np.where(hh.n_car.values > 0)[0]
extra = int(round(0.85 * 166921 - len(owners)))
if extra > 0:
    zz = latent(hh.wealth_score.values[owners], .8)
    hh.loc[hh.index[owners[np.argsort(-zz)[:extra]]], 'n_car'] = 2
# solar panels (J.19)
hh['has_solar_panels'] = 0
for d in DIST:
    ii = np.where(hh.district == d)[0]; v = T['J19_renew'][d]
    k = int(round(v[1] / v[0] * len(ii)))
    hh.loc[hh.index[ii[np.argsort(-latent(hh.wealth_score.values[ii], .4))[:k]]], 'has_solar_panels'] = 1
hh['uses_internet'] = hh.has_internet  # placeholder; H.06 not used

# ---------- 6. resource use estimates (assumptions, see doc) ----------
grid = hh.energy_source.isin(['grid_EBS','grid_government_DEV','electricity_via_neighbours','own_generator','solar'])
kwh = (60 + 20 * hh.hh_size + 40 * hh.has_fridge + 45 * hh.has_freezer + 220 * hh.has_airco + 12 * hh.has_washing_machine
       + 70 * hh.has_water_heater + 12 * hh.has_microwave + 20 * hh.has_water_pump + 40 * hh.has_dryer + 8 * hh.has_smart_tv)
kwh = np.where(grid, kwh * np.exp(.25 * rng.standard_normal(len(hh))), 0)
# calibrate to EBS household sales: Jan-Nov 2024 average 64,705 MWh/month (EAS status report, 18 Mar 2025)
ebs = hh.energy_source.isin(['grid_EBS','electricity_via_neighbours']).values
EBS_HH_MWH_MONTH = 64705
kwh = kwh * (EBS_HH_MWH_MONTH * 1000 / kwh[ebs].sum())
hh['electricity_kwh_month'] = np.round(kwh)
lpcd = hh.drinking_water.map({'piped_in_dwelling': 130, 'bottled': 130, 'piped_outside_<=200m': 60, 'piped_outside_>200m': 45}).fillna(35)
hh['water_m3_month'] = np.round(lpcd * hh.hh_size * 30 / 1000, 1)
hh['waste_kg_week'] = np.round(hh.hh_size * np.where(hh.residence_type == 'urban', 0.6, 0.45) * 7, 1)
hh['vehicle_fuel_l_month'] = hh.n_car * 120 + hh.has_pickup * 150 + hh.has_scooter * 25 + hh.has_motorcycle * 30 + hh.has_motorboat * 60
hh['lpg_kg_month'] = np.where(hh.cooking_fuel == 'gas_propane', np.round(4 + 1.5 * hh.hh_size, 1), 0)

# ---------- 7. location ----------
# Resort polygons: official COD admin-2 (62 ressorten), clipped to land below.
# Small resorts (< 100 km2, all of Paramaribo and Wanica and town resorts): uniform inside the polygon.
# Larger resorts: around settlement anchor points (resort_anchors.py), kept inside the polygon;
# an anchor that falls outside its polygon is moved to the nearest point inside it.
import shapely
from shapely.geometry import shape, Point
from shapely.ops import nearest_points
# v3: official OCHA COD admin-2 boundaries (HDX cod-ab-sur, source: Government of Suriname, valid from 2019-10-24).
# geoBoundaries was dropped: several Paramaribo resort names sit on the wrong polygon (its "Centrum" covers Flora).
COD_NAME = {('Brokopondo','Brownsweg'):'Bronsweg',('Brokopondo','Centrum'):'Brokopondo Centrum',('Brokopondo','Marechallkreek'):'Marschalkreek',
    ('Marowijne','Moengo Tapu'):'Moengotapoe',('Marowijne','Wanhatti'):'Wanhati',('Nickerie','Oostelijke Polders'):'Oostelijke polder',
    ('Nickerie','Westelijke Polders'):'Westelijk polder',('Para','Bigi Poika'):'Bigi poika',('Paramaribo','Tammenga'):'Tamenga',
    ('Paramaribo','Weg Naar Zee'):'Weg naar Zee',('Saramacca','Calcutta'):'Calcuta',('Saramacca','Wayambo'):'Wayamboweg',('Wanica','De Nieuwe Grond'):'De nieuwe grond'}
POLY = {}
for f in json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'cod_sur_admin2.geojson')))['features']:
    d, r = f['properties']['adm1_name'], f['properties']['adm2_name']
    key = (d, COD_NAME.get((d, r), r))
    if key in ANCHORS: POLY[key] = shape(f['geometry'])   # Patamacca has no census resort: ignored
assert set(ANCHORS) <= set(POLY), set(ANCHORS) - set(POLY)
# v2: clip resorts to land (coastal resort polygons reach into the sea and river mouths)
LAND = shape(json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'land_suriname.geojson')))['geometry'])
for key, geom in POLY.items():
    g2 = geom.intersection(LAND)
    if not g2.is_empty and g2.area > 0.2 * geom.area: POLY[key] = g2
def area_km2(geom): return geom.area * 111.32 * 110.6
def inside_anchor(geom, la, lo):
    p = Point(lo, la)
    if geom.contains(p): return la, lo
    q = nearest_points(geom.buffer(-0.002) if not geom.buffer(-0.002).is_empty else geom, p)[0]
    return q.y, q.x
def sample_in(geom, n, la=None, lo=None, sg=None):
    xs = np.empty(0); ys = np.empty(0); minx, miny, maxx, maxy = geom.bounds; tries = 0
    while len(xs) < n and tries < 200:
        m = (n - len(xs)) * 3 + 10; tries += 1
        if la is None: x = rng.uniform(minx, maxx, m); y = rng.uniform(miny, maxy, m)
        else: x = lo + sg * rng.standard_normal(m); y = la + sg * rng.standard_normal(m)
        ok = shapely.contains_xy(geom, x, y); xs = np.r_[xs, x[ok]]; ys = np.r_[ys, y[ok]]
    if len(xs) < n:  # fall back to uniform inside the polygon
        return sample_in(geom, n) if la is not None else (np.full(n, geom.representative_point().y), np.full(n, geom.representative_point().x))
    return ys[:n], xs[:n]
lat = np.zeros(len(hh)); lon = np.zeros(len(hh))
for (d, r), anchors in ANCHORS.items():
    ii = np.where((hh.district == d) & (hh.resort == r))[0]
    if not len(ii): continue
    geom = POLY[(d, r)]
    if area_km2(geom) < 100 or d in ('Paramaribo', 'Wanica'):
        lat[ii], lon[ii] = sample_in(geom, len(ii)); continue
    aw = np.array([a[2] for a in anchors], float); pick = rng.choice(len(anchors), size=len(ii), p=aw / aw.sum())
    for k, (la, lo, _, sg) in enumerate(anchors):
        jj = ii[pick == k]
        if len(jj):
            la2, lo2 = inside_anchor(geom, la, lo); lat[jj], lon[jj] = sample_in(geom, len(jj), la2, lo2, sg)
# v3: put households on real buildings. OpenStreetMap building footprints (HOT export via HDX, snapshot
# 2026-12-02, ODbL, (c) OpenStreetMap contributors), non-residential tags and footprints <15 or >1500 m2 dropped.
# Each household picks a building in its resort, weighted by footprint area (bigger buildings hold more
# households). Where OSM has few buildings (share p = buildings / (0.5 x households) < 1), only a share p of
# households is put on buildings; the rest keep the settlement-point placement above.
B = pd.read_csv(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'osm_buildings_sur.csv'))
B_COVER = {}; on_b = np.zeros(len(hh), bool)
for (d, r) in ANCHORS:
    ii = np.where((hh.district == d) & (hh.resort == r))[0]
    if not len(ii): continue
    geom = POLY[(d, r)]; minx, miny, maxx, maxy = geom.bounds
    bx = B[(B.lon >= minx) & (B.lon <= maxx) & (B.lat >= miny) & (B.lat <= maxy)]
    bx = bx[shapely.contains_xy(geom, bx.lon.values, bx.lat.values)]
    p = min(1.0, len(bx) / (0.5 * len(ii))) if len(bx) >= 5 else 0.0
    B_COVER[(d, r)] = (len(ii), len(bx), p)
    if p == 0: continue
    jj = ii[rng.random(len(ii)) < p]
    w = np.sqrt(bx.area_m2.clip(lower=20).values); k = rng.choice(len(bx), size=len(jj), p=w / w.sum())
    on_b[jj] = True; lat[jj] = bx.lat.values[k] + rng.normal(0, 0.00003, len(jj)); lon[jj] = bx.lon.values[k] + rng.normal(0, 0.00003, len(jj))
hh['lat'] = np.round(lat, 5); hh['lon'] = np.round(lon, 5)
print('households on OSM buildings', int(on_b.sum()), 'of', len(hh))
pd.DataFrame([(d, r, *v) for (d, r), v in B_COVER.items()], columns=['district','resort','households','osm_buildings','share_on_buildings']).to_csv(os.path.join(OUT, 'building_coverage.csv'), index=False)

# ---------- 7b. collective quarters: institutions and gold-field camps (A.04) ----------
# The census gives only district, sex and age for the 10,856 people outside private households.
# Assumptions: everyone in collective quarters in Sipaliwini and Brokopondo lives in a gold-field camp
# (camps ~25 people); elsewhere they live in institutions (~40 people). See methods doc.
CAMP_DIST = {'Sipaliwini', 'Brokopondo'}
crow = []; cq = []; qid = 900000
A4G = ['0-4','5-9','10-14','15-19','20-24','25-29','30-34','35-39','40-44','45-49','50-54','55-59','60-64','65-69','70-74','75+']
for d in DIST:
    j = 1 + DIST.index(d); people = []
    for sx, key in (('M', 'Man'), ('F', 'Vrouw')):
        for g in A4G:
            n = T['A04_coll'][key].get(g, [0] * 11)[j]
            lo = 75 if g == '75+' else int(g.split('-')[0]); width = 15 if g == '75+' else 5
            people += [(sx, lo + int(rng.integers(0, width))) for _ in range(n)]
    if not people: continue
    qtype = 'gold_field_camp' if d in CAMP_DIST else 'institution'
    size = 25 if qtype == 'gold_field_camp' else 40
    nq = max(1, round(len(people) / size)); order = rng.permutation(len(people))
    rnames = [r for r, _ in RES_LIST[d]]; rw = np.array([v[0] for _, v in RES_LIST[d]], float)
    for q in range(nq):
        qid += 1; r = rng.choice(rnames, p=rw / rw.sum())
        la, lo_, _, sg = ANCHORS[(d, r)][rng.integers(len(ANCHORS[(d, r)]))]
        la, lo_ = inside_anchor(POLY[(d, r)], la, lo_)
        spread = 0.08 if qtype == 'gold_field_camp' else sg   # camps lie away from villages (~9 km)
        qy, qx = sample_in(POLY[(d, r)], 1, la, lo_, spread)
        cq.append(dict(quarters_id=qid, district=d, resort=r, quarters_type=qtype, lat=round(float(qy[0]), 5), lon=round(float(qx[0]), 5)))
        for k in order[q::nq]:
            sx, age = people[k]; crow.append((qid, sx, age, qtype, d))
CQ = pd.DataFrame(cq)
C = pd.DataFrame(crow, columns=['hh_id','sex','age','living_quarters','district'])
C.insert(0, 'person_id', np.arange(P.person_id.max() + 1, P.person_id.max() + 1 + len(C)))
C['relation'] = 'collective_resident'
C['labour_status'] = np.where(C.age >= 15, 'inactive', 'not_applicable')
C['employment_position'] = ''; C['sector'] = ''; C['mining_subsector'] = ''
camp_adult = (C.living_quarters == 'gold_field_camp') & (C.age >= 15) & (C.age < 65)
pe = np.where(C.sex == 'M', 0.85, 0.60)          # assumption
emp_c = camp_adult & (rng.random(len(C)) < pe)
C.loc[emp_c, 'labour_status'] = 'employed'
m_ = emp_c & (rng.random(len(C)) < np.where(C.sex == 'M', 0.85, 0.30))
C.loc[m_, 'sector'] = 'mining'; C.loc[m_, 'mining_subsector'] = 'small_scale_gold'
oth = emp_c & ~m_
C.loc[oth, 'sector'] = rng.choice(['retail','hospitality','transport','other_services'], size=oth.sum(), p=[.35,.35,.15,.15])
C.loc[emp_c, 'employment_position'] = np.where(rng.random(emp_c.sum()) < 0.6, 'own_account', 'employee_private')
C['earnings'] = 0.0
C.loc[m_, 'earnings'] = np.round(18000 * np.exp(0.9 * rng.standard_normal(m_.sum())), -1)    # guess
C.loc[oth, 'earnings'] = np.round(11000 * np.exp(0.7 * rng.standard_normal(oth.sum())), -1)  # guess
C['aov'] = np.where(C.age >= 60, AOV + SUPP, 0); C['occ_pension'] = 0.0; C['disability'] = False
C['fbmmeb'] = 0; C['property_income'] = 0
P['living_quarters'] = 'private_household'
P = pd.concat([P, C[P.columns.intersection(C.columns).tolist() + [c for c in C.columns if c not in P.columns]]], ignore_index=True)
CQ = CQ.merge(C.groupby('hh_id').agg(n_persons=('person_id', 'size'), n_employed=('labour_status', lambda s: (s == 'employed').sum()),
                                     earnings=('earnings', 'sum')), left_on='quarters_id', right_index=True)
CQ.to_csv(os.path.join(OUT, 'collective_quarters.csv'), index=False)
print('collective quarters', len(CQ), 'persons', len(C), 'employed', int(emp_c.sum()))

# ---------- 8. output ----------
hh['head_agegrp'] = hh.head_agegrp.map(lambda g: AGES[g])
hh = hh.drop(columns=['gov_worker','uses_internet','income_cash_plus_inkind'])
hh['any_gov_worker'] = hh.hh_id.isin(P[P.employment_position.isin(['employee_government','employee_parastatal'])].hh_id)
hh['wealth_score'] = hh.wealth_score.round(3)
for c in ['income_market','income_total','income_cash','earnings','occ_pension','property_income','remittances']:
    hh[c] = hh[c].round(0).astype(int)
hh.to_csv(os.path.join(OUT, 'households.csv'), index=False)
P = P.drop(columns=['residence_type'])
P['earnings'] = P.earnings.astype(int); P['occ_pension'] = P.occ_pension.astype(int); P['property_income'] = P.property_income.astype(int)
P.to_csv(os.path.join(OUT, 'persons.csv'), index=False)
print('wrote', len(hh), 'households and', len(P), 'persons')
