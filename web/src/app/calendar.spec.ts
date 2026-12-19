import { dayKind, hourOf, holiday, label, rainy, stepForward, when, HEAVY_RAIN_DAYS } from './calendar';

describe('calendar', () => {
  it('counts hours from Thu 1 Jan 2026 00:00', () => {
    expect(label(when(0))).toBe('Thu 1 Jan 2026 · 0:00');
    expect(label(when(hourOf(2028, 9, 14, 19)))).toBe('Thu 14 Sep 2028 · 19:00');
    expect(when(hourOf(2035, 12, 31, 23)).iso).toBe('2035-12-31');
  });

  it('knows public holidays and treats them as Sundays', () => {
    expect(holiday(when(hourOf(2027, 7, 1)))).toBe('Keti Koti');
    expect(holiday(when(hourOf(2027, 3, 26)))).toBe('Good Friday');    // Easter 2027: 28 March
    expect(dayKind(when(hourOf(2027, 11, 25)))).toBe('sunday');       // Independence Day, a Thursday
    expect(dayKind(when(hourOf(2027, 11, 27)))).toBe('saturday');
    expect(dayKind(when(hourOf(2027, 11, 24)))).toBe('weekday');
  });

  it('puts the month\'s heavy-rain days on fixed dates', () => {
    for (const m of [5, 10]) {
      const days = new Date(Date.UTC(2028, m, 0)).getUTCDate();
      const wet = Array.from({ length: days }, (_, i) => rainy(when(hourOf(2028, m, i + 1)))).filter(Boolean).length;
      expect(wet).toBe(HEAVY_RAIN_DAYS[m]);
    }
  });

  it('steps a month to the same day, or the month\'s last day', () => {
    expect(when(stepForward(hourOf(2027, 1, 31, 7), 'month')).iso).toBe('2027-02-28');
    expect(stepForward(hourOf(2027, 5, 3, 7), 'week') - hourOf(2027, 5, 3, 7)).toBe(168);
  });
});
