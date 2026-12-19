import { TestBed } from '@angular/core/testing';
import { EventsService } from './events.service';

describe('EventsService', () => {
  it('parses events and ignores junk', () => {
    const s = TestBed.inject(EventsService);
    const seen: number[] = [];
    const off = s.on((e) => seen.push(e.run_id));
    s.handle('not json');
    s.handle('{"kind":"period"}');
    s.handle('{"run_id":3,"kind":"status","status":"done"}');
    expect(seen).toEqual([3]);
    expect(s.last()?.status).toBe('done');
    off();
    s.handle('{"run_id":4,"kind":"status"}');
    expect(seen).toEqual([3]);
  });
});
