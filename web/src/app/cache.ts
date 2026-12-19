import { Injectable, inject } from '@angular/core';
import { HttpEvent, HttpHandlerFn, HttpInterceptorFn, HttpRequest, HttpResponse } from '@angular/common/http';
import { EMPTY, Observable, filter, of, shareReplay, tap } from 'rxjs';

/**
 * Results of a run for one year, month, day type and hour do not change once written, so the app keeps the last
 * answers in memory. Playing a day round and round, or stepping back on the timeline, then needs no new request,
 * and the clock can fetch the next step while the current one shows (see Store.prefetch).
 * Live events of a run drop that run's answers (a run in progress writes new hours).
 */
const CACHED = /^\/api\/runs\/(\d+)\/(areas|hourly|day|traffic|sectors|income-bins|gold|national|trips|cars|fuel)$/;
/** answers are 2-450 kB (an hour's road loads and car routes are the biggest); stepping hour by hour asks about three
 * per hour, so this keeps about three days: some tens of MB */
export const CACHE_SIZE = 256;

@Injectable({ providedIn: 'root' })
export class ResponseCache {
  /** an answer, or the request on its way (shared by everyone who asks for it) */
  private readonly entries = new Map<string, { value?: HttpResponse<unknown>; pending: Observable<HttpEvent<unknown>> }>();

  /** run id of a cacheable GET, or null */
  static runOf(req: HttpRequest<unknown>): number | null {
    if (req.method !== 'GET') return null;
    const m = CACHED.exec(req.url);
    return m ? Number(m[1]) : null;
  }

  handle(req: HttpRequest<unknown>, next: HttpHandlerFn): Observable<HttpEvent<unknown>> {
    const key = req.urlWithParams;
    const hit = this.entries.get(key);
    if (hit) {
      // most recently used last, so the oldest is dropped first
      this.entries.delete(key);
      this.entries.set(key, hit);
      return hit.value ? of(hit.value) : hit.pending;
    }
    // one request for everyone who asks (the clock's prefetch and the resource). It runs to the end even when nobody
    // listens any more (the clock moved on while the server was still computing), so the answer is there next time.
    const entry: { value?: HttpResponse<unknown>; pending: Observable<HttpEvent<unknown>> } = { pending: EMPTY };
    entry.pending = next(req).pipe(
      filter((e): e is HttpResponse<unknown> => e instanceof HttpResponse),
      tap({ next: (e) => { entry.value = e; }, error: () => this.entries.delete(key) }),
      shareReplay({ bufferSize: 1, refCount: false }),
    );
    this.entries.set(key, entry);
    while (this.entries.size > CACHE_SIZE) this.entries.delete(this.entries.keys().next().value!);
    return entry.pending;
  }

  has(urlWithParams: string): boolean { return this.entries.has(urlWithParams); }

  get size(): number { return this.entries.size; }

  /** forget the answers of one run (it wrote new results) */
  dropRun(runId: number): void {
    const prefix = `/api/runs/${runId}/`;
    for (const k of [...this.entries.keys()]) if (k.startsWith(prefix)) this.entries.delete(k);
  }
}

export const cacheInterceptor: HttpInterceptorFn = (req, next) =>
  ResponseCache.runOf(req) === null ? next(req) : inject(ResponseCache).handle(req, next);
