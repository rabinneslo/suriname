import { WritableSignal, effect, signal } from '@angular/core';

/** a signal kept in localStorage, so folded panels and sections stay as the user left them */
export function persisted<T>(key: string, initial: T): WritableSignal<T> {
  let start = initial;
  try {
    const raw = globalThis.localStorage?.getItem(`ui.${key}`);
    if (raw !== null && raw !== undefined) start = JSON.parse(raw) as T;
  } catch { /* private mode or bad value: use the default */ }
  const s = signal<T>(start);
  effect(() => {
    const v = s();
    try { globalThis.localStorage?.setItem(`ui.${key}`, JSON.stringify(v)); } catch { /* ignore */ }
  });
  return s;
}
