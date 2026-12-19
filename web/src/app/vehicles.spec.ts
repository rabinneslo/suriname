import { Traffic, cumulativeKm, hourShares, pointAlong, speedKmh, TrafficRoad } from './vehicles';

// a 10 km straight east-west road at the equator-ish latitude of Paramaribo
const lon10km = 10 / (111.32 * Math.cos((5.8 * Math.PI) / 180));
const road = (over: Partial<TrafficRoad> = {}): TrafficRoad => ({
  id: 1, cls: 'primary', dailyVehicles: 24000, congestion: 'free', coords: [[-55.2, 5.8], [-55.2 + lon10km, 5.8]], ...over,
});

describe('vehicles', () => {
  it('measures road length in km', () => {
    expect(cumulativeKm(road().coords).at(-1)).toBeCloseTo(10, 3);
  });

  it('finds points along a line', () => {
    const c = road().coords, cum = cumulativeKm(c);
    expect(pointAlong(c, cum, 5)[0]).toBeCloseTo(-55.2 + lon10km / 2, 6);
    expect(pointAlong(c, cum, 99)).toEqual(c[1]);
  });

  it('slows traffic on congested roads', () => {
    expect(speedKmh('primary', 'free')).toBe(60);
    expect(speedKmh('primary_link', 'over capacity')).toBeCloseTo(18);
    expect(speedKmh('unknown', 'free')).toBe(35);
  });

  it('puts flow x travel time vehicles on a road', () => {
    // 24,000 a day, 1/24 in this hour -> 1,000 an hour; 10 km at 60 km/h = 1/6 h -> about 167 vehicles
    const t = new Traffic([road()]);
    t.place(1 / 24, 10_000);
    expect(t.onRoad.car).toBeCloseTo(166.7, 0);
    expect(t.perDot).toBe(1);
    expect(Math.abs(t.vehicles.length - 167)).toBeLessThanOrEqual(1);
  });

  it('caps the number of dots and scales what one dot means', () => {
    const t = new Traffic([road({ dailyVehicles: 2_400_000 })]);
    t.place(1 / 24, 1000);
    expect(t.perDot).toBe(17);
    expect(t.vehicles.length).toBeLessThanOrEqual(1001);
  });

  it('moves dots along the road and wraps at the end', () => {
    const t = new Traffic([road()]);
    t.vehicles = [{ road: 0, s0: 9, dir: 1, kind: 'car' }, { road: 0, s0: 1, dir: -1, kind: 'car' }];
    const [a, b] = t.positions(1 / 30); // 2 km at 60 km/h
    expect(a[0]).toBeCloseTo(-55.2 + lon10km * 0.1, 6); // 9 + 2 = 11 -> wraps to 1 km
    expect(b[0]).toBeCloseTo(-55.2 + lon10km * 0.9, 6); // 1 - 2 = -1 -> 9 km
  });

  it('turns car trips per hour into shares of the day', () => {
    expect(hourShares([1, 3])).toEqual([0.25, 0.75]);
    expect(hourShares([0, 0])).toEqual([1 / 24, 1 / 24]);
  });

  it('mopeds and people on foot slow the cars down', () => {
    const free = new Traffic([road({ cls: 'tertiary' })]);
    free.place(1 / 24, 10_000);
    const mixed = new Traffic([road({ cls: 'tertiary' })]);
    mixed.place(1 / 24, 10_000, 1, { moped: 0.5, walk: 0.2 });
    expect(mixed.speed[0]).toBeLessThan(free.speed[0]);
    expect(mixed.speed[0]).toBeGreaterThanOrEqual(free.speed[0] / 2);
    expect(mixed.carSpeedMixed).toBeLessThan(mixed.carSpeedFree);
    expect(mixed.onRoad.walk).toBeGreaterThan(0);
    expect(mixed.vehicles.some((v) => v.kind === 'walk')).toBe(true);
    // a car now spends longer on the road, so there are more cars on it at once
    expect(mixed.onRoad.car).toBeGreaterThan(free.onRoad.car);
  });

  it('finds cars close to a moped or a person on foot on the same road', () => {
    const t = new Traffic([road(), road({ id: 2 })]);
    t.vehicles = [
      { road: 0, s0: 0, dir: 1, kind: 'car' },
      { road: 0, s0: 0, dir: 1, kind: 'walk' },
      { road: 0, s0: 5, dir: 1, kind: 'car' },
      { road: 1, s0: 0, dir: 1, kind: 'car' },
      { road: 1, s0: 0.01, dir: 1, kind: 'car' },
    ];
    expect(t.conflicts([1, 1.01, 5, 0, 0.01])).toEqual([0]);
  });

  it('puts dots only on roads in view, with more detail per dot', () => {
    const far: TrafficRoad = road({ id: 3, coords: [[-54.2, 4.0], [-54.1, 4.0]] });
    const t = new Traffic([road(), far]);
    const view = t.inBox([-55.3, 5.7, -55.0, 5.9]);
    expect([...view]).toEqual([0]);
    t.place(1 / 24, 100, 1, { moped: 0, walk: 0 }, view);
    expect(t.vehicles.every((v) => v.road === 0)).toBe(true);
    expect(t.perDot).toBe(2); // 167 vehicles in view, budget 100
    expect(t.onRoad.car).toBeGreaterThan(300); // totals still cover both roads
  });

  it('counts how often cars pass people on mopeds, bikes or foot', () => {
    const t = new Traffic([road({ cls: 'tertiary', dailyVehicles: 2400 })]);
    t.place(1 / 24, 10_000);
    expect(t.passingsPerHour).toBe(0);
    t.place(1 / 24, 10_000, 1, { moped: 0.5, walk: 0 });
    // 100 cars/h, 50 mopeds/h each 20 minutes on the 10 km road -> about 16.7 mopeds on it, each met by 100 cars/h
    expect(t.passingsPerHour).toBeCloseTo((50 / 3) * 100, 0);
  });

  it('uses the modelled mopeds per road when the road has them', () => {
    const t = new Traffic([road({ cls: 'residential', dailyVehicles: 2400, dailyMopeds: 600 })]);
    t.place(1 / 24, 10_000, 1, { moped: 5, walk: 0 }); // mix.moped is ignored for this road
    // 25 mopeds/h over 10 km at 25 km/h (residential speed, below the 30 km/h moped speed) = 10 mopeds on the road
    expect(t.onRoad.moped).toBeCloseTo(10, 5);
    expect(speedKmh('residential', 'free')).toBe(25);
  });
});
