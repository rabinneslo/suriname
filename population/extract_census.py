"""Extract the census 2024 tables needed for the synthetic population into JSON.
Usage: python3 -I extract_census.py census.txt out.json"""
import re, sys, json
lines = open(sys.argv[1], encoding='utf-8').read().split('\n')
DIST = ["Paramaribo","Wanica","Nickerie","Coronie","Saramacca","Commewijne","Marowijne","Para","Brokopondo","Sipaliwini"]
NUM = r'(?:\d{1,3}(?:,\d{3})+|\d+|-)'
rowre = re.compile(r'^\s*(.*?[A-Za-z+\)0-9>=<][^\d]*?|\d+-\d+|\d+\+|\d+)\s+((?:' + NUM + r'\s*)+)$')

def find(title, nth=0):
    hits = [i for i,l in enumerate(lines) if l.strip().startswith(title) and i>5000]
    return hits[nth]

def rows(start, n=80, ncols=None):
    out = []
    for l in lines[start+1:start+n]:
        if l.strip().startswith('Tabel '): break
        toks = l.split()
        # split label/numbers from the right
        nums = []
        while toks and re.fullmatch(NUM, toks[-1]):
            nums.append(toks.pop())
        nums = nums[::-1]
        if not nums or not toks: continue
        label = ' '.join(toks)
        vals = [0 if x=='-' else int(x.replace(',','')) for x in nums]
        if ncols and len(vals)!=ncols: continue
        out.append((label, vals))
    return out

def by_district(title, ncols, nth=0, n=40):
    """table with districts as rows"""
    r = rows(find(title, nth), n, ncols)
    d = {lab: v for lab, v in r if lab in DIST + ['Totaal']}
    return d

T = {}
T['H01_size'] = by_district('Tabel H.01:', 11)                 # total,1..9,10+
T['H04a_comp'] = by_district('Tabel H.04a:', 8)               # total, single, couple0, couplek, mother, father, extended, composite
T['J01_building'] = by_district('Tabel J.01:', 10)
T['J02_walls'] = by_district('Tabel J.02:', 9)
T['J03_roof'] = by_district('Tabel J.03:', 8)
T['J04_floor'] = by_district('Tabel J.04:', 10)
T['J05_dwelling'] = by_district('Tabel J.05:', 10)
T['J06_tenure'] = by_district('Tabel J.06:', 10)
T['J07_land'] = by_district('Tabel J.07:', 8)
T['J08_repair'] = by_district('Tabel J.08:', 5)
T['J09_rooms'] = by_district('Tabel J.09:', 11)
T['J11_bedrooms'] = by_district('Tabel J.11:', 11)
T['J18_energy'] = by_district('Tabel J.18:', 9)
T['J19_renew'] = by_district('Tabel J.19:', 6)
T['J20_cook'] = by_district('Tabel J.20:', 9)
T['J21_waste'] = by_district('Tabel J.21:', 11)
T['G02a_labour'] = by_district('Tabel G.02a:', 12)

# tables with categories as rows, districts as columns (11 cols)
def by_category(title, ncols=11, nth=0, n=60):
    return rows(find(title, nth), n, ncols)
T['J14_water'] = by_category('Tabel J.14:')
T['J15_toilet'] = by_category('Tabel J.15:')
T['C06_lang'] = by_category('Tabel C.06:')
# multi-page tables: J.16, J.17 (In bezit / Niet in bezit pairs; label on previous line)
def owned(title):
    res = {}
    idxs = [i for i,l in enumerate(lines) if l.strip().startswith(title)]
    idxs = [i for i in idxs if i > 5000]
    for s in idxs:
        prev = None
        for l in lines[s+1:s+70]:
            if l.strip().startswith('Tabel '): break
            st = l.strip()
            if not st: continue
            if st.startswith('In bezit') or st.startswith('Niet in bezit'):
                toks = st.split(); nums=[]
                while toks and re.fullmatch(NUM,toks[-1]): nums.append(toks.pop())
                vals=[0 if x=='-' else int(x.replace(',','')) for x in nums[::-1]]
                if st.startswith('In bezit'): res.setdefault(prev,{})['own']=vals
                else: res.setdefault(prev,{})['not']=vals
            elif not re.search(r'\d{2,}', st) and not st.startswith(('Huishoudelijke','faciliteiten','Transportmiddel','Totaal')):
                prev = st
    return res
