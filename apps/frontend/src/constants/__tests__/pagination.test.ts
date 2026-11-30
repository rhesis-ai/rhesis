import { showsPagination } from '../pagination';

describe('showsPagination', () => {
  it('hides pagination for ten items or fewer', () => {
    expect(showsPagination(0)).toBe(false);
    expect(showsPagination(4)).toBe(false);
    expect(showsPagination(10)).toBe(false);
  });

  it('shows it above ten', () => {
    expect(showsPagination(11)).toBe(true);
  });

  it('keeps it past the first page, so a shrunk list is never a dead end', () => {
    expect(showsPagination(3, 2)).toBe(true);
  });
});
