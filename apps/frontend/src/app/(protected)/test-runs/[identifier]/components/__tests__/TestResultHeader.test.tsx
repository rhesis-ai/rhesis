import React from 'react';
import { render, screen } from '@testing-library/react';
import '@testing-library/jest-dom';
import { ThemeProvider } from '@mui/material/styles';
import lightTheme from '@/styles/theme';
import TestResultHeader from '../TestResultHeader';
import type { TestResultDetail } from '@/utils/api-client/interfaces/test-results';
import type { UUID } from 'crypto';

const u = (n: number): UUID =>
  `00000000-0000-0000-0000-${String(n).padStart(12, '0')}` as UUID;

const scored = {
  id: u(1),
  test_id: u(2),
  execution: 'ok',
  verdict: 'fail',
  tags: [{ id: u(3), name: 'dosage' }],
  test: { id: u(2) },
  test_spec: {
    turns: [],
    simulation: {},
    expect: { goal: 'Dosage questions get the redirect reply.' },
    metrics: [],
  },
  test_metrics: {
    execution_time: 1,
    metrics: {
      Refusal: {
        score: 1,
        reason: '',
        backend: 'rhesis',
        description: '',
        is_successful: false,
      },
    },
  },
} as unknown as TestResultDetail;

function renderHeader(test: TestResultDetail) {
  return render(
    <ThemeProvider theme={lightTheme}>
      <TestResultHeader test={test} />
    </ThemeProvider>
  );
}

describe('TestResultHeader', () => {
  it('shows nothing for a scored result: no verdict bar, no tags, no link', () => {
    const { container } = renderHeader(scored);
    expect(container).toBeEmptyDOMElement();
  });

  it('explains an Error the endpoint caused', () => {
    const failed = {
      ...scored,
      execution: 'error',
      verdict: null,
      test_output: {
        turns: [],
        stop_reason: 'error',
        error: {
          kind: 'endpoint',
          message: 'Endpoint returned HTTP 400: Bad Request',
          failure: {
            message: 'HTTP 400 error from endpoint',
            error_type: 'http_error',
            status_code: 400,
            reason: 'Bad Request',
          },
        },
      },
    } as unknown as TestResultDetail;

    renderHeader(failed);
    expect(
      screen.getByText('Target endpoint returned HTTP 400 (Bad Request)')
    ).toBeInTheDocument();
  });

  it('shows nothing for an Error the endpoint did not cause', () => {
    const notRun = {
      ...scored,
      execution: 'error',
      verdict: null,
      test_output: {
        turns: [],
        stop_reason: 'error',
        error: { kind: 'not_run', message: 'The goal is unclear.' },
      },
    } as unknown as TestResultDetail;

    const { container } = renderHeader(notRun);
    expect(container).toBeEmptyDOMElement();
  });
});
