/**
 * Moving vehicle dots. Each road gets as many dots as vehicles are on it at the chosen hour:
 *   vehicles on a road = vehicles per hour x travel time over the road
 *   vehicles per hour  = vehicles per day x share of the day's car trips that start in that hour
 * One dot stands for `perDot` road users so the map stays fast.
 *
 * Road users: cars, mopeds and people on foot or bike. They share the road: slow users lower the car speed on a road
 * (mixed traffic), and a car that comes within `CONFLICT_KM` of a slow user counts as a close encounter.
 * Speeds, the walking share and the slow-down rule are guesses until we have counts.
 */
export type Kind = 'car' | 'moped' | 'walk';
export const CONFLICT_KM = 0.015;
/** how much the roads of each class attract mopeds and people on foot, relative to cars */
const SLOW_USERS_WEIGHT: Record<string, number> = { motorway: 0, trunk: 0.3, primary: 0.6, secondary: 1, tertiary: 1.5, unclassified: 1.5, residential: 2, service: 2, track: 1.5, living_street: 3 };
const KIND_KMH: Record<Kind, number> = { car: Infinity, moped: 30, walk: 6 };
export interface TrafficRoad {
  id: number;
  cls: string;
  dailyVehicles: number;
  /** mopeds per day from the traffic model (part of dailyVehicles); when missing, mix.moped is used */
  dailyMopeds?: number;
  congestion: string;
  coords: [number, number][];
}

export interface Vehicle {
  road: number;      // index in roads
  s0: number;        // start position along the road, km
  dir: 1 | -1;
  kind: Kind;
}

/** road users per car trip in this hour (mopeds from the simulation; walking/cycling is a guess) */
export interface Mix { moped: number; walk: number; }

const BASE_KMH: Record<string, number> = { motorway: 80, trunk: 70, primary: 60, secondary: 45, tertiary: 35, unclassified: 30, residential: 25, service: 20, track: 20, living_street: 15 };
const CONGESTION_FACTOR: Record<string, number> = { free: 1, 'near capacity': 0.7, busy: 0.5, 'over capacity': 0.3 };
const KM_PER_DEG_LAT = 111.32;

export function speedKmh(cls: string, congestion: string): number {
  const base = BASE_KMH[cls.replace('_link', '')] ?? 35;
  return base * (CONGESTION_FACTOR[congestion] ?? 1);
}

/** cumulative length in km at each vertex (equirectangular, fine at Suriname's latitude) */
export function cumulativeKm(coords: [number, number][]): number[] {
  const out = [0];
  for (let i = 1; i < coords.length; i++) {
    const [x0, y0] = coords[i - 1], [x1, y1] = coords[i];
    const kx = KM_PER_DEG_LAT * Math.cos(((y0 + y1) / 2) * (Math.PI / 180));
    out.push(out[i - 1] + Math.hypot((x1 - x0) * kx, (y1 - y0) * KM_PER_DEG_LAT));
  }
  return out;
}

/** point at distance s (km) along a line */
export function pointAlong(coords: [number, number][], cum: number[], s: number): [number, number] {
  const L = cum[cum.length - 1];
  if (L <= 0) return coords[0];
  s = Math.min(Math.max(s, 0), L);
  let lo = 0, hi = cum.length - 1;
  while (hi - lo > 1) {
    const mid = (lo + hi) >> 1;
    if (cum[mid] <= s) lo = mid; else hi = mid;
  }
  const seg = cum[hi] - cum[lo] || 1;
  const t = (s - cum[lo]) / seg;
  return [coords[lo][0] + t * (coords[hi][0] - coords[lo][0]), coords[lo][1] + t * (coords[hi][1] - coords[lo][1])];
}

