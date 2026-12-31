import {
  filtersFromSearchParams,
  sortFromSearchParams,
  changesMetricList,
  withMetricUrlState,
} from '../metric-url-state';
import type { FilterState } from '../MetricsDirectoryTab';

const empty: FilterState = {
  search: '',
  backend: [],
  type: [],
  scoreType: [],
  target: [],
  savedTarget: [],
  requirement: '',
};

const full: FilterState = {
  search: '',
  backend: ['custom', 'owasp'],
  type: ['custom-prompt'],
  scoreType: ['numeric'],
  target: ['turn', 'tool_call'],
  savedTarget: ['5a7e0000-0000-4000-8000-000000000001'],
  requirement: 'Safety & tone',
};

describe('metric URL state', () => {
  it('round-trips every filter', () => {
    const params = withMetricUrlState(new URLSearchParams(), full);
    expect(filtersFromSearchParams(params)).toEqual(full);
  });

  it('writes targets under the target param', () => {
    const params = withMetricUrlState(new URLSearchParams(), {
      ...empty,
      target: ['conversation'],
    });
    expect(params.toString()).toBe('target=conversation');
  });

  it('reads a quick filter link', () => {
    expect(
      filtersFromSearchParams(new URLSearchParams('backend=custom'))
    ).toEqual({ ...empty, backend: ['custom'] });
  });

  it('writes nothing for empty filters', () => {
    expect(withMetricUrlState(new URLSearchParams(), empty).toString()).toBe(
      ''
    );
  });

  it('leaves search text out of the URL', () => {
    const params = withMetricUrlState(new URLSearchParams(), {
      ...empty,
      search: 'tone',
    });
    expect(params.toString()).toBe('');
  });

  it('keeps params it does not own and clears stale filters', () => {
    const current = new URLSearchParams(
      'assignMode=true&backend=rhesis&score_type=numeric'
    );
    const next = withMetricUrlState(current, {
      ...empty,
      backend: ['custom'],
    });
    expect(next.get('assignMode')).toBe('true');
    expect(next.getAll('backend')).toEqual(['custom']);
    expect(next.has('score_type')).toBe(false);
  });

  it('drops values that do not parse', () => {
    const filters = filtersFromSearchParams(
      new URLSearchParams('score_type=bogus&target=Three-Turn&backend=')
    );
    expect(filters).toEqual(empty);
  });

  it('flags only filter params as narrowing the list', () => {
    expect(changesMetricList(new URLSearchParams('assignMode=true'))).toBe(
      false
    );
    expect(changesMetricList(new URLSearchParams('requirement=x'))).toBe(true);
  });

  it('does not flag empty or invalid filter values', () => {
    expect(
      changesMetricList(
        new URLSearchParams('requirement=&target=Three-Turn&backend=')
      )
    ).toBe(false);
  });

  it('keeps a sort other than the default', () => {
    const params = withMetricUrlState(new URLSearchParams(), empty, 'newest');
    expect(params.toString()).toBe('sort=newest');
    expect(sortFromSearchParams(params)).toBe('newest');
    expect(changesMetricList(params)).toBe(true);
    expect(withMetricUrlState(params, empty, 'name').toString()).toBe('');
  });

  it('falls back to the default for an unknown sort', () => {
    const params = new URLSearchParams('sort=toString');
    expect(sortFromSearchParams(params)).toBe('name');
    expect(changesMetricList(params)).toBe(false);
  });
});
