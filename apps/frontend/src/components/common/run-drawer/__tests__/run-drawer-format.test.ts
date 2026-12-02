import { runsAfterEmptySets } from '../run-drawer-format';

describe('runsAfterEmptySets', () => {
  it('leaves out the sets with nothing to run', () => {
    expect(runsAfterEmptySets(3, 1, 1)).toEqual({ sets: 2, runs: 2 });
  });

  it('counts a run per experiment version', () => {
    expect(runsAfterEmptySets(3, 1, 2)).toEqual({ sets: 2, runs: 4 });
  });

  it('starts nothing when every set is empty, whatever the experiments', () => {
    // Subtracting empty *sets* from a *run* count left 3 here, which read as
    // "something will still run" and let the drawer offer a refused batch.
    expect(runsAfterEmptySets(3, 3, 2)).toEqual({ sets: 0, runs: 0 });
    expect(runsAfterEmptySets(3, 3, 1)).toEqual({ sets: 0, runs: 0 });
  });

  it('does not go below zero', () => {
    expect(runsAfterEmptySets(1, 2, 3)).toEqual({ sets: 0, runs: 0 });
  });
});
