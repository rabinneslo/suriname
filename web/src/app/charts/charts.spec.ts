import { TestBed } from '@angular/core/testing';
import { BarChart } from './bar-chart';
import { Histogram } from './histogram';
import { LineChart } from './line-chart';

describe('charts', () => {
  it('bar chart draws one bar per sector, largest first, with shares', async () => {
    const f = TestBed.createComponent(BarChart);
    f.componentRef.setInput('data', [{ label: 'Oil', value: 1 }, { label: 'Trade', value: 3 }]);
    await f.whenStable();
    const labels = [...f.nativeElement.querySelectorAll('text.lbl')].map((t: Element) => t.textContent);
    expect(labels).toEqual(['Trade', 'Oil']);
    expect(f.nativeElement.querySelector('text.val').textContent).toBe('75.0%');
  });

  it('histogram stacks poor households inside all households', async () => {
    const f = TestBed.createComponent(Histogram);
    f.componentRef.setInput('bins', [{ bin_from: 0, households: 10, poor_households: 10 }, { bin_from: 1000, households: 20, poor_households: 5 }]);
    await f.whenStable();
    const all = f.nativeElement.querySelectorAll('rect.all');
    const poor = f.nativeElement.querySelectorAll('rect.poor');
    expect(all.length).toBe(2);
    expect(+poor[1].getAttribute('height')).toBeLessThan(+all[1].getAttribute('height'));
    expect(+poor[0].getAttribute('height')).toBeCloseTo(+all[0].getAttribute('height'));
  });

  it('line chart draws a line per series and the current-year marker', async () => {
    const f = TestBed.createComponent(LineChart);
    f.componentRef.setInput('xs', ['2026', '2027', '2028']);
    f.componentRef.setInput('marker', '2027');
    f.componentRef.setInput('series', [
      { name: 'a', color: 'red', points: [{ x: '2026', y: 1 }, { x: '2027', y: 2 }, { x: '2028', y: 3 }] },
      { name: 'b', color: 'blue', points: [{ x: '2026', y: 1 }, { x: '2027', y: 1 }] },
    ]);
    await f.whenStable();
    expect(f.nativeElement.querySelectorAll('path.series').length).toBe(2);
    expect(f.nativeElement.querySelector('line.marker')).not.toBeNull();
  });

  it('line chart moves its marker without drawing the lines again', async () => {
    const f = TestBed.createComponent(LineChart);
    f.componentRef.setInput('xs', ['0', '1', '2']);
    f.componentRef.setInput('marker', '0');
    f.componentRef.setInput('series', [{ name: 'a', color: 'red', points: [{ x: '0', y: 1 }, { x: '1', y: 2 }, { x: '2', y: 3 }] }]);
    await f.whenStable();
    const path = f.nativeElement.querySelector('path.series');
    const x0 = +f.nativeElement.querySelector('line.marker').getAttribute('x1');
    f.componentRef.setInput('marker', '2');
    await f.whenStable();
    expect(f.nativeElement.querySelector('path.series')).toBe(path);   // same element: not redrawn
    expect(+f.nativeElement.querySelector('line.marker').getAttribute('x1')).toBeGreaterThan(x0);
    f.componentRef.setInput('marker', 'none');
    await f.whenStable();
    expect(f.nativeElement.querySelector('line.marker').getAttribute('display')).toBe('none');
  });
});
