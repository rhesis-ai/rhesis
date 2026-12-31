import { emptyFilters, buildListFilter, listParams } from '@/utils/list';
import { testRunsList } from '../list';

const empty = emptyFilters(testRunsList);

describe('testRunsList filters', () => {
  it('contributes nothing when no filter is active', () => {
    expect(buildListFilter(testRunsList, empty)).toBeUndefined();
  });

  it('ORs the quick search across name/test set/endpoint/executor/status/batch plus a tags match', () => {
    expect(buildListFilter(testRunsList, { ...empty, search: 'nightly' })).toBe(
      "(contains(tolower(name),tolower('nightly')) or " +
        "contains(tolower(test_configuration/test_set/name),tolower('nightly')) or " +
        "contains(tolower(test_configuration/endpoint/name),tolower('nightly')) or " +
        "contains(tolower(user/name),tolower('nightly')) or " +
        "contains(tolower(status/name),tolower('nightly')) or " +
        "contains(tolower(batch_name),tolower('nightly')) or " +
        "contains(tolower(batch_set_tag),tolower('nightly')) or " +
        "_tags_relationship/any(x: contains(tolower(x/tag/name),tolower('nightly'))))"
    );
  });

  it('maps status to status/name, matching the old pill-tab filter', () => {
    expect(
      buildListFilter(testRunsList, { ...empty, status: 'Completed' })
    ).toBe("tolower(status/name) eq tolower('Completed')");
  });

  it('matches testSet/endpoint/executor with contains', () => {
    expect(
      buildListFilter(testRunsList, { ...empty, testSet: 'Nightly' })
    ).toBe(
      "contains(tolower(test_configuration/test_set/name),tolower('Nightly'))"
    );
    expect(
      buildListFilter(testRunsList, { ...empty, endpoint: 'Staging' })
    ).toBe(
      "contains(tolower(test_configuration/endpoint/name),tolower('Staging'))"
    );
    expect(buildListFilter(testRunsList, { ...empty, executor: 'Alice' })).toBe(
      "contains(tolower(user/name),tolower('Alice'))"
    );
  });

  it('matches tag with a tags-relationship contains', () => {
    expect(buildListFilter(testRunsList, { ...empty, tag: 'urgent' })).toBe(
      "_tags_relationship/any(x: contains(tolower(x/tag/name),tolower('urgent')))"
    );
  });

  it('maps presence filters to the matching relationship, matching the old builder', () => {
    expect(
      buildListFilter(testRunsList, {
        ...empty,
        tagsPresence: 'with',
      })
    ).toBe('_tags_relationship/any()');
    expect(
      buildListFilter(testRunsList, {
        ...empty,
        commentsPresence: 'without',
      })
    ).toBe('not comments/any()');
    expect(
      buildListFilter(testRunsList, {
        ...empty,
        tasksPresence: 'with',
      })
    ).toBe('tasks/any()');
  });

  it('tells development runs from regular ones', () => {
    const filter = (source: string) =>
      buildListFilter(testRunsList, { ...empty, source });
    expect(filter('development')).toBe("origin eq 'local'");
    expect(filter('manual')).toBe("origin ne 'local'");
    expect(filter('schedule')).toBeUndefined();
    expect(filter('all')).toBeUndefined();
  });

  it('leaves runKind/reviews out of $filter entirely -- they are dedicated query params', () => {
    expect(
      buildListFilter(testRunsList, {
        ...empty,
        runKind: 'batches',
        annotations: 'with',
      })
    ).toBeUndefined();
  });
});

describe('testRunsList extraParams', () => {
  it('maps source to trigger, and sends nothing for all', () => {
    const params = (source: string) =>
      listParams(testRunsList, {
        page: 1,
        pageSize: 50,
        sort: testRunsList.defaultSort,
        filters: { ...empty, source },
      });
    expect(params('schedule').trigger).toBe('schedule');
    expect(params('manual').trigger).toBe('manual');
    expect(params('all').trigger).toBeUndefined();
    expect(params('development').trigger).toBeUndefined();
  });

  it('maps runKind to has_experiment', () => {
    const params = listParams(testRunsList, {
      page: 1,
      pageSize: 50,
      sort: testRunsList.defaultSort,
      filters: { ...empty, runKind: 'tests' },
    });
    expect(params.has_experiment).toBe(false);

    const params2 = listParams(testRunsList, {
      page: 1,
      pageSize: 50,
      sort: testRunsList.defaultSort,
      filters: { ...empty, runKind: 'experiments' },
    });
    expect(params2.has_experiment).toBe(true);
  });

  it('maps reviews to has_annotations', () => {
    const params = listParams(testRunsList, {
      page: 1,
      pageSize: 50,
      sort: testRunsList.defaultSort,
      filters: { ...empty, annotations: 'with' },
    });
    expect(params.has_annotations).toBe(true);

    const params2 = listParams(testRunsList, {
      page: 1,
      pageSize: 50,
      sort: testRunsList.defaultSort,
      filters: { ...empty, annotations: 'without' },
    });
    expect(params2.has_annotations).toBe(false);
  });

  it('maps the Batches run type to in_batch, and sends nothing otherwise', () => {
    const params = (runKind: string) =>
      listParams(testRunsList, {
        page: 1,
        pageSize: 50,
        sort: testRunsList.defaultSort,
        filters: { ...empty, runKind },
      });
    const batches = params('batches');
    expect(batches.in_batch).toBe(true);
    expect(batches).not.toHaveProperty('has_experiment');
    expect(params('tests')).not.toHaveProperty('in_batch');
    expect(params('all')).not.toHaveProperty('in_batch');
  });

  it('omits has_experiment/has_annotations entirely when unset', () => {
    const params = listParams(testRunsList, {
      page: 1,
      pageSize: 50,
      sort: testRunsList.defaultSort,
      filters: empty,
    });
    expect(params).not.toHaveProperty('has_experiment');
    expect(params).not.toHaveProperty('has_annotations');
  });
});
