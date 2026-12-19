import { FIGURES, fmt } from './dashboard';

describe('dashboard', () => {
  it('formats figures with their unit', () => {
    const pov = FIGURES.find((f) => f.key === 'poverty_persons_pct')!;
    expect(fmt(17.1, pov)).toBe('17.1%');
    expect(fmt(undefined, pov)).toBe('–');
    const bal = FIGURES.find((f) => f.key === 'budget_balance_srd_bn')!;
    expect(fmt(-20.67, bal)).toBe('-20.7 bn SRD');
  });
});
