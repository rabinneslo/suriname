import { Fleet, Homes, fleetAt } from './gpu-layer';

const homes: Homes = { n: 2, lon: Float32Array.of(0, 10), lat: Float32Array.of(0, 10), cars: Int8Array.of(1, 1), ids: Int32Array.of(1, 2) };
// car 0: home -> (2,0) 07:00-07:10, parked until 16:00, home 16:10; car 1 stays home
const fleet: Fleet = {
  cars: 2, car: Int32Array.of(0, 1), hh: Int32Array.of(0, 1), destLon: Float32Array.of(2, 10), destLat: Float32Array.of(0, 10),
  dep: Uint16Array.of(420, 65535), arr: Uint16Array.of(430, 65535), leave: Uint16Array.of(960, 65535), back: Uint16Array.of(970, 65535),
};

describe('every car at once', () => {
  it('is home, driving, parked or driving back', () => {
    expect(fleetAt(fleet, homes, 400)).toMatchObject({ driving: 0, parked: 0, home: 2 });
    const d = fleetAt(fleet, homes, 425);
    expect(d.driving).toBe(1);
    expect(d.positions[0]).toBeCloseTo(1);
    const p = fleetAt(fleet, homes, 600);
    expect(p.parked).toBe(1);
    expect([p.positions[0], p.positions[2]]).toEqual([2, 10]);
    expect(fleetAt(fleet, homes, 1000).home).toBe(2);
  });
});
