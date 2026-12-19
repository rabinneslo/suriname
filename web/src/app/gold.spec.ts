import { withMercury, GoldResult } from './gold';
import { AreaRow } from './models';

const row = (level: AreaRow['level'], area_id: string, district: string, persons: number) =>
  ({ level, area_id, district, resort: area_id.split('/')[1] ?? '', persons, households: 1 }) as unknown as AreaRow;

describe('withMercury', () => {
  const rows = [row('resort', 'Sipaliwini/A', 'Sipaliwini', 1000), row('resort', 'Paramaribo/B', 'Paramaribo', 9000),
                row('district', 'Sipaliwini', 'Sipaliwini', 1000), row('national', 'Suriname', '', 10000)];
  const gold = { resorts: [{ area_id: 'Sipaliwini/A', gold_mines: 12, hg_high_pct: 50, hg_high_people: 500 },
                           { area_id: 'Paramaribo/B', gold_mines: 0, hg_high_pct: 0.7, hg_high_people: 63 }] } as GoldResult;

  it('leaves rows alone without the scenario', () => {
    expect(withMercury(rows, null)).toBe(rows);
  });

  it('adds the share per resort and sums districts and the country', () => {
    const out = withMercury(rows, gold);
    expect(out[0]['hg_high_pct']).toBe(50);
    expect(out[1]['hg_high_pct']).toBe(0.7);
    expect(out[2]['hg_high_pct']).toBe(50);
    expect(out[3]['hg_high_pct']).toBe(5.6);   // 563 of 10,000 people
  });
});
