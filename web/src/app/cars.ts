/** Every car, all day (from /api/runs/{id}/cars): where each car is at a clock time, and its day in words. */
export interface Leg {
  purpose: 'work' | 'school' | 'shop' | 'health' | 'gov';
  label: string;
  kind: string;
  name: string;
  dest_id: number;
  dest: [number, number];
  to_home: boolean;
  coords: [number, number][];
  /** clock time at each coordinate, minutes since midnight */
  min: number[];
}
export interface CarPlan { hh_id: number; car: number; home: [number, number]; legs: Leg[]; }
export interface CarsResponse { cars: CarPlan[]; total: number; shown: number; }

export interface HouseholdDay {
  household: { hh_id: number; area_id: string; district: string; hh_size: number; inc_pc: number; poor: boolean; sector_label: string; n_car: number; has_moped: boolean; lon: number; lat: number };
  destinations: Record<string, { kind: string; name: string; id: number; lon: number; lat: number; km: number }>;
  cars: CarPlan[];
}

export type CarState = { state: 'driving' | 'parked'; pos: [number, number] } | { state: 'home'; pos: [number, number] };

function along(leg: Leg, t: number): [number, number] {
  const m = leg.min;
  let lo = 0, hi = m.length - 1;
  while (hi - lo > 1) {
    const mid = (lo + hi) >> 1;
    if (m[mid] <= t) lo = mid; else hi = mid;
  }
  const f = Math.min(1, Math.max(0, (t - m[lo]) / (m[hi] - m[lo] || 1)));
  const [a, b] = [leg.coords[lo], leg.coords[hi]];
  return [a[0] + f * (b[0] - a[0]), a[1] + f * (b[1] - a[1])];
}

/** where the car is at clock time t (minutes since midnight): driving a leg, parked at a destination, or at home */
export function carState(car: CarPlan, t: number): CarState {
  for (let i = 0; i < car.legs.length; i++) {
    const leg = car.legs[i];
    const start = leg.min[0], end = leg.min[leg.min.length - 1];
    if (t < start) return { state: 'home', pos: car.home };
    if (t <= end) return { state: 'driving', pos: along(leg, t) };
    const next = car.legs[i + 1];
    if (!leg.to_home && next && t < next.min[0]) return { state: 'parked', pos: leg.dest };
  }
  return { state: 'home', pos: car.home };
}

export function clock(min: number): string {
  const m = Math.round(min) % (24 * 60);
  return `${String(Math.floor(m / 60)).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`;
}

/** a car's day in short lines: "07:12 to work (Christiaan David School), parked 07:20–16:40, home 16:52" */
export function dayLines(car: CarPlan): string[] {
  const out: string[] = [];
  for (let i = 0; i + 1 < car.legs.length; i += 2) {
    const go = car.legs[i], back = car.legs[i + 1];
    const arrive = go.min[go.min.length - 1], leave = back.min[0], home = back.min[back.min.length - 1];
    out.push(`${clock(go.min[0])} to ${go.label}${go.name ? ` (${go.name})` : ''}, parked ${clock(arrive)}–${clock(leave)}, home ${clock(home)}`);
  }
  return out.length ? out : ['stays home all day'];
}
