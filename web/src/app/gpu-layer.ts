/**
 * Every household and every car at once, drawn on the graphics card (deck.gl over MapLibre): ~171,000 homes and
 * ~140,000 cars, also zoomed out. Cars follow their tours for the day (/api/runs/{id}/fleet): at home, driving (a straight
 * line between home and destination), or parked at the destination. Positions are worked out for the minute shown, in
 * plain typed arrays, and handed to deck.gl as binary attributes.
 */
import { Table, tableFromIPC } from 'apache-arrow';

export interface Homes { n: number; lon: Float32Array; lat: Float32Array; cars: Int8Array; ids: Int32Array; inc?: Float32Array; }
export interface Fleet { cars: number; car: Int32Array; hh: Int32Array; destLon: Float32Array; destLat: Float32Array; dep: Uint16Array; arr: Uint16Array; leave: Uint16Array; back: Uint16Array; }
export interface FleetState { positions: Float32Array; colors: Uint8Array; driving: number; parked: number; home: number; }

const NO_TOUR = 65535;
export const CAR_COLORS = { driving: [29, 78, 216, 230], parked: [100, 116, 139, 70], home: [0, 0, 0, 0] } as const;   // cars at home are not drawn

function col<T>(t: Table, name: string): T {
  return t.getChild(name)!.toArray() as unknown as T;
}

export function decodeHomes(buf: ArrayBuffer): Homes {
  const t = tableFromIPC(new Uint8Array(buf));
  return { n: t.numRows, lon: col(t, 'lon'), lat: col(t, 'lat'), cars: col(t, 'n_car'), ids: col(t, 'hh_id'), inc: col(t, 'inc_pc') };
}

export function decodeFleet(buf: ArrayBuffer): Fleet {
  const t = tableFromIPC(new Uint8Array(buf));
  const meta = JSON.parse(t.schema.metadata.get('json') ?? '{}');
  return {
    cars: meta.cars ?? 0, car: col(t, 'car'), hh: col(t, 'hh'), destLon: col(t, 'dest_lon'), destLat: col(t, 'dest_lat'),
    dep: col(t, 'dep'), arr: col(t, 'arr'), leave: col(t, 'leave'), back: col(t, 'back'),
  };
}

/** where every car is at `minute` (0-1440) of the day; rows are ordered by car, a car can have several tours */
export function fleetAt(f: Fleet, homes: Homes, minute: number, out?: FleetState): FleetState {
  const n = f.cars;
  const positions = out?.positions.length === n * 2 ? out.positions : new Float32Array(n * 2);
  const colors = out?.colors.length === n * 4 ? out.colors : new Uint8Array(n * 4);
  const state = new Uint8Array(n);           // 0 home, 1 driving, 2 parked
  for (let i = 0; i < f.car.length; i++) {
    const c = f.car[i], h = f.hh[i];
    if (state[c] !== 0) continue;            // an earlier tour of this car is on now
    const hx = homes.lon[h], hy = homes.lat[h];
    positions[2 * c] = hx; positions[2 * c + 1] = hy;
    const dep = f.dep[i];
    if (dep === NO_TOUR || minute < dep || minute >= f.back[i]) continue;
    const arr = f.arr[i], leave = f.leave[i], back = f.back[i], dx = f.destLon[i], dy = f.destLat[i];
    if (minute < arr) {
      const s = (minute - dep) / Math.max(1, arr - dep);
      positions[2 * c] = hx + s * (dx - hx); positions[2 * c + 1] = hy + s * (dy - hy); state[c] = 1;
    } else if (minute < leave) {
      positions[2 * c] = dx; positions[2 * c + 1] = dy; state[c] = 2;
    } else {
      const s = (minute - leave) / Math.max(1, back - leave);
      positions[2 * c] = dx + s * (hx - dx); positions[2 * c + 1] = dy + s * (hy - dy); state[c] = 1;
    }
  }
  let driving = 0, parked = 0;
  for (let c = 0; c < n; c++) {
    const k = state[c] === 1 ? CAR_COLORS.driving : state[c] === 2 ? CAR_COLORS.parked : CAR_COLORS.home;
    colors.set(k, 4 * c);
    if (state[c] === 1) driving++; else if (state[c] === 2) parked++;
  }
  return { positions, colors, driving, parked, home: n - driving - parked };
}
