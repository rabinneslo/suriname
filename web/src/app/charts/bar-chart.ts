import { ChangeDetectionStrategy, Component, ElementRef, effect, input, viewChild } from '@angular/core';
import * as d3 from 'd3';

export interface Bar { label: string; value: number; }

/** Horizontal bars, sorted by value (D3). */
@Component({
  selector: 'app-bar-chart',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `<svg #svg class="chart" role="img" [attr.aria-label]="title()"></svg>`,
})
export class BarChart {
  readonly data = input<Bar[]>([]);
  readonly title = input('');
  readonly color = input('#2563eb');
  private readonly svg = viewChild.required<ElementRef<SVGSVGElement>>('svg');

  constructor() {
    effect(() => this.draw(this.data()));
  }

  private draw(data: Bar[]): void {
    const rows = [...data].sort((a, b) => b.value - a.value);
    const total = d3.sum(rows, (d) => d.value) || 1;
    const W = 340, rowH = 18, left = 150, right = 44, H = Math.max(rowH, rows.length * rowH);
    const svg = d3.select(this.svg().nativeElement).attr('viewBox', `0 0 ${W} ${H}`);
    const x = d3.scaleLinear().domain([0, d3.max(rows, (d) => d.value) || 1]).range([0, W - left - right]);
    const g = svg.selectAll<SVGGElement, Bar>('g.bar').data(rows, (d) => d.label)
      .join((enter) => {
        const e = enter.append('g').attr('class', 'bar');
        e.append('text').attr('class', 'lbl').attr('x', left - 6).attr('y', rowH / 2).attr('dy', '0.35em').attr('text-anchor', 'end');
        e.append('rect').attr('x', left).attr('y', 3).attr('height', rowH - 6).attr('rx', 2);
        e.append('text').attr('class', 'val').attr('y', rowH / 2).attr('dy', '0.35em');
        return e;
      });
    g.attr('transform', (_, i) => `translate(0,${i * rowH})`);
    g.select('text.lbl').text((d) => (d.label.length > 26 ? d.label.slice(0, 25) + '…' : d.label)).attr('title', (d) => d.label);
    g.select('rect').attr('fill', this.color()).attr('width', (d) => Math.max(1, x(d.value)));
    g.select('text.val').attr('x', (d) => left + x(d.value) + 4).text((d) => `${((100 * d.value) / total).toFixed(1)}%`);
  }
}
