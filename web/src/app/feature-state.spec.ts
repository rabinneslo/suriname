import { diffStates } from './feature-state';

describe('diffStates', () => {
  it('sets new and changed rows, clears gone ones and remembers the latest', () => {
    const prev = new Map<number, readonly number[]>();
    expect(diffStates(prev, [[1, 0.5, 10], [2, 1.2, 30]])).toEqual({ set: [[1, 0.5, 10], [2, 1.2, 30]], remove: [] });
    expect(diffStates(prev, [[1, 0.5, 10], [2, 0.9, 30], [3, 0.1, 1]])).toEqual({ set: [[2, 0.9, 30], [3, 0.1, 1]], remove: [] });
    expect(diffStates(prev, [[3, 0.1, 1]])).toEqual({ set: [], remove: [1, 2] });
    expect([...prev.keys()]).toEqual([3]);
    expect(diffStates(prev, [])).toEqual({ set: [], remove: [3] });
  });
});
