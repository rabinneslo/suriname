"""Download trip destinations in Suriname from OpenStreetMap (Overpass API) into data/destinations.geojson.

Kinds: school, hospital (hospitals, clinics, doctors), government, office, shop, port, mine.
Each destination is one point (the centre of a mapped building or area) with its name, kind, a subtype and an
approximate footprint in m² (from the bounding box, a node counts as a small building). The footprint gives the
destination its pull: a big market or hospital attracts more trips than a corner shop.

    python scripts/fetch_destinations.py          # needs internet; takes about a minute

OSM coverage in Suriname is uneven (fewer schools are mapped than exist), so the model is as good as the map.
"""
from __future__ import annotations
import json
import math
import pathlib
import time
import urllib.parse
import urllib.request

OUT = pathlib.Path(__file__).resolve().parent.parent / 'data' / 'destinations.geojson'
URL = 'https://overpass-api.de/api/interpreter'
QUERIES = {
    'school': 'nwr["amenity"~"^(school|college|university|kindergarten)$"](area.a);',
    'hospital': 'nwr["amenity"~"^(hospital|clinic|doctors)$"](area.a);nwr["healthcare"](area.a);',
    'government': 'nwr["amenity"~"^(townhall|courthouse|police|fire_station|post_office)$"](area.a);'
                  'nwr["office"="government"](area.a);nwr["government"](area.a);',
    'office': 'nwr["office"]["office"!="government"](area.a);nwr["building"="office"](area.a);',
    'shop': 'nwr["shop"](area.a);nwr["amenity"="marketplace"](area.a);',
    'port': 'nwr["harbour"](area.a);nwr["landuse"="port"](area.a);nwr["industrial"="port"](area.a);'
            'nwr["amenity"="ferry_terminal"](area.a);',
    'mine': 'nwr["landuse"="quarry"](area.a);nwr["man_made"~"^(mineshaft|adit)$"](area.a);nwr["industrial"="mine"](area.a);',
}
# Paramaribo's main port is not tagged as a port in OSM; added by hand (position approximate)
EXTRA = [{'kind': 'port', 'name': 'Nieuwe Haven (haven van Paramaribo)', 'sub': 'port', 'lon': -55.1585, 'lat': 5.8185, 'm2': 250_000}]
NODE_M2 = {'school': 1500, 'hospital': 400, 'government': 600, 'office': 400, 'shop': 150, 'port': 2000, 'mine': 20_000}
MAX_M2 = 2_000_000   # gold fields can be huge polygons; cap their pull


def overpass(body: str) -> list[dict]:
    q = f'[out:json][timeout:170];area["ISO3166-1"="SR"][admin_level=2]->.a;({body});out tags bb;'
    data = urllib.parse.urlencode({'data': q}).encode()
    for attempt in range(5):
        try:
            req = urllib.request.Request(URL, data=data, headers={'User-Agent': 'suriname-sim/0.1'})
            with urllib.request.urlopen(req, timeout=200) as r:
                return json.load(r)['elements']
        except Exception as e:  # rate limited or busy: wait and retry
            print('  retry', attempt + 1, e)
            time.sleep(30)
    raise RuntimeError('Overpass did not answer')


def subtype(kind: str, t: dict) -> str:
    if kind == 'mine':
        return 'gold' if t.get('resource') == 'gold' else (t.get('resource') or 'quarry')
    for k in ('amenity', 'shop', 'office', 'healthcare', 'government', 'industrial'):
        if k in t:
            return t[k]
    return kind


def main() -> None:
    feats, seen = [], set()
    for kind, body in QUERIES.items():
        els = overpass(body)
        print(kind, len(els))
        for e in els:
            key = (e['type'], e['id'])
            if key in seen:          # a building tagged twice (e.g. office=government and government=*) counts once
                continue
            seen.add(key)
            t = e.get('tags', {})
            if 'center' in e:
                lon, lat = e['center']['lon'], e['center']['lat']
            elif 'lat' in e:
                lon, lat = e['lon'], e['lat']
            elif 'bounds' in e:   # Overpass sends only the box for 'out center bb': use its centre
                b = e['bounds']
                lon, lat = (b['minlon'] + b['maxlon']) / 2, (b['minlat'] + b['maxlat']) / 2
            else:
                continue
            if 'bounds' in e:
                b = e['bounds']
                w = (b['maxlon'] - b['minlon']) * 111_320 * math.cos(math.radians(lat))
                h = (b['maxlat'] - b['minlat']) * 111_320
                m2 = max(NODE_M2[kind] / 4, min(MAX_M2, 0.6 * w * h))   # a polygon fills about 60% of its box
            else:
                m2 = NODE_M2[kind]
            feats.append({'type': 'Feature', 'properties': {
                'osm': f"{e['type'][0]}{e['id']}", 'kind': kind, 'sub': subtype(kind, t),
                'name': t.get('name') or t.get('operator') or '', 'm2': round(m2)},
                'geometry': {'type': 'Point', 'coordinates': [round(lon, 6), round(lat, 6)]}})
        time.sleep(5)
    for x in EXTRA:
        feats.append({'type': 'Feature', 'properties': {'osm': '', 'kind': x['kind'], 'sub': x['sub'], 'name': x['name'], 'm2': x['m2']},
                      'geometry': {'type': 'Point', 'coordinates': [x['lon'], x['lat']]}})
    OUT.write_text(json.dumps({'type': 'FeatureCollection',
                               'note': 'Trip destinations from OpenStreetMap (Overpass API, © OpenStreetMap contributors, ODbL), '
                                       f'downloaded {time.strftime("%Y-%m-%d")}; m2 = approximate footprint',
                               'features': feats}, separators=(',', ':')))
    print('wrote', OUT, len(feats))


if __name__ == '__main__':
    main()