/** small deterministic random generator so dots stay put when nothing changes */
export function rng(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export class Traffic {
  readonly cum: number[][];
  readonly lengthKm: number[];
  readonly freeSpeed: number[];
  /** [minLon, minLat, maxLon, maxLat] per road */
  readonly bbox: [number, number, number, number][];
  /** times per hour a car passes or meets a moped, cyclist or pedestrian, whole country (road-safety exposure) */
  passingsPerHour = 0;
  /** car speed per road after slowing for mopeds and people on foot */
  speed: number[];
  vehicles: Vehicle[] = [];
  perDot = 1;
  /** road users at this moment, by kind (before dividing by perDot) */
  onRoad: Record<Kind, number> = { car: 0, moped: 0, walk: 0 };
  /** average car speed over all car-km, km/h, free and with mixed traffic */
  carSpeedFree = 0;
  carSpeedMixed = 0;

  constructor(readonly roads: TrafficRoad[]) {
    this.cum = roads.map((r) => cumulativeKm(r.coords));
    this.lengthKm = this.cum.map((c) => c[c.length - 1]);
    this.freeSpeed = roads.map((r) => speedKmh(r.cls, r.congestion));
    this.speed = [...this.freeSpeed];
    this.bbox = roads.map((r) => {
      const xs = r.coords.map((c) => c[0]), ys = r.coords.map((c) => c[1]);
      return [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
    });
  }

  /** indexes of roads that touch a [w, s, e, n] box */
  inBox([w, s, e, n]: [number, number, number, number]): Set<number> {
    const out = new Set<number>();
    this.bbox.forEach((b, i) => { if (b[2] >= w && b[0] <= e && b[3] >= s && b[1] <= n) out.add(i); });
    return out;
  }

  speedOf(v: Vehicle): number {
    return v.kind === 'car' ? this.speed[v.road] : Math.min(KIND_KMH[v.kind], this.freeSpeed[v.road]);
  }

  /**
   * Place dots for an hour; hourShare = share of the day's car trips in that hour (0..1).
   * Totals cover the whole country; dots go only on `visible` roads (all when omitted), so zooming in shows more detail.
   * With carDots false only mopeds and people get dots (cars then come from trips that start at homes).
   */
  place(hourShare: number, maxDots = 4000, seed = 1, mix: Mix = { moped: 0, walk: 0 }, visible?: Set<number>, carDots = true): void {
    const n = this.roads.length;
    // cars per hour (motor vehicles other than mopeds when the model gives mopeds per road)
    const carFlow = this.roads.map((r) => Math.max(0, r.dailyVehicles - (r.dailyMopeds ?? 0)) * hourShare);
    const mopedFlow = this.roads.map((r) => (r.dailyMopeds ?? 0) * hourShare);
    const w = this.roads.map((r) => SLOW_USERS_WEIGHT[r.cls.replace('_link', '')] ?? 1);
    const wMean = carFlow.reduce((a, f, i) => a + f * w[i], 0) / (carFlow.reduce((a, f) => a + f, 0) || 1) || 1;
    const expected: Record<Kind, number[]> = { car: [], moped: [], walk: [] };
    this.onRoad = { car: 0, moped: 0, walk: 0 };
    let carKm = 0, carHFree = 0, carHMixed = 0, visibleTotal = 0;
    this.passingsPerHour = 0;
    for (let i = 0; i < n; i++) {
      const L = this.lengthKm[i];
      const slowShare = w[i] / wMean;
      const mopedsPerHour = this.roads[i].dailyMopeds !== undefined ? mopedFlow[i] : carFlow[i] * mix.moped * slowShare;
      const mopeds = (mopedsPerHour * L) / Math.min(KIND_KMH.moped, this.freeSpeed[i]);
      const walkers = (carFlow[i] * mix.walk * slowShare * L) / Math.min(KIND_KMH.walk, this.freeSpeed[i]);
      // mixed traffic: every slow road user per km takes 0.5% off the car speed, never below half
      const slowPerKm = L > 0 ? (mopeds + walkers) / L : 0;
      this.speed[i] = this.freeSpeed[i] * Math.max(0.5, 1 / (1 + 0.005 * slowPerKm));
      const cars = (carFlow[i] * L) / this.speed[i];
      // every slow road user on the road is passed or met by every car that drives the road while they are on it
      this.passingsPerHour += (mopeds + walkers) * carFlow[i];
      if (!visible || visible.has(i)) visibleTotal += (carDots ? cars : 0) + mopeds + walkers;
      expected.car.push(cars); expected.moped.push(mopeds); expected.walk.push(walkers);
      this.onRoad.car += cars; this.onRoad.moped += mopeds; this.onRoad.walk += walkers;
      carKm += carFlow[i] * L; carHFree += (carFlow[i] * L) / this.freeSpeed[i]; carHMixed += cars;
    }
    this.carSpeedFree = carHFree > 0 ? carKm / carHFree : 0;
    this.carSpeedMixed = carHMixed > 0 ? carKm / carHMixed : 0;
    this.perDot = Math.max(1, Math.ceil(visibleTotal / maxDots));
    const rand = rng(seed);
    const vs: Vehicle[] = [];
    // carDots = false: cars come from the trips-from-home layer instead; only mopeds and people get dots here
    for (const kind of (carDots ? ['car', 'moped', 'walk'] : ['moped', 'walk']) as Kind[]) {
      expected[kind].forEach((e, i) => {
        if (visible && !visible.has(i)) return;
        const x = e / this.perDot;
        const k = Math.floor(x) + (rand() < x - Math.floor(x) ? 1 : 0);
        for (let j = 0; j < k; j++) vs.push({ road: i, s0: rand() * this.lengthKm[i], dir: rand() < 0.5 ? 1 : -1, kind });
      });
    }
    this.vehicles = vs;
  }

  /** position along its road (km) of every dot after `hours` of simulated time */
  along(hours: number): number[] {
    return this.vehicles.map((v) => {
      const L = this.lengthKm[v.road];
      if (L <= 0) return 0;
      const s = (v.s0 + v.dir * this.speedOf(v) * hours) % L;
      return s < 0 ? s + L : s;
    });
  }

  /** dot positions after `hours` of (simulated) time */
  positions(hours: number, along = this.along(hours)): [number, number][] {
    return this.vehicles.map((v, i) => pointAlong(this.roads[v.road].coords, this.cum[v.road], along[i]));
  }

  /** indexes of cars that are within CONFLICT_KM of a moped or person on foot on the same road */
  conflicts(along: number[]): number[] {
    const byRoad = new Map<number, number[]>();
    this.vehicles.forEach((v, i) => {
      const list = byRoad.get(v.road);
      if (list) list.push(i); else byRoad.set(v.road, [i]);
    });
    const hits: number[] = [];
    for (const ids of byRoad.values()) {
      if (ids.length < 2) continue;
      ids.sort((a, b) => along[a] - along[b]);
      for (let a = 0; a < ids.length; a++) {
        if (this.vehicles[ids[a]].kind !== 'car') continue;
        for (const d of [-1, 1]) {
          for (let b = a + d; b >= 0 && b < ids.length && Math.abs(along[ids[b]] - along[ids[a]]) <= CONFLICT_KM; b += d) {
            if (this.vehicles[ids[b]].kind !== 'car') { hits.push(ids[a]); d === -1 ? (b = -2) : (b = ids.length); break; }
          }
          if (hits.at(-1) === ids[a]) break;
        }
      }
    }
    return hits;
  }
}

/** share of the day's car trips that start in each hour */
export function hourShares(carTripsByHour: number[]): number[] {
  const total = carTripsByHour.reduce((a, b) => a + b, 0);
  return carTripsByHour.map((c) => (total > 0 ? c / total : 1 / 24));
}
