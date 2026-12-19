import { TestBed } from '@angular/core/testing';
import { HttpClient, provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { firstValueFrom } from 'rxjs';
import { CACHE_SIZE, ResponseCache, cacheInterceptor } from './cache';

describe('ResponseCache', () => {
  let http: HttpClient, ctl: HttpTestingController, cache: ResponseCache;
  beforeEach(() => {
    TestBed.configureTestingModule({ providers: [provideHttpClient(withInterceptors([cacheInterceptor])), provideHttpClientTesting()] });
    http = TestBed.inject(HttpClient);
    ctl = TestBed.inject(HttpTestingController);
    cache = TestBed.inject(ResponseCache);
  });

  it('answers a repeated request for a run result from memory', async () => {
    const a = firstValueFrom(http.get('/api/runs/3/traffic', { params: { period: '2027', hour: 8 } }));
    ctl.expectOne('/api/runs/3/traffic?period=2027&hour=8').flush({ jam_km: 4 });
    expect(await a).toEqual({ jam_km: 4 });
    const b = await firstValueFrom(http.get('/api/runs/3/traffic', { params: { period: '2027', hour: 8 } }));
    expect(b).toEqual({ jam_km: 4 });
    ctl.expectNone('/api/runs/3/traffic?period=2027&hour=8');
  });

  it('shares one request between two who ask at the same time', async () => {
    const a = firstValueFrom(http.get('/api/runs/3/areas', { params: { period: '2027' } }));
    const b = firstValueFrom(http.get('/api/runs/3/areas', { params: { period: '2027' } }));
    ctl.expectOne('/api/runs/3/areas?period=2027').flush([1]);
    expect([await a, await b]).toEqual([[1], [1]]);
  });

  it('leaves other requests alone', () => {
    http.get('/api/runs').subscribe();
    http.get('/api/runs').subscribe();
    expect(ctl.match('/api/runs').length).toBe(2);
    http.get('/api/runs/3/periods').subscribe();
    http.get('/api/runs/3/periods').subscribe();
    expect(ctl.match('/api/runs/3/periods').length).toBe(2);
  });

  it('forgets a run when it writes new results, and does not keep errors', async () => {
    http.get('/api/runs/3/hourly').subscribe();
    ctl.expectOne('/api/runs/3/hourly').flush([]);
    cache.dropRun(3);
    http.get('/api/runs/3/hourly').subscribe({ error: () => undefined });
    ctl.expectOne('/api/runs/3/hourly').flush('no', { status: 500, statusText: 'err' });
    expect(cache.has('/api/runs/3/hourly')).toBe(false);
  });

  it('keeps at most CACHE_SIZE answers, dropping the least recently used', () => {
    for (let i = 0; i <= CACHE_SIZE; i++) {
      http.get('/api/runs/1/traffic', { params: { hour: i } }).subscribe();
      ctl.expectOne(`/api/runs/1/traffic?hour=${i}`).flush({});
    }
    expect(cache.size).toBe(CACHE_SIZE);
    expect(cache.has('/api/runs/1/traffic?hour=0')).toBe(false);
  });
});
