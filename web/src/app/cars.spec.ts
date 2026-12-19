import { CarPlan, carState, clock, dayLines } from './cars';

const car: CarPlan = {
  hh_id: 7, car: 1, home: [0, 0],
  legs: [
    { purpose: 'work', label: 'work', kind: 'office', name: 'Telesur', dest_id: 3, dest: [1, 0], to_home: false, coords: [[0, 0], [1, 0]], min: [432, 442] },
    { purpose: 'work', label: 'work', kind: 'office', name: 'Telesur', dest_id: 3, dest: [1, 0], to_home: true, coords: [[1, 0], [0, 0]], min: [1000, 1012] },
  ],
};

describe('cars', () => {
  it('is home, driving, parked at work, driving back, home', () => {
    expect(carState(car, 400).state).toBe('home');
    const d = carState(car, 437);
    expect(d.state).toBe('driving');
    expect(d.pos[0]).toBeCloseTo(0.5);
    expect(carState(car, 600)).toEqual({ state: 'parked', pos: [1, 0] });
    expect(carState(car, 1006).state).toBe('driving');
    expect(carState(car, 1100).state).toBe('home');
  });

  it('tells the day in words', () => {
    expect(clock(432)).toBe('07:12');
    expect(dayLines(car)).toEqual(['07:12 to work (Telesur), parked 07:22–16:40, home 16:52']);
    expect(dayLines({ ...car, legs: [] })).toEqual(['stays home all day']);
  });
});
