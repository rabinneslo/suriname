import { ChangeDetectionStrategy, Component, ElementRef, effect, input, untracked, viewChild } from '@angular/core';
import * as d3 from 'd3';

export interface Series { name: string; color: string; points: { x: string; y: number }[]; }

/** Lines over ordered categories (years or hours) with a marker for the current one (D3). */
@Component({
  selector: 'app-line-chart',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `<svg #svg class="chart" role="img" [attr.aria-label]="title()"></svg>`,
})
export class LineChart {
  readonly series = input<Series[]>([]);
  readonly xs = input<string[]>([]);
  readonly marker = input<string | null>(null);
  readonly title = input('');
  readonly yFormat = input<(v: number) => string>((v) => (Math.abs(v) < 10 ? d3.format('.2~f')(v) : d3.format('~s')(v)));
  private readonly svg = viewChild.required<ElementRef<SVGSVGElement>>('svg');

  /** the x scale and plot height of the last drawing, so a moving marker does not redraw the lines */
  private x?: d3.ScalePoint<string>;

  constructor() {
    effect(() => this.draw(this.series(), this.xs()));
    effect(() => this.moveMarker(this.marker(), this.series(), this.xs()));
  }

  /** the dashed line at the current year or hour; it moves every step of the clock, the lines mostly do not */
  private moveMarker(marker: string | null, ..._redrawn: unknown[]): void {
    const svg = d3.select(this.svg().nativeElement);
    const at = marker !== null && this.x ? this.x(marker) : undefined;
    svg.select('line.marker').attr('display', at === undefined ? 'none' : null).attr('x1', at ?? 0).attr('x2', at ?? 0);
  }

  private draw(series: Series[], xs: string[]): void {
    const W = 320, H = 150, m = { t: 10, r: 10, b: 22, l: 44 };
    const svg = d3.select(this.svg().nativeElement).attr('viewBox', `0 0 ${W} ${H}`);
    svg.selectAll('*').remove();
    const all = series.flatMap((s) => s.points.map((p) => p.y)).filter(Number.isFinite);
    this.x = undefined;
    if (!xs.length || !all.length) return;
    const x = (this.x = d3.scalePoint<string>().domain(xs).range([m.l, W - m.r]));
    const [lo, hi] = d3.extent(all) as [number, number];
    const pad = (hi - lo) * 0.1 || Math.abs(hi) * 0.1 || 1;
    const y = d3.scaleLinear().domain([Math.max(0, lo - pad), hi + pad]).nice().range([H - m.b, m.t]);
    svg.append('line').attr('class', 'marker').attr('y1', m.t).attr('y2', H - m.b).attr('stroke', '#111827').attr('stroke-dasharray', '3 3');
    this.moveMarker(untracked(this.marker));
    const line = d3.line<{ x: string; y: number }>().defined((p) => Number.isFinite(p.y) && x(p.x) !== undefined).x((p) => x(p.x)!).y((p) => y(p.y));
    svg.selectAll('path.series').data(series).join('path').attr('class', 'series')
      .attr('fill', 'none').attr('stroke', (s) => s.color).attr('stroke-width', 2).attr('d', (s) => line(s.points));
    const every = Math.ceil(xs.length / 8);
    svg.append('g').attr('transform', `translate(0,${H - m.b})`).call(d3.axisBottom(x).tickValues(xs.filter((_, i) => i % every === 0)));
    svg.append('g').attr('transform', `translate(${m.l},0)`).call(d3.axisLeft(y).ticks(4).tickFormat((v) => this.yFormat()(v as number)));
  }
}