T['J16_assets'] = owned('Tabel J.16:')
T['J17_transport'] = owned('Tabel J.17:')

# age x sex x district: A.03 (actually total population), A.04 (collective), H.03 heads, E.02 disability
def age_sex_district(title, ncols=11):
    idxs = [i for i,l in enumerate(lines) if l.strip().startswith(title)]
    idxs = [i for i in idxs if i > 5000]
    out = {}; sex='Totaal'
    for s in idxs:
        for l in lines[s+1:s+40]:
            if l.strip().startswith('Tabel '): break
            st=l.strip()
            for sx in ['Totaal','Man','Vrouw']:
                if st.startswith(sx+' ') or st==sx:
                    sex = sx
            r = rows(s-1+lines[s:s+40].index(l) , 2, ncols) if False else None
            toks=st.split(); nums=[]
            while toks and re.fullmatch(NUM,toks[-1]): nums.append(toks.pop())
            if len(nums)!=ncols: continue
            lab=' '.join(toks)
            vals=[0 if x=='-' else int(x.replace(',','')) for x in nums[::-1]]
            if lab in ('Totaal','Man','Vrouw'): lab='ALL'
            out.setdefault(sex,{})[lab]=vals
    return out
T['A03_pop'] = age_sex_district('Tabel A.03')
T['A04_coll'] = age_sex_district('Tabel A.04:')
T['H03_heads'] = age_sex_district('Tabel H.03:')
T['E02_disab'] = age_sex_district('Tabel E.02:')
# national by age: G.01 labour (13 cols), G.03 position (10 cols), G.09 income type (13 cols)
def age_rows(title, ncols):
    idxs=[i for i,l in enumerate(lines) if l.strip().startswith(title) and i>5000]
    out={}; sex='Totaal'
    for s in idxs:
        for l in lines[s+1:s+40]:
            if l.strip().startswith('Tabel '): break
            st=l.strip()
            for sx in ['Totaal','Man','Vrouw']:
                if st.startswith(sx+' '): sex=sx
            toks=st.split(); nums=[]
            while toks and re.fullmatch(NUM,toks[-1]): nums.append(toks.pop())
            if len(nums)!=ncols: continue
            lab=' '.join(toks)
            if lab in ('Totaal','Man','Vrouw'): lab='ALL'
            out.setdefault(sex,{})[lab]=[0 if x=='-' else int(x.replace(',','')) for x in nums[::-1]]
    return out
T['G01_labour_age'] = age_rows('Tabel G.01:', 12)
T['G03_position'] = age_rows('Tabel G.03:', 9)
T['G09_incometype'] = age_rows('Tabel G.09:', 13)
# H.05a composition x head sex x district
r = rows(find('Tabel H.05a:',0), 40, 11)
comp=None; h05={}
for lab,v in r:
    if lab in ('Man','Vrouw'): h05.setdefault(comp,{})[lab]=v
    else:
        comp=lab if lab not in h05 else lab+' (2)'; h05.setdefault(comp,{})['Totaal']=v
T['H05a_comp_sex'] = h05
# A.05 resorts
r = rows(find('Tabel A.05:',0), 60, 3) + rows(find('Tabel A.05:',1), 60, 3)
# Sarakreek (Brokopondo) is missing from A.05 in the report; population from A.02 (area unknown)
i = [k for k,(l,v) in enumerate(r) if l=='Bronsweg'][0]
r.insert(i+1, ('Sarakreek', [766, 0, 0]))
T['A05_resorts'] = r
# --- manual fixes ---
# J.11 Saramacca row is garbled in the PDF text layer: '760 2,336 3,202 1,028 190 68 3- --'
T['J11_bedrooms']['Saramacca'] = [7589, 760, 2336, 3202, 1028, 190, 68, 5, 0, 0, 0]
# J.16: the PDF drops the Sipaliwini column; derive it as total minus the other nine districts
for item, d in T['J16_assets'].items():
    for k in ('own','not'):
        v = d[k]; d[k] = v + [v[0] - sum(v[1:])]
json.dump(T, open(sys.argv[2],'w'), indent=1, ensure_ascii=False)
for k,v in T.items(): print(k, len(v))
