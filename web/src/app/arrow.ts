/** Binary answers (Apache Arrow IPC, `format=arrow`): the big tables as typed columns, the rest as JSON in the metadata. */
import { tableFromIPC } from 'apache-arrow';
import type { TrafficSummary } from './destinations';
import type { CarsResponse } from './cars';

function read(buf: ArrayBuffer): { cols: Record<string, ArrayLike<number>>; meta: Record<string, unknown> } {
  const t = tableFromIPC(new Uint8Array(buf));
  const cols: Record<string, ArrayLike<number>> = {};
  for (const f of t.schema.fields) cols[f.name] = (t.getChild(f.name)?.toArray() ?? []) as ArrayLike<number>;
  return { cols, meta: JSON.parse(t.schema.metadata.get('json') ?? '{}') };
}

/** /api/runs/{id}/traffic?format=arrow */
export function decodeTraffic(buf: ArrayBuffer): TrafficSummary {
  const { cols, meta } = read(buf);
  const n = cols['id']?.length ?? 0;
  const roads: [number, number, number, number][] = new Array(n);
  for (let i = 0; i < n; i++) roads[i] = [cols['id'][i], cols['vc'][i], cols['veh'][i], cols['day'][i]];
  return { ...(meta as unknown as TrafficSummary), roads };
}

/** /api/runs/{id}/cars?format=arrow: points back into each car's legs */
export function decodeCars(buf: ArrayBuffer): CarsResponse {
  const { cols, meta } = read(buf);
  const out = meta as unknown as CarsResponse;
  for (const c of out.cars) for (const l of c.legs) { l.coords = []; l.min = []; }
  const car = cols['car'], leg = cols['leg'], lon = cols['lon'], lat = cols['lat'], min = cols['min'];
  for (let i = 0; i < car.length; i++) {
    const l = out.cars[car[i]].legs[leg[i]];
    l.coords.push([lon[i], lat[i]]);
    l.min.push(min[i]);
  }
  return out;
}
