"""Binary answers for the big tables (Apache Arrow IPC stream): a few times smaller than JSON and read straight into
typed arrays in the browser. The rest of the answer travels as JSON in the schema's metadata (key 'json')."""
from __future__ import annotations
import json

import pyarrow as pa
from fastapi.responses import Response

MEDIA = 'application/vnd.apache.arrow.stream'


def response(columns: dict, meta: dict) -> Response:
    table = pa.table(columns).replace_schema_metadata({'json': json.dumps(meta, separators=(',', ':'))})
    sink = pa.BufferOutputStream()
    with pa.ipc.new_stream(sink, table.schema) as w:
        w.write_table(table)
    return Response(sink.getvalue().to_pybytes(), media_type=MEDIA)


def traffic(summary: dict) -> Response:
    """roads as columns (id, v/c, vehicles this hour, vehicles a day); destinations and the rest as JSON"""
    r = summary.pop('roads')
    cols = {'id': pa.array([x[0] for x in r], pa.int32()), 'vc': pa.array([x[1] for x in r], pa.float32()),
            'veh': pa.array([x[2] for x in r], pa.float32()), 'day': pa.array([x[3] for x in r], pa.float32())}
    return response(cols, summary)


def cars(out: dict) -> Response:
    """every point of every leg as columns (car, leg, lon, lat, minute); the cars and legs without points as JSON"""
    car, leg, lon, lat, mins = [], [], [], [], []
    for ci, c in enumerate(out['cars']):
        for li, l in enumerate(c['legs']):
            n = len(l['min'])
            car += [ci] * n; leg += [li] * n
            lon += [p[0] for p in l['coords']]; lat += [p[1] for p in l['coords']]; mins += l['min']
            del l['coords'], l['min']
    cols = {'car': pa.array(car, pa.int32()), 'leg': pa.array(leg, pa.int16()), 'lon': pa.array(lon, pa.float32()),
            'lat': pa.array(lat, pa.float32()), 'min': pa.array(mins, pa.float32())}
    return response(cols, out)
