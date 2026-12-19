import { DEST_KIND, DEST_KINDS, destKey, vcLabel } from './destinations';

describe('destinations', () => {
  it('gives gold mines their own icon and keeps other kinds', () => {
    expect(destKey('mine', 'gold')).toBe('mine_gold');
    expect(destKey('mine', 'bauxite')).toBe('mine');
    expect(destKey('school', 'school')).toBe('school');
    for (const k of ['school', 'hospital', 'government', 'office', 'shop', 'port', 'mine_gold', 'mine']) expect(DEST_KIND.has(k)).toBe(true);
    expect(new Set(DEST_KINDS.map((k) => k.color)).size).toBe(DEST_KINDS.length);
  });

  it('names how busy a road is', () => {
    expect(vcLabel(0.2)).toBe('free flow');
    expect(vcLabel(0.85)).toBe('busy');
    expect(vcLabel(1.1)).toBe('jam');
    expect(vcLabel(2)).toBe('heavy jam');
  });
});
