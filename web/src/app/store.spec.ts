import { TestBed } from '@angular/core/testing';
import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ApplicationRef } from '@angular/core';
import { Store } from './store';
import { hourOf, when } from './calendar';
import { tableFromArrays, tableToIPC } from 'apache-arrow';

/** a binary (Arrow) traffic answer with no roads */
function trafficBuf(hour: number): ArrayBuffer {
  const t = tableFromArrays({ id: new Int32Array(0), vc: new Float32Array(0), veh: new Float32Array(0), day: new Float32Array(0) });
  t.schema.metadata.set('json', JSON.stringify({ hour, hours: [], top: [], destinations: [] }));
  const b = tableToIPC(t, 'stream');
  return b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength) as ArrayBuffer;
}
import { cacheInterceptor } from './cache';
import { EventsService } from './events.service';
import { Run } from './models';

const run = (over: Partial<Run>): Run => ({
  id: 1, scenario: 'oil_balanced', label: '', hours: 'sample', years: '2027-2035', seed: 1, status: 'done', progress: 1,
  message: null, created_at: '', started_at: null, finished_at: null, ...over,
});

describe('Store', () => {
  let store: Store, http: HttpTestingController, app: ApplicationRef;
  const flush = async () => { app.tick(); await Promise.resolve(); app.tick(); };

  beforeEach(() => {
    TestBed.configureTestingModule({ providers: [provideHttpClient(), provideHttpClientTesting()] });
    store = TestBed.inject(Store);
    http = TestBed.inject(HttpTestingController);
    app = TestBed.inject(ApplicationRef);
  });

  async function loadScenarios(): Promise<void> {
    await flush();
    http.expectOne('/api/scenarios').flush([run({ id: 7, scenario: 'no_oil' }), run({ id: 8 })]);
    http.expectOne('/api/runs').flush([]);
    await flush();
  }

  it('picks the run of the selected scenario and loads its periods', async () => {
    await loadScenarios();
    expect(store.runId()).toBe(8);
    http.expectOne('/api/runs/8/periods').flush(['2027', 'Baseline']);
    await flush();
    expect(store.periods()).toEqual(['Baseline', '2027']);
    expect(store.period()).toBe('Baseline');
    const areas = http.expectOne((r) => r.url === '/api/runs/8/areas' && r.params.get('period') === 'Baseline');
    expect(areas.request.params.get('period')).toBe('Baseline');
  });

  it('keeps the clock within the years of the run', async () => {
    await loadScenarios();
    store.t.set(hourOf(2031, 6, 1, 8));
    http.expectOne('/api/runs/8/periods').flush(['Baseline', '2027']);
    await flush();
    expect(store.when().year).toBe(2027);
    expect(store.period()).toBe('2027');
    expect(store.t()).toBe(store.tEnd());
  });

  it('reloads periods when the selected run reports a new year', async () => {
    await loadScenarios();
    http.expectOne('/api/runs/8/periods').flush(['Baseline']);
    await flush();
    http.match(() => true); // drop data requests
    TestBed.inject(EventsService).handle(JSON.stringify({ run_id: 8, kind: 'period', period: '2027', progress: 0.1 }));
    await flush();
    const reqs = http.match('/api/runs/8/periods');
    expect(reqs.length).toBe(1);
  });

  it('posts a new run', async () => {
    const p = store.startRun('no_oil', 'off', '2027-2028');
    const req = http.expectOne((r) => r.method === 'POST' && r.url === '/api/runs');
    expect(req.request.body).toEqual({ scenario: 'no_oil', hours: 'off', years: '2027-2028' });
    req.flush(run({ id: 9, status: 'queued' }));
    expect((await p).id).toBe(9);
  });
});

describe('Store clock', () => {
  const ps = ['Baseline', '2027', '2028'];
  it('moves forward in real time by the chosen step and starts again after the last year', () => {
    TestBed.configureTestingModule({ providers: [provideHttpClient(), provideHttpClientTesting()] });
    const s = TestBed.inject(Store);
    Object.defineProperty(s, 'hasHourly', { value: () => true });
    Object.defineProperty(s, 'periods', { value: () => ps });
    const at = (t: number) => { const w = when(t); return `${w.iso} ${w.hour}`; };
    s.step.set('hour');
    expect(at(s.nextT(hourOf(2027, 12, 31, 23)))).toBe('2028-01-01 0');
    s.step.set('day');
    expect(at(s.nextT(hourOf(2027, 2, 28, 7)))).toBe('2027-03-01 7');
    s.step.set('month');
    expect(at(s.nextT(hourOf(2027, 1, 31, 7)))).toBe('2027-02-28 7');
    s.step.set('week');
    expect(at(s.nextT(hourOf(2028, 12, 30, 7)))).toBe('2026-01-01 7');   // past the run's last year: back to the start
  });

  it('a tick moves the clock and fetches the step after it ahead of time', async () => {
    TestBed.configureTestingModule({ providers: [provideHttpClient(withInterceptors([cacheInterceptor])), provideHttpClientTesting()] });
    const s = TestBed.inject(Store);
    const http = TestBed.inject(HttpTestingController);
    const app = TestBed.inject(ApplicationRef);
    Object.defineProperty(s, 'hasHourly', { value: () => true });
    Object.defineProperty(s, 'runId', { value: () => 8 });
    Object.defineProperty(s, 'periods', { value: () => ps });
    s.step.set('hour');
    s.t.set(hourOf(2027, 3, 3, 5));
    for (let i = 0; i < 3; i++) {   // answer the resources' own requests
      app.tick();
      http.match(() => true).forEach((r) => r.flush(r.request.url.endsWith('traffic') ? trafficBuf(5) : r.request.url.endsWith('/day') ? { rows: [], source: 'simulated', simulated_date: null } : []));
      await Promise.resolve();
    }
    app.tick();
    s.tick();
    expect(s.hour()).toBe(6);
    const ahead = http.match((r) => r.url === '/api/runs/8/traffic' && r.params.get('hour') === '7');
    expect(ahead.length).toBe(1);
    ahead[0].flush(trafficBuf(7));
    // the resource asks for hour 7 on the next step and gets the cached answer without a new request
    s.tick();
    app.tick();
    await Promise.resolve();
    expect(http.match((r) => r.url === '/api/runs/8/traffic' && r.params.get('hour') === '7').length).toBe(0);
  });
});
