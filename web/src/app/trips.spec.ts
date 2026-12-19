import { nearOthers, tripPosition, Trip } from './trips';

const trip = (over: Partial<Trip> = {}): Trip => ({
  hh_id: 1, to_home: false, purpose: 'work', depart_min: 10, coords: [[0, 0], [1, 0], [1, 1]], min: [0, 10, 20], ...over,
});

describe('trips', () => {
  it('is not on the road before leaving or after arriving', () => {
    expect(tripPosition(trip(), 5)).toBeNull();
    expect(tripPosition(trip(), 31)).toBeNull();
  });

  it('moves along the route by time', () => {
    expect(tripPosition(trip(), 10)).toEqual([0, 0]);
    expect(tripPosition(trip(), 15)).toEqual([0.5, 0]);
    expect(tripPosition(trip(), 25)).toEqual([1, 0.5]);
  });

  it('carries a late trip on into the next loop of the hour', () => {
    const late = trip({ depart_min: 55 });
    expect(tripPosition(late, 0)).toEqual([0.5, 0]); // 5 minutes after leaving at :55
  });

  it('finds cars within 15 m of a moped or person', () => {
    const m = 0.01 / 111.32; // 10 m in degrees of latitude
    const cars: [number, number][] = [[-55.2, 5.8], [-55.2, 5.81]];
    const others: [number, number][] = [[-55.2, 5.8 + m]];
    expect(nearOthers(cars, others)).toEqual([0]);
    expect(nearOthers(cars, [])).toEqual([]);
  });
});
