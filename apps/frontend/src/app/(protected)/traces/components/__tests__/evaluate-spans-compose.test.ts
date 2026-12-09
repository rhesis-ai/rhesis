jest.mock('@/components/common/Can', () => ({
  useCan: () => true,
  useCanWithStatus: () => ({ allowed: true, loading: false }),
  Can: ({ children }: { children: unknown }) => children,
  can: () => true,
}));

import { composeTarget } from '@/app/(protected)/traces/components/EvaluateSpansPanel';
import type { ProposedCondition } from '@/utils/api-client/interfaces/saved-target';

const CONDITIONS: ProposedCondition[] = [
  {
    part: 'kind',
    label: 'Kind is Tool call',
    field: 'kind',
    op: '==',
    value: 'tool.invoke',
    checked: true,
  },
  {
    part: 'name',
    label: 'Name is `issue_refund`',
    field: 'ai.tool.name',
    op: '==',
    value: 'issue_refund',
    checked: true,
  },
  {
    part: 'within',
    label: 'Inside agent `billing_agent`',
    value: 'billing_agent',
    checked: true,
  },
  {
    part: 'where',
    label: 'Status is ok',
    field: 'status',
    op: '==',
    value: 'ok',
    checked: false,
  },
];

describe('composeTarget', () => {
  it('makes the preset from kind, name and agent, as the API proposes it', () => {
    expect(composeTarget('tool_call', CONDITIONS, new Set([0, 1, 2]))).toEqual({
      on: 'tool_call',
      name: 'issue_refund',
      within: 'billing_agent',
    });
  });

  it('adds a ticked condition', () => {
    expect(composeTarget('tool_call', CONDITIONS, new Set([0, 1, 3]))).toEqual({
      on: 'tool_call',
      name: 'issue_refund',
      where: [{ field: 'status', op: '==', value: 'ok' }],
    });
  });

  it('without the kind, makes a span target with the name as a condition', () => {
    expect(composeTarget('tool_call', CONDITIONS, new Set([1]))).toEqual({
      on: 'span',
      where: [{ field: 'name', op: '==', value: 'issue_refund' }],
    });
  });

  it('is nothing when the ticked conditions pick nothing on their own', () => {
    expect(composeTarget('tool_call', CONDITIONS, new Set([2]))).toBeNull();
  });
});
