import { TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ApplicationRef } from '@angular/core';
import { Store } from './store';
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

  it('keeps the year index within the periods of the run', async () => {
    await loadScenarios();
    store.periodIndex.set(5);
    http.expectOne('/api/runs/8/periods').flush(['Baseline', '2027']);
    await flush();
    expect(store.periodIndex()).toBe(1);
    store.stepPeriod();
    expect(store.periodIndex()).toBe(0);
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
  it('steps hours through the months, then the next year; loops a day; steps months', () => {
    TestBed.configureTestingModule({ providers: [provideHttpClient(), provideHttpClientTesting()] });
    const s = TestBed.inject(Store);
    let years = 0;
    s.stepPeriod = () => { years++; };
    Object.defineProperty(s, 'hasHourly', { value: () => true });
    s.zoom.set('year');
    s.month.set(12);
    s.hour.set(23);
    s.tick();
    expect([s.month(), s.hour(), years]).toEqual([1, 0, 1]);   // 31 Dec 23:00 -> Jan 0:00 of the next year
    s.zoom.set('day');
    s.hour.set(23);
    s.tick();
    expect([s.month(), s.hour(), years]).toEqual([1, 0, 1]);   // the day loops
    s.zoom.set('years');
    s.tick();
    expect([s.month(), s.hour(), years]).toEqual([2, 0, 1]);   // month by month, same hour
  });
});
