/**
 * Feature state on the map (v/c per road, people per destination) changes hour by hour, but most roads keep their
 * numbers from one hour to the next. Clearing and setting every road made MapLibre re-upload paint data for all of
 * them; this works out only what changed.
 */
export type StateRow = readonly [number, ...number[]];

export interface StateDiff { set: StateRow[]; remove: number[]; }

/** rows to set (new or different numbers) and ids to clear (gone this hour); `prev` is updated to `rows` */
export function diffStates(prev: Map<number, readonly number[]>, rows: readonly StateRow[]): StateDiff {
  const set: StateRow[] = [];
  const seen = new Set<number>();
  for (const row of rows) {
    const id = row[0];
    seen.add(id);
    const old = prev.get(id);
    if (!old || old.length !== row.length - 1 || old.some((v, i) => v !== row[i + 1])) {
      set.push(row);
      prev.set(id, row.slice(1));
    }
  }
  const remove: number[] = [];
  for (const id of prev.keys()) if (!seen.has(id)) remove.push(id);
  for (const id of remove) prev.delete(id);
  return { set, remove };
}
