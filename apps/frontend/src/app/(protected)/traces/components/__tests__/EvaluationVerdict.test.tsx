import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import EvaluationVerdict, { AGREE_COMMENT } from '../EvaluationVerdict';
import type { SpanNode } from '@/utils/api-client/interfaces/telemetry';

jest.mock('@/components/common/Can', () => ({
  useCan: () => true,
  useCanWithStatus: () => ({ allowed: true, loading: false }),
  Can: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  can: () => true,
}));

const create = jest.fn();
jest.mock('@/hooks/useAnnotations', () => ({
  useAnnotationMutations: () => ({ create }),
}));

const getStatuses = jest.fn();
jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getStatusClient: () => ({ getStatuses }),
  })),
}));

const failingSpan = {
  id: 's-1',
  trace_metrics: {
    turn_metrics: {
      metrics: {
        Empathy: { is_successful: true },
        'Urgent care escalation': { is_successful: false },
      },
    },
  },
} as unknown as SpanNode;

beforeEach(() => {
  create.mockReset().mockResolvedValue({});
  getStatuses.mockReset().mockResolvedValue([
    { id: 'pass-id', name: 'Pass' },
    { id: 'fail-id', name: 'Fail' },
  ]);
});

// The real one shows a conflict by its colour alone.
jest.mock('@/components/annotations/AnnotationIndicator', () => ({
  __esModule: true,
  default: ({ hasConflict }: { hasConflict?: boolean }) =>
    hasConflict ? <span>in conflict</span> : null,
}));

describe('EvaluationVerdict', () => {
  it('shows the result and tally next to an empty human verdict', () => {
    render(
      <EvaluationVerdict
        span={failingSpan}
        status="Fail"
        summary="1 of 2 checks passed"
        onChanged={jest.fn()}
      />
    );

    expect(screen.getByText('Failed')).toBeInTheDocument();
    expect(screen.getByText('1 of 2 checks passed')).toBeInTheDocument();
    expect(screen.getByText('Not annotated')).toBeInTheDocument();
  });

  it('records agreement as a resolved annotation with the automated status', async () => {
    const user = userEvent.setup();
    render(
      <EvaluationVerdict
        span={failingSpan}
        status="Fail"
        summary="1 of 2 checks passed"
        onChanged={jest.fn()}
      />
    );

    await user.click(screen.getByRole('button', { name: /agree/i }));

    await waitFor(() =>
      expect(create).toHaveBeenCalledWith({
        statusId: 'fail-id',
        comments: AGREE_COMMENT,
        resolved: true,
      })
    );
  });

  it('offers no Agree once a human verdict exists', () => {
    render(
      <EvaluationVerdict
        span={
          {
            ...failingSpan,
            last_annotation: {
              target_type: 'trace',
              status: { name: 'Fail' },
              user: { name: 'Sam' },
            },
          } as unknown as SpanNode
        }
        status="Fail"
        summary="1 of 2 checks passed"
        onChanged={jest.fn()}
      />
    );

    expect(screen.queryByRole('button', { name: /agree/i })).toBeNull();
    expect(screen.getByText('Human:')).toBeInTheDocument();
  });

  it.each([
    ['Fail', true],
    [null, false],
  ] as const)('with an automated %s, conflict is %s', (status, conflict) => {
    render(
      <EvaluationVerdict
        span={
          {
            ...failingSpan,
            matches_annotation: false,
            last_annotation: {
              target_type: 'trace',
              status: { name: 'Pass' },
              user: { name: 'Sam' },
            },
          } as unknown as SpanNode
        }
        status={status}
        summary={null}
        onChanged={jest.fn()}
      />
    );

    expect(!!screen.queryByText('in conflict')).toBe(conflict);
  });

  it('offers no Agree when nothing was evaluated', () => {
    render(
      <EvaluationVerdict
        span={{ id: 's-2' } as unknown as SpanNode}
        status={null}
        summary={null}
        onChanged={jest.fn()}
      />
    );

    expect(screen.getByText('Not evaluated')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /agree/i })).toBeNull();
  });
});
