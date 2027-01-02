import React from 'react';
import { act, render, screen, within } from '@/test-utils';
import '@testing-library/jest-dom';
import type { GridColDef } from '@mui/x-data-grid';
import type { TestResultDetail } from '@/utils/api-client/interfaces/test-results';
import TestsTableView from '../TestsTableView';
import { groupTrials, shownTrial } from '../trials';

let mockCanAnnotate = true;
jest.mock('@/components/common/Can', () => ({
  ...jest.requireActual('@/components/common/Can'),
  useCan: () => mockCanAnnotate,
}));

const mockDrawer = jest.fn((_props: unknown) => null);
jest.mock('../TestResultDrawer', () => ({
  __esModule: true,
  ...jest.requireActual('../TestResultDrawer'),
  default: (props: unknown) => mockDrawer(props),
}));
jest.mock('@/components/annotations/AnnotationDrawer', () => ({
  __esModule: true,
  default: () => null,
}));
// Every cell, without the real grid's virtual rows.
jest.mock('@/components/common/BaseDataGrid', () => ({
  __esModule: true,
  default: ({
    rows,
    columns,
  }: {
    rows: { id: string }[];
    columns: GridColDef[];
  }) => (
    <table>
      <thead>
        <tr>
          {columns.map(({ field }) => (
            <th key={field}>{field}</th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map(row => (
          <tr key={row.id}>
            {columns.map(({ field, renderCell, valueGetter }) => (
              <td key={field} data-testid={field}>
                {renderCell?.({
                  row,
                  value: valueGetter?.(
                    undefined as never,
                    row,
                    {} as never,
                    {} as never
                  ),
                } as never)}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  ),
}));

const result = (trial: number, passed: boolean, judgedBy?: string) =>
  ({
    id: `r${trial}`,
    test_id: 't',
    trial_index: trial,
    created_at: '2027-01-01',
    execution: 'ok',
    verdict: passed ? 'pass' : 'fail',
    counts: { comments: 1, tasks: 0 },
    test_output: { output: 'ok' },
    test_metrics: { metrics: { Price: { is_successful: passed } } },
    ...(judgedBy && {
      matches_annotation: true,
      last_annotation: {
        status: { name: passed ? 'Pass' : 'Fail' },
        user: { name: judgedBy },
      },
    }),
  }) as unknown as TestResultDetail;

function show(results: TestResultDetail[], selected?: string) {
  const groups = groupTrials(results);
  render(
    <TestsTableView
      tests={groups.map(shownTrial)}
      trialsOf={
        new Map(
          groups
            .filter(trials => trials.length > 1)
            .flatMap(trials =>
              trials.map(one => [String(one.id), trials] as const)
            )
        )
      }
      prompts={{}}
      requirements={[]}
      testRunId="run"
      onTestResultUpdate={jest.fn()}
      currentUserId="u"
      currentUserName="Ada"
      initialSelectedTestId={selected}
    />
  );
}
const fields = () =>
  screen.getAllByRole('columnheader').map(header => header.textContent);

describe('a run that played tests several times', () => {
  it('has one row per test, with a mark per trial beside the evaluation', () => {
    show([result(0, true), result(1, false), result(2, true)]);
    expect(screen.getAllByTestId('result')).toHaveLength(1);
    expect(screen.getByTestId('result')).toHaveTextContent('Failed');
    expect(
      screen.getByRole('img', {
        name: '2 of 3 trials passed: Passed, Failed, Passed',
      })
    ).toBeInTheDocument();
    expect(screen.getByTestId('evaluation')).toHaveTextContent('Price');
    expect(screen.getByTestId('activity')).toHaveTextContent('3');
    expect(
      within(screen.getByTestId('actions')).getByRole('button', {
        name: 'Annotate trial 2',
      })
    ).toBeInTheDocument();
  });

  it('says so when people disagree across the trials', () => {
    show([result(0, true, 'Ada'), result(1, false, 'Bo')]);
    expect(screen.getByTestId('annotation')).toHaveTextContent(
      '1 passed, 1 failed'
    );
  });

  it('stays on the trial the reader moved to while another was saved', () => {
    type Drawer = {
      test: TestResultDetail;
      onShowTrial: (result: TestResultDetail) => void;
      onTestResultUpdate: (result: TestResultDetail) => void;
    };
    const drawer = () => mockDrawer.mock.lastCall?.[0] as Drawer;
    show([result(0, true), result(1, false)], 'r0');
    const { onTestResultUpdate } = drawer();
    act(() => drawer().onShowTrial(result(1, false)));
    act(() => onTestResultUpdate(result(0, true, 'Ada')));
    expect(drawer().test.id).toBe('r1');
  });

  it('opens a linked trial that the row does not show', () => {
    show([result(0, true), result(1, false)], 'r0');
    expect(mockDrawer).toHaveBeenLastCalledWith(
      expect.objectContaining({
        open: true,
        test: expect.objectContaining({ id: 'r0' }),
      })
    );
  });
});

it('shows a run without trials as before', () => {
  show([result(0, true)]);
  expect(fields()).toEqual([
    'goal',
    'result',
    'evaluation',
    'tags',
    'annotation',
    'activity',
    'actions',
  ]);
  const actions = within(screen.getByTestId('actions'));
  expect(
    actions.getByRole('button', { name: 'Confirm Annotation' })
  ).toBeInTheDocument();
  expect(actions.getByRole('button', { name: 'Annotate' })).toBeInTheDocument();
});

describe('the row buttons', () => {
  afterEach(() => {
    mockCanAnnotate = true;
  });

  it('are left out for someone who cannot annotate', () => {
    mockCanAnnotate = false;
    show([result(0, true)]);
    expect(screen.getByTestId('actions')).toBeEmptyDOMElement();
  });

  it('offer no confirmation of an error, which has no verdict', () => {
    show([{ ...result(0, false), execution: 'error', verdict: null }]);
    const actions = within(screen.getByTestId('actions'));
    expect(actions.queryByRole('button', { name: /^Confirm/ })).toBeNull();
    expect(actions.getByRole('button', { name: 'Annotate' })).toBeVisible();
  });
});
