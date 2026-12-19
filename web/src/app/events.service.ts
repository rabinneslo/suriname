import { Injectable, OnDestroy, signal } from '@angular/core';
import { SimEvent } from './models';

/** Live simulation events from the server (Server-Sent Events, fed by Postgres LISTEN/NOTIFY). */
@Injectable({ providedIn: 'root' })
export class EventsService implements OnDestroy {
  readonly last = signal<SimEvent | null>(null);
  readonly connected = signal(false);
  private source?: EventSource;
  private readonly listeners = new Set<(e: SimEvent) => void>();

  connect(url = '/api/events'): void {
    if (this.source || typeof EventSource === 'undefined') return;
    this.source = new EventSource(url);
    this.source.onopen = () => this.connected.set(true);
    this.source.onerror = () => this.connected.set(false); // EventSource reconnects by itself
    this.source.addEventListener('sim', (msg) => this.handle((msg as MessageEvent).data));
    this.source.onmessage = (msg) => this.handle(msg.data);
  }

  /** exposed for tests */
  handle(data: string): void {
    let e: SimEvent;
    try { e = JSON.parse(data); } catch { return; }
    if (!e || typeof e.run_id !== 'number') return;
    this.last.set(e);
    for (const l of this.listeners) l(e);
  }

  on(fn: (e: SimEvent) => void): () => void {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  }

  ngOnDestroy(): void { this.source?.close(); }
}
