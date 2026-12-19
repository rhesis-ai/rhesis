import React from 'react';
import { render, screen } from '@testing-library/react';
import '@testing-library/jest-dom';
import type { GridColDef } from '@mui/x-data-grid';
import TestsTableView from '../TestsTableView';
import type { TestResultDetail } from '@/utils/api-client/interfaces/test-results';
import { SPEC_COPY } from '@/components/tests/spec-editor/strings';

jest.mock('../TestResultDrawer', () => ({
  __esModule: true,
  default: () => null,
}));

jest.mock('@/components/annotations/AnnotationDrawer', () => ({
  __esModule: true,
  default: () => null,
}));

jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn(),
}));

// Renders only the runs-as column, through its own valueGetter and renderCell.
jest.mock('@/components/common/BaseDataGrid', () => {
  return function MockBaseDataGrid({
    rows,
    columns,
  }: {
    rows: TestResultDetail[];
    columns: GridColDef<TestResultDetail>[];
  }) {
    const column = columns.find(c => c.field === 'runsAs');
    if (!column?.valueGetter || !column.renderCell) return null;
    const getValue = column.valueGetter as unknown as (
      value: unknown,
      row: TestResultDetail
    ) => unknown;
    const renderCell = column.renderCell as unknown as (params: {
      value: unknown;
      row: TestResultDetail;
    }) => React.ReactNode;
    return (
      <div>
        <div>{column.headerName}</div>
        {rows.map(row => (
          <div key={row.id}>
            {renderCell({ value: getValue(undefined, row), row })}
          </div>
        ))}
      </div>
    );
  };
});

const result = (id: string, fields: Partial<TestResultDetail>) =>
  ({
    id,
    created_at: '2024-01-01T00:00:00Z',
    updated_at: '2024-01-01T00:00:00Z',
    ...fields,
  }) as unknown as TestResultDetail;

describe('TestsTableView runs-as column', () => {
  it('shows how a test runs and how many turns it sent', () => {
    render(
      <TestsTableView
        tests={[
          result('r-1', {
            test_spec: {
              turns: [{ input: 'Hi', reply: 'Hello' }, { input: 'Refund?' }],
              expect: {},
              metrics: [],
            },
          }),
          result('r-2', {
            test_spec: {
              turns: [],
              simulation: { max_turns: 5 },
              expect: { goal: 'Get a refund' },
              metrics: [],
            },
          }),
        ]}
        requirements={[]}
        testRunId="run-1"
        onTestResultUpdate={jest.fn()}
        currentUserId="user-1"
        currentUserName="Alice"
      />
    );

    expect(screen.getByText(SPEC_COPY.RUNS_AS)).toBeInTheDocument();
    expect(screen.getByText('Scripted, 1 turn')).toBeInTheDocument();
    expect(screen.getByText('Simulated')).toBeInTheDocument();
  });
});
