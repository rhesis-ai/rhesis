import React from 'react';
import { render, screen } from '@/test-utils';
import '@testing-library/jest-dom';
import type { TestResultDetail } from '@/utils/api-client/interfaces/test-results';
import TestDetailAnnotationsTab from '../TestDetailAnnotationsTab';

jest.mock('@/components/common/Can', () => ({ useCan: () => true }));
jest.mock('@/components/annotations/AnnotationsPanel', () => ({
  __esModule: true,
  default: () => null,
}));
jest.mock('@/components/annotations/AnnotationDrawer', () => ({
  __esModule: true,
  default: ({
    open,
    initialStatus,
  }: {
    open: boolean;
    initialStatus?: string;
  }) => (open ? <div>Form set to {initialStatus}</div> : null),
}));

const test_ = {
  id: 'r1',
  test_metrics: { metrics: {} },
} as unknown as TestResultDetail;

it('points to the other trials with an annotation', async () => {
  const other = {
    id: 'r2',
    test_metrics: { metrics: {} },
    annotation_summary: {
      test_result: { target_type: 'test_result', status: { name: 'Pass' } },
    },
  } as unknown as TestResultDetail;
  render(
    <TestDetailAnnotationsTab
      test={test_}
      trials={[test_, other]}
      onTestResultUpdate={jest.fn()}
      currentUserId="u"
    />
  );
  expect(screen.getByText(/Also annotated/)).toBeInTheDocument();
  expect(screen.getByText(/Trial 2/)).toBeInTheDocument();
});

it.each([
  ['passed' as const, 'Form set to passed'],
  [undefined, null],
])('opens the form for an override to %s', (initialStatus, form) => {
  render(
    <TestDetailAnnotationsTab
      test={test_}
      onTestResultUpdate={jest.fn()}
      currentUserId="u"
      initialStatus={initialStatus}
    />
  );
  if (form) expect(screen.getByText(form)).toBeInTheDocument();
  else expect(screen.queryByText(/Form set/)).not.toBeInTheDocument();
});
