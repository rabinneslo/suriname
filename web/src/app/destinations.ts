/** Trip destinations (schools, hospitals, ...) and the traffic-model answer for one hour (/api/runs/{id}/traffic). */
export interface DestKind { key: string; label: string; color: string; icon: string; rank: number; }

/** `key` is the destination's kind, or 'mine_gold' for a mine whose resource is gold */
export const DEST_KINDS: DestKind[] = [
  { key: 'school', label: 'Schools', color: '#2563eb', icon: '🏫', rank: 3 },
  { key: 'hospital', label: 'Hospitals & clinics', color: '#dc2626', icon: '🏥', rank: 1 },
  { key: 'government', label: 'Government', color: '#7c3aed', icon: '🏛️', rank: 2 },
  { key: 'office', label: 'Offices', color: '#0f766e', icon: '🏢', rank: 4 },
  { key: 'shop', label: 'Shops & markets', color: '#ea580c', icon: '🛒', rank: 6 },
  { key: 'port', label: 'Ports & ferries', color: '#0369a1', icon: '⚓', rank: 0 },
  { key: 'mine_gold', label: 'Gold mines', color: '#ca8a04', icon: '⛏️', rank: 5 },
  { key: 'mine', label: 'Other mines & quarries', color: '#78716c', icon: '🪨', rank: 7 },
];
export const DEST_KIND = new Map(DEST_KINDS.map((k) => [k.key, k]));

/** the icon key of a destination feature */
export function destKey(kind: string, sub?: string | null): string {
  return kind === 'mine' && sub === 'gold' ? 'mine_gold' : kind;
}

/** MapLibre expression for the same key */
export const DEST_KEY_EXPR = ['case', ['all', ['==', ['get', 'kind'], 'mine'], ['==', ['get', 'sub'], 'gold']], 'mine_gold', ['get', 'kind']];

/** a round badge with the kind's emoji, for map.addImage (drawn at twice the size for sharp screens) */
export function badge(kind: DestKind, size = 56): ImageData | null {
  const c = document.createElement('canvas');
  c.width = c.height = size;
  const g = c.getContext('2d');
  if (!g) return null;
  g.beginPath();
  g.arc(size / 2, size / 2, size / 2 - 2, 0, 2 * Math.PI);
  g.fillStyle = '#ffffff';
  g.fill();
  g.lineWidth = 4;
  g.strokeStyle = kind.color;
  g.stroke();
  g.font = `${Math.round(size * 0.52)}px "Apple Color Emoji","Segoe UI Emoji","Noto Color Emoji",sans-serif`;
  g.textAlign = 'center';
  g.textBaseline = 'middle';
  g.fillText(kind.icon, size / 2, size / 2 + size * 0.04);
  return g.getImageData(0, 0, size, size);
}

export interface JamRoad { name: string; class: string; jam_km: number; max_vc: number; vehicles: number; lon: number; lat: number; }
export interface TrafficHour { hour: number; jam_km: number; busy_km: number; delay_hours: number; }
export interface TrafficSummary {
  hour: number;
  /** [road id, v/c of the busier direction, vehicles per hour both ways] */
  roads: [number, number, number][];
  hours: TrafficHour[];
  top: JamRoad[];
  /** [destination id, people there this hour, vehicles arriving per day] */
  destinations: [number, number, number][];
  jam_km: number;
  busy_km: number;
  delay_hours: number;
}

/** words for a v/c ratio */
export function vcLabel(vc: number): string {
  if (vc >= 1.5) return 'heavy jam';
  if (vc >= 1) return 'jam';
  if (vc >= 0.8) return 'busy';
  if (vc >= 0.5) return 'moderate';
  return 'free flow';
}
