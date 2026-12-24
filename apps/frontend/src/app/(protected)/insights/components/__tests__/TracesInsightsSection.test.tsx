import React from 'react';
import { render, screen } from '@testing-library/react';
import { axe } from 'jest-axe';
import { expectControls, filters, mockQuery } from '../chart-test-utils';
import TracesInsightsSection, {
  useTraceEnvironments,
} from '../TracesInsightsSection';

jest.mock('@/contexts/ActiveProjectContext', () => ({
  useActiveProject: () => ({ activeProject: { id: 'project' } }),
}));

function Traces({ environments = [] }: { environments?: string[] }) {
  const discovery = useTraceEnvironments(true);
  return (
    <>
      {discovery.hasProjectTraces === false && <span>No project traces</span>}
      <TracesInsightsSection
        discovery={discovery}
        onEnvironmentsChange={jest.fn()}
        filters={{ ...filters, environments }}
      />
    </>
  );
}

beforeEach(() => {
  mockQuery.mockReset();
});

it('skips the daily request when discovery finds no traces', async () => {
  mockQuery.mockResolvedValue({ traceEnvironments: { rows: [] } });
  const { container } = render(<Traces />);
  await screen.findByText('No project traces');
  expect(container.childElementCount).toBe(1);
  expect(mockQuery).toHaveBeenCalledTimes(1);
});

it('renders all three daily charts and distinguishes an empty window', async () => {
  mockQuery
    .mockResolvedValueOnce({
      traceEnvironments: { rows: [{ environment: 'qa', count: 4 }] },
    })
    .mockResolvedValueOnce({
      tracesByDay: {
        rows: [
          {
            period: '2026-01-01',
            p95_duration_ms: 550,
            cost_usd: 0.033,
            error_rate: 25,
          },
        ],
      },
    })
    .mockResolvedValueOnce({ tracesByDay: { rows: [] } });
  const { container, rerender } = render(<Traces />);
  await screen.findByText('p95 latency by day');
  expect(screen.getByText('LLM cost by day')).toBeInTheDocument();
  expect(screen.getByText('Trace error rate by day')).toBeInTheDocument();
  expectControls(3);
  expect(
    screen.getByRole('combobox', { name: 'Trace environments' })
  ).toBeInTheDocument();
  expect(await axe(container)).toHaveNoViolations();
  rerender(<Traces environments={['qa']} />);
  await screen.findByText(/No traces in this time range/);
  expect(mockQuery).toHaveBeenLastCalledWith({
    tracesByDay: expect.objectContaining({ filters: { environments: ['qa'] } }),
  });
});
