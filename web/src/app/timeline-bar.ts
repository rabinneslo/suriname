import { ChangeDetectionStrategy, Component, computed, inject } from '@angular/core';
import { Store } from './store';
import { periodLabel } from './metrics';

export const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/**
 * Every control of time in one bar under the map, like a video player: play, the timeline at its zoom (all years,
 * one year, one day), the hour, weekday or Sunday, and the speed.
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
  protected readonly MONTHS = MONTHS;

  private yearIdx(): number { return Math.max(0, this.store.periods().indexOf(this.store.period())); }

  /** the one timeline: its range and position at the chosen zoom */
  protected readonly tl = computed(() => {
    const ps = this.store.periods(), n = Math.max(1, ps.length), y = this.yearIdx(), m = this.store.month() - 1, h = this.store.hour();
    if (this.store.zoom() === 'year') {
      return { max: 12 * 24 - 1, value: m * 24 + h, ticks: MONTHS.map((x, i) => (i % 2 === 0 ? x : '·')), aria: 'Month and hour of the year' };
    }
    if (this.store.zoom() === 'day') {
      return { max: 23, value: h, ticks: ['0:00', '6:00', '12:00', '18:00', '23:00'], aria: 'Hour of the day' };
    }
    return { max: n * 12 - 1, value: y * 12 + m, ticks: ps.map((p, i) => (i % 2 === 0 ? periodLabel(p) : '·')), aria: 'Year and month' };
  });

  protected slide(v: number): void {
    const z = this.store.zoom();
    if (z === 'years') {
      this.store.periodIndex.set(Math.floor(v / 12));
      this.store.month.set((v % 12) + 1);
    } else if (z === 'year') {
      this.store.month.set(Math.floor(v / 24) + 1);
      this.store.hour.set(v % 24);
    } else this.store.hour.set(v);
  }

  protected readonly timeLabel = computed(() =>
    this.store.hasHourly() ? `${MONTHS[this.store.month() - 1]} ${periodLabel(this.store.period())} · ${this.store.hour()}:00` : periodLabel(this.store.period()));

  /** the hourly results are still on their way: do not say the run has none */
  protected readonly yearlyOnly = computed(() => !this.store.hasHourly() && !this.store.hourly.isLoading() && this.store.periods().length > 0);

  protected readonly playHint = computed(() => {
    if (!this.store.hasHourly()) return 'Play steps through the years.';
    const z = this.store.zoom();
    return z === 'years' ? `Play steps month by month through all years, at ${this.store.hour()}:00 (traffic: the year's average day).`
      : z === 'year' ? 'Play steps hour by hour through every month, then the next year.'
      : `Play loops the 24 hours of ${MONTHS[this.store.month() - 1]} ${periodLabel(this.store.period())}.`;
  });

  protected value(e: Event): string { return (e.target as HTMLInputElement).value; }
}
