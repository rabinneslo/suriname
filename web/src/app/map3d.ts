/**
 * The 3D map (deck.gl): OpenStreetMap buildings raised by a guessed height, and the households as hexagon columns
 * whose height is how many live there and whose colour is their income per person.
 */
import { Table, tableFromIPC } from 'apache-arrow';

export interface Buildings { n: number; lon: Float32Array; lat: Float32Array; area: Float32Array; kind: Int16Array; kinds: string[]; }

export function decodeBuildings(buf: ArrayBuffer): Buildings {
  const t: Table = tableFromIPC(new Uint8Array(buf));
  const c = (k: string) => t.getChild(k)!.toArray();
  const meta = JSON.parse(t.schema.metadata.get('json') ?? '{}');
  return { n: t.numRows, lon: c('lon') as Float32Array, lat: c('lat') as Float32Array, area: c('area') as Float32Array, kind: c('kind') as Int16Array, kinds: meta.kinds ?? [] };
}

/** footprint classes: a column layer per class (deck.gl columns share one radius) */
export const SIZE_CLASSES = [
  { upTo: 120, radius: 5 }, { upTo: 300, radius: 8 }, { upTo: 1000, radius: 14 }, { upTo: Infinity, radius: 26 },
];

/** storeys from the footprint and the kind. GUESS: most homes are one storey, bigger buildings two or three */
export function height(area: number, kind: string): number {
  const storey = 3.5;
  if (kind === 'apartments' || kind === 'dormitory') return 4 * storey;
  if (kind === 'hut' || kind === 'stilt_house') return storey;
  if (area > 1000) return 3 * storey;
  if (area > 300) return 2 * storey;
  return storey;
}

/** per size class: positions, heights and colours as binary attributes */
export function buildingClasses(b: Buildings): { radius: number; n: number; pos: Float32Array; elev: Float32Array; color: Uint8Array }[] {
  const which = new Uint8Array(b.n);
  const count = new Array(SIZE_CLASSES.length).fill(0);
  for (let i = 0; i < b.n; i++) {
    let k = 0;
    while (b.area[i] > SIZE_CLASSES[k].upTo) k++;
    which[i] = k; count[k]++;
  }
  const out = SIZE_CLASSES.map((s, k) => ({ radius: s.radius, n: count[k], pos: new Float32Array(count[k] * 2), elev: new Float32Array(count[k]), color: new Uint8Array(count[k] * 4) }));
  const fill = new Array(SIZE_CLASSES.length).fill(0);
  for (let i = 0; i < b.n; i++) {
    const k = which[i], j = fill[k]++, o = out[k];
    const kind = b.kinds[b.kind[i]] ?? 'yes';
    o.pos[2 * j] = b.lon[i]; o.pos[2 * j + 1] = b.lat[i];
    o.elev[j] = height(b.area[i], kind);
    const c = kind === 'house' || kind === 'residential' || kind === 'detached' ? [226, 232, 240, 255] : kind === 'apartments' ? [253, 230, 138, 255] : [203, 213, 225, 255];
    o.color.set(c, 4 * j);
  }
  return out;
}

/** income per person to a colour: red (low) to green (high), like the household dots */
export function incomeColor(inc: number): [number, number, number, number] {
  if (inc < 3000) return [185, 28, 28, 230];
  if (inc < 6000) return [249, 115, 22, 230];
  if (inc < 10000) return [250, 204, 21, 230];
  if (inc < 20000) return [74, 222, 128, 230];
  return [21, 128, 61, 230];
}
