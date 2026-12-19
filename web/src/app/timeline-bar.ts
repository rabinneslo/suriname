import { ChangeDetectionStrategy, Component, computed, inject } from '@angular/core';
import { Store } from './store';
import { periodLabel } from './metrics';
import { MONTHS, Step, hourOf, holiday, label, rainy, when, yearOf } from './calendar';

export { MONTHS };

/**
 * Every control of time in one bar under the map, like a video player: one timeline in real time, from
 * 1 Jan of the run's first year 00:00 to 31 Dec of its last year 23:00; play moves forward by the chosen step.
 */
@Component({
  selector: 'app-timeline-bar',
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './timeline-bar.html',
  styleUrl: './timeline-bar.css',
})
export class TimelineBar {
  protected readonly store = inject(Store);
  protected readonly periodLabel = periodLabel;
  protected readonly steps: { key: Step; label: string }[] = [
    { key: 'hour', label: 'Hour' }, { key: 'day', label: 'Day' }, { key: 'week', label: 'Week' }, { key: 'month', label: 'Month' },
  ];
  protected readonly hours = Array.from({ length: 24 }, (_, i) => i);

  /** the timeline: every hour of the run's years, with a tick per year */
  protected readonly tl = computed(() => {
    const a = this.store.tStart(), b = this.store.tEnd();
    const ticks = this.store.periods().map((p, i) => (i % 2 === 0 ? periodLabel(p) : '·'));
    return { min: a, max: b, value: this.store.t(), ticks };
  });

  protected readonly timeLabel = computed(() => (this.store.hasHourly() ? label(this.store.when()) : periodLabel(this.store.period())));

  /** a public holiday, heavy rain, and whether the results are this very day or a day like it */
  protected readonly dayNote = computed(() => {
    const w = this.store.when();
    const notes: string[] = [];
    const h = holiday(w);
    if (h) notes.push(h);
    if (this.store.weather() === 'rain') notes.push(this.store.weatherChoice() === 'auto' ? '🌧 heavy rain today' : '🌧 heavy rain (scenario)');
    else if (this.store.weatherChoice() === 'auto' && rainy(w)) notes.push('🌧');
    const src = this.store.daySource();
    if (src && src.source !== 'simulated') {
      const d = src.simulated_date ? when(hourOf(+src.simulated_date.slice(0, 4), +src.simulated_date.slice(5, 7), +src.simulated_date.slice(8, 10))) : null;
      notes.push(d ? `people as on ${d.day} ${MONTHS[d.month - 1]} (a simulated day like it)` : 'people as on an average day of the month');
    }
    return notes.join(' · ');
  });

  /** the hourly results are still on their way: do not say the run has none */
  protected readonly yearlyOnly = computed(() => !this.store.hasHourly() && !this.store.hourly.isLoading() && this.store.periods().length > 0);

  protected readonly playHint = computed(() => {
    if (!this.store.hasHourly()) return 'Play steps through the years.';
    const s = this.steps.find((x) => x.key === this.store.step())!.label.toLowerCase();
    return `Play moves forward one ${s} at a time, through all years in order.`;
  });

  protected slide(v: number): void { this.store.t.set(v); }

  /** one step back or forward */
  protected nudge(dir: 1 | -1): void {
    const t = this.store.t();
    if (dir === 1) { this.store.t.set(Math.min(this.store.tEnd(), this.store.nextT(t))); return; }
    const back: Record<Step, number> = { hour: 1, day: 24, week: 168, month: 24 * 30 };
    this.store.t.set(Math.max(this.store.tStart(), t - back[this.store.step()]));
  }

  /** jump to a date (keeps the hour) or an hour (keeps the date) */
  protected pickDate(iso: string): void {
    if (!/^\d{4}-\d\d-\d\d$/.test(iso)) return;
    const t = hourOf(+iso.slice(0, 4), +iso.slice(5, 7), +iso.slice(8, 10), this.store.hour());
    this.store.t.set(Math.min(this.store.tEnd(), Math.max(this.store.tStart(), t)));
  }
  protected pickHour(h: number): void {
    const w = this.store.when();
    this.store.t.set(hourOf(w.year, w.month, w.day, h));
  }
  protected readonly minDate = computed(() => `${yearOf(this.store.periods()[0] ?? 'Baseline')}-01-01`);
  protected readonly maxDate = computed(() => `${yearOf(this.store.periods()[this.store.periods().length - 1] ?? 'Baseline')}-12-31`);

  protected value(e: Event): string { return (e.target as HTMLInputElement).value; }
}
