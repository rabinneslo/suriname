/**
 * The timeline as real time: hours since Thu 1 Jan 2026 00:00 (Suriname has no daylight saving), with public
 * holidays and heavy-rain days on actual dates.
 */
export const START = Date.UTC(2026, 0, 1);
export const HOUR_MS = 3_600_000;
export const DAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
export const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

export interface When { year: number; month: number; day: number; weekday: number; hour: number; iso: string; }

export function when(t: number): When {
  const d = new Date(START + t * HOUR_MS);
  const year = d.getUTCFullYear(), month = d.getUTCMonth() + 1, day = d.getUTCDate();
  return { year, month, day, weekday: d.getUTCDay(), hour: d.getUTCHours(), iso: `${year}-${String(month).padStart(2, '0')}-${String(day).padStart(2, '0')}` };
}

/** hours since the start for a date and hour */
export function hourOf(year: number, month: number, day: number, hour = 0): number {
  return Math.round((Date.UTC(year, month - 1, day, hour) - START) / HOUR_MS);
}

/** first hour of the year after `year` */
export function endOfYear(year: number): number { return hourOf(year + 1, 1, 1); }

function easter(y: number): [number, number] {
  const a = y % 19, b = Math.floor(y / 100), c = y % 100, d = Math.floor(b / 4), e = b % 4, g = Math.floor((8 * b + 13) / 25);
  const h = (19 * a + b - d - g + 15) % 30, j = Math.floor(c / 4), k = c % 4, m = Math.floor((a + 11 * h) / 319);
  const r = (2 * e + 2 * j - k - h + m + 32) % 7, n = Math.floor((h - m + r + 90) / 25), p = (h - m + r + n + 19) % 32;
  return [n, p];
}

/** public holidays on fixed dates and around Easter (the same as the simulation) */
export function holiday(w: When): string | null {
  const fixed: Record<string, string> = {
    '1-1': "New Year's Day", '2-25': 'Day of Liberation and Innovation', '5-1': 'Labour Day', '7-1': 'Keti Koti',
    '8-9': "Indigenous People's Day", '10-10': 'Day of the Maroons', '11-25': 'Independence Day', '12-25': 'Christmas', '12-26': 'Boxing Day',
  };
  const f = fixed[`${w.month}-${w.day}`];
  if (f) return f;
  const [em, ed] = easter(w.year);
  const e = Date.UTC(w.year, em - 1, ed), d = Date.UTC(w.year, w.month - 1, w.day);
  if (d === e - 2 * 86_400_000) return 'Good Friday';
  if (d === e + 86_400_000) return 'Easter Monday';
  return null;
}

/** the simulation's day kinds: weekday, Saturday, Sunday (public holidays count as Sundays) */
export function dayKind(w: When): 'weekday' | 'saturday' | 'sunday' {
  if (w.weekday === 0 || holiday(w)) return 'sunday';
  return w.weekday === 6 ? 'saturday' : 'weekday';
}

/** the traffic model has a weekday and a Sunday */
export function trafficDay(w: When): 'weekday' | 'sunday' { return dayKind(w) === 'sunday' ? 'sunday' : 'weekday'; }

/** days with a downpour that floods low streets, by month (the traffic model's guess; most in May and June) */
export const HEAVY_RAIN_DAYS: Record<number, number> = { 1: 3, 2: 2, 3: 2, 4: 3, 5: 6, 6: 6, 7: 4, 8: 2, 9: 1, 10: 1, 11: 1, 12: 3 };

function hash(n: number): number {
  let x = n | 0;
  x = Math.imul(x ^ (x >>> 16), 0x45d9f3b); x = Math.imul(x ^ (x >>> 16), 0x45d9f3b);
  return ((x ^ (x >>> 16)) >>> 0) / 4294967296;
}

/** whether this date has heavy rain: each month the same number of rain days, spread by a fixed draw */
export function rainy(w: When): boolean {
  const n = new Date(Date.UTC(w.year, w.month, 0)).getUTCDate();
  const order = Array.from({ length: n }, (_, i) => i + 1).sort((a, b) => hash(w.year * 10_000 + w.month * 100 + a) - hash(w.year * 10_000 + w.month * 100 + b));
  return order.slice(0, HEAVY_RAIN_DAYS[w.month]).includes(w.day);
}

/** "Tue 14 Sep 2028 · 19:00" */
export function label(w: When): string {
  return `${DAYS[w.weekday]} ${w.day} ${MONTHS[w.month - 1]} ${w.year} · ${w.hour}:00`;
}

/** the run's period for a year ('Baseline' is 2026) */
export function periodOf(year: number): string { return year === 2026 ? 'Baseline' : String(year); }
export function yearOf(period: string): number { return period === 'Baseline' ? 2026 : Number(period); }

export type Step = 'hour' | 'day' | 'week' | 'month';

/** one step forward in real time (a month: the same day and hour next month, or the month's last day) */
export function stepForward(t: number, step: Step): number {
  if (step === 'hour') return t + 1;
  if (step === 'day') return t + 24;
  if (step === 'week') return t + 24 * 7;
  const w = when(t);
  const y = w.month === 12 ? w.year + 1 : w.year, m = w.month === 12 ? 1 : w.month + 1;
  const last = new Date(Date.UTC(y, m, 0)).getUTCDate();
  return hourOf(y, m, Math.min(w.day, last), w.hour);
}
