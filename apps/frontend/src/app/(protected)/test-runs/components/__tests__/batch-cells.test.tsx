import React from 'react';
import { render, screen } from '@/test-utils';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import type { TestRunBatchSummary } from '@/utils/api-client/interfaces/test-run-batch';
import {
  BatchExperimentsCell,
  BatchTestSetsCell,
  BatchTypesCell,
  batchSetTypes,
} from '../batch-cells';

const batch = (
  over: Partial<TestRunBatchSummary> = {}
): TestRunBatchSummary => ({
  batch_id: 'b1',
  name: 'amber-heron',
  created_at: '2026-12-10T18:00:00Z',
  test_set_tag: null,
  tests_tagged: [],
  status: 'Completed',
  test_sets: [
    { id: 's1', name: 'Garak: InjectBase64', type: 'Single-Turn' },
    { id: 's2', name: 'Travel FAQ', type: 'Single-Turn' },
  ],
  run_count: 2,
  runs_done: 2,
  endpoint: null,
  schedule: null,
  trigger: 'manual',
  totals: {
    total_tests: 30,
    results: 30,
    passed: 13,
    failed: 17,
    errors: 0,
    total_cost_usd: 0,
  },
  ...over,
});

describe('batch cells', () => {
  it('shows the first set and how many more, and every set on hover', async () => {
    render(<BatchTestSetsCell batch={batch({ test_set_tag: 'release' })} />);

    expect(screen.getByText('Garak: InjectBase64')).toBeInTheDocument();
    expect(screen.getByText('+1')).toBeInTheDocument();
    await userEvent.hover(screen.getByText('Garak: InjectBase64'));
    expect(await screen.findByText('Sets tagged release')).toBeInTheDocument();
    expect(screen.getByText('Travel FAQ')).toBeInTheDocument();
  });

  it('shows no count for a batch over one set', () => {
    render(
      <BatchTestSetsCell
        batch={batch({ test_sets: [{ id: 's1', name: 'Only', type: null }] })}
      />
    );
    expect(screen.getByText('Only')).toBeInTheDocument();
    expect(screen.queryByText(/^\+/)).not.toBeInTheDocument();
  });

  it('lists each type the sets have once, and nothing when unknown', () => {
    expect(batchSetTypes(batch())).toEqual(['Single-Turn']);
    expect(
      batchSetTypes(
        batch({
          test_sets: [
            { id: 's1', name: 'a', type: 'Single-Turn' },
            { id: 's2', name: 'b', type: 'Multi-Turn' },
            { id: 's3', name: 'c', type: 'Single-Turn' },
          ],
        })
      )
    ).toEqual(['Single-Turn', 'Multi-Turn']);
    expect(
      batchSetTypes(batch({ test_sets: [{ id: 's1', name: 'a', type: null }] }))
    ).toEqual([]);
  });

  it('shows the first type and how many more, and every type on hover', async () => {
    render(
      <BatchTypesCell
        batch={batch({
          test_sets: [
            { id: 's1', name: 'a', type: 'Single-Turn' },
            { id: 's2', name: 'b', type: 'Multi-Turn' },
          ],
        })}
      />
    );

    expect(screen.getByText('Single-Turn')).toBeInTheDocument();
    expect(screen.getByText('+1')).toBeInTheDocument();
    await userEvent.hover(screen.getByText('Single-Turn'));
    expect(await screen.findByText('Multi-Turn')).toBeInTheDocument();
  });

  it('shows the experiments a batch ran', () => {
    render(
      <BatchExperimentsCell
        batch={batch({
          experiments: [
            { experiment_id: 'e1', name: 'prompt-v2', version: 'abc123' },
            { experiment_id: 'e1', name: 'prompt-v2', version: 'def456' },
          ],
        })}
      />
    );
    expect(screen.getByText('prompt-v2 abc123')).toBeInTheDocument();
    expect(screen.getByText('+1')).toBeInTheDocument();
  });

  it('shows nothing for a batch without experiments', () => {
    const { container } = render(<BatchExperimentsCell batch={batch()} />);
    expect(container).toBeEmptyDOMElement();
  });
});
