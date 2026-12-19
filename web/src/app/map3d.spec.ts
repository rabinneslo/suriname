import { Buildings, SIZE_CLASSES, buildingClasses, height, incomeColor } from './map3d';

describe('3D map', () => {
  it('raises bigger buildings and flats higher', () => {
    expect(height(100, 'house')).toBe(3.5);
    expect(height(500, 'yes')).toBe(7);
    expect(height(2000, 'yes')).toBe(10.5);
    expect(height(300, 'apartments')).toBe(14);
  });

  it('sorts buildings into footprint classes', () => {
    const b: Buildings = { n: 3, lon: Float32Array.of(1, 2, 3), lat: Float32Array.of(1, 2, 3), area: Float32Array.of(80, 500, 5000), kind: Int16Array.of(0, 0, 1), kinds: ['house', 'yes'] };
    const cls = buildingClasses(b);
    expect(cls.length).toBe(SIZE_CLASSES.length);
    expect(cls.map((c) => c.n)).toEqual([1, 0, 1, 1]);
    expect(cls[3].elev[0]).toBe(10.5);
  });

  it('colours income from red to green', () => {
    expect(incomeColor(1000)[0]).toBeGreaterThan(incomeColor(30000)[0]);
  });
});
