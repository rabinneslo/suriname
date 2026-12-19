import { ChangeDetectionStrategy, Component, ElementRef, effect, input, viewChild } from '@angular/core';
import * as d3 from 'd3';
import { IncomeBin } from '../models';

/** Income per person histogram: all households, with the poor part on top in red. */
@Component({
  selector: 'app-histogram',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `<svg #svg class="chart" role="img" aria-label="Income per person histogram"></svg>`,
})
export class Histogram {
  readonly bins = input<IncomeBin[]>([]);
  private readonly svg = viewChild.required<ElementRef<SVGSVGElement>>('svg');

  constructor() {
    effect(() => this.draw(this.bins()));
  }

  private draw(bins: IncomeBin[]): void {
    const W = 320, H = 150, m = { t: 8, r: 8, b: 24, l: 40 };
    const svg = d3.select(this.svg().nativeElement).attr('viewBox', `0 0 ${W} ${H}`);
    svg.selectAll('*').remove();
    if (!bins.length) return;
    const x = d3.scaleBand<number>().domain(bins.map((b) => b.bin_from)).range([m.l, W - m.r]).padding(0.08);
    const y = d3.scaleLinear().domain([0, d3.max(bins, (b) => b.households) || 1]).nice().range([H - m.b, m.t]);
    const g = svg.append('g');
    g.selectAll('rect.all').data(bins).join('rect').attr('class', 'all')
      .attr('x', (b) => x(b.bin_from)!).attr('width', x.bandwidth())
      .attr('y', (b) => y(b.households)).attr('height', (b) => y(0) - y(b.households)).attr('fill', '#cbd5e1');
    g.selectAll('rect.poor').data(bins).join('rect').attr('class', 'poor')
      .attr('x', (b) => x(b.bin_from)!).attr('width', x.bandwidth())
      .attr('y', (b) => y(b.poor_households)).attr('height', (b) => y(0) - y(b.poor_households)).attr('fill', '#dc2626');
    const every = Math.ceil(bins.length / 6);
    svg.append('g').attr('transform', `translate(0,${H - m.b})`)
      .call(d3.axisBottom(x).tickValues(bins.filter((_, i) => i % every === 0).map((b) => b.bin_from)).tickFormat((v) => d3.format('~s')(v as number)));
    svg.append('g').attr('transform', `translate(${m.l},0)`).call(d3.axisLeft(y).ticks(4, '~s'));
  }
}
