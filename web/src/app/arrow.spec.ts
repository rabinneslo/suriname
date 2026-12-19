import { tableToIPC, tableFromArrays } from 'apache-arrow';
import { decodeCars, decodeTraffic } from './arrow';

function ipc(cols: Record<string, Int32Array | Int16Array | Float32Array>, meta: object): ArrayBuffer {
  const t = tableFromArrays(cols);
  t.schema.metadata.set('json', JSON.stringify(meta));
  const bytes = tableToIPC(t, 'stream');
  return bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength) as ArrayBuffer;
}

describe('arrow answers', () => {
  it('rebuilds the traffic summary with its roads', () => {
    const buf = ipc({ id: Int32Array.of(5, 9), vc: Float32Array.of(0.5, 1.25), veh: Float32Array.of(100, 900), day: Float32Array.of(1000, 12000) },
      { hour: 7, jam_km: 1.5, top: [], hours: [], destinations: [[1, 20, 3]] });
    const t = decodeTraffic(buf);
    expect(t.hour).toBe(7);
    expect(t.roads).toEqual([[5, 0.5, 100, 1000], [9, 1.25, 900, 12000]]);
    expect(t.destinations).toEqual([[1, 20, 3]]);
  });

  it('puts the points back into each car leg', () => {
    const leg = { purpose: 'work', label: 'work', kind: 'office', name: 'X', dest_id: 1, dest: [1, 0], to_home: false };
    const buf = ipc({ car: Int32Array.of(0, 0, 0, 0), leg: Int16Array.of(0, 0, 1, 1), lon: Float32Array.of(0, 1, 1, 0), lat: Float32Array.of(0, 0, 0, 0), min: Float32Array.of(420, 430, 1000, 1010) },
      { total: 1, shown: 1, cars: [{ hh_id: 3, car: 1, home: [0, 0], legs: [{ ...leg }, { ...leg, to_home: true }] }] });
    const c = decodeCars(buf);
    expect(c.cars[0].legs[0].coords).toEqual([[0, 0], [1, 0]]);
    expect(c.cars[0].legs[1].min).toEqual([1000, 1010]);
  });
});
