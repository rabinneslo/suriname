/** Car trips from home to the household's own destination (from /api/runs/{id}/trips): position along the route at a given minute, and close encounters. */
export interface Trip {
  hh_id: number;
  to_home: boolean;
  purpose?: 'work' | 'school' | 'shop' | 'health' | 'gov';
  dest?: { kind: string; name: string; id: number };
  depart_min: number;   // minute within the hour the car leaves
  coords: [number, number][];
  min: number[];        // minutes since departure at each coordinate
}

export interface TripsResponse { trips: Trip[]; per_dot: number; total_trips: number; }

/**
 * Where a trip's car is at minute `m` of the looping hour (0..60), or null when it is not on the road.
 * A trip that starts late in the hour carries on into the next loop, so long trips do not vanish at minute 60.
 */
export function tripPosition(trip: Trip, m: number): [number, number] | null {
  const dur = trip.min[trip.min.length - 1];
  for (const t of [m - trip.depart_min, m + 60 - trip.depart_min]) {
    if (t < 0 || t > dur) continue;
    let lo = 0, hi = trip.min.length - 1;
    while (hi - lo > 1) {
      const mid = (lo + hi) >> 1;
      if (trip.min[mid] <= t) lo = mid; else hi = mid;
    }
    const span = trip.min[hi] - trip.min[lo] || 1;
    const f = Math.min(1, Math.max(0, (t - trip.min[lo]) / span));
    const [a, b] = [trip.coords[lo], trip.coords[hi]];
    return [a[0] + f * (b[0] - a[0]), a[1] + f * (b[1] - a[1])];
  }
  return null;
}

/** indexes of `cars` within `km` of any point in `others` (grid hashing, so it stays fast with thousands of dots) */
export function nearOthers(cars: [number, number][], others: [number, number][], km = 0.015): number[] {
  const cell = km / 111.32; // degrees; longitude cells are a little wider than needed, which is fine
  const grid = new Map<string, [number, number][]>();
  for (const p of others) {
    const k = `${Math.floor(p[0] / cell)},${Math.floor(p[1] / cell)}`;
    const list = grid.get(k);
    if (list) list.push(p); else grid.set(k, [p]);
  }
  const kx = Math.cos((5.8 * Math.PI) / 180);
  const out: number[] = [];
  cars.forEach((c, i) => {
    const cx = Math.floor(c[0] / cell), cy = Math.floor(c[1] / cell);
    for (let dx = -1; dx <= 1; dx++) for (let dy = -1; dy <= 1; dy++) {
      for (const p of grid.get(`${cx + dx},${cy + dy}`) ?? []) {
        if (Math.hypot((p[0] - c[0]) * 111.32 * kx, (p[1] - c[1]) * 111.32) <= km) { out.push(i); return; }
      }
    }
  });
  return out;
}
