import React from 'react';
import { render, screen } from '@testing-library/react';
import '@testing-library/jest-dom';
import { ThemeProvider, createTheme } from '@mui/material/styles';
import { lightTheme } from '@/styles/theme';
import { MetricRow, ResultMetrics, metricCounts } from '../ComparisonView';
import type {
  MetricResult,
  TestResultDetail,
} from '@/utils/api-client/interfaces/test-results';

const notApplicable = {
  score: null,
  is_successful: null,
  not_applicable: true,
  reason: 'The test has no expected response.',
} as unknown as MetricResult;

describe('metricCounts', () => {
  it('leaves not applicable metrics out of passed and total', () => {
    const counts = metricCounts({
      Relevance: { is_successful: true } as MetricResult,
      Tone: { is_successful: false } as MetricResult,
      'Exact Match': notApplicable,
    });

    expect(counts).toEqual({ passed: 1, total: 2 });
  });

  it('counts nothing when there are no metrics', () => {
    expect(metricCounts(undefined)).toEqual({ passed: 0, total: 0 });
  });
});

describe('MetricRow', () => {
  it('shows a not applicable metric as such, with its reason', () => {
    render(
      <ThemeProvider theme={createTheme()}>
        <MetricRow metricName="Exact Match" result={notApplicable} />
      </ThemeProvider>
    );

    expect(screen.getByLabelText('Not applicable')).toBeInTheDocument();
    expect(
      screen.getByText('Not applicable: The test has no expected response.')
    ).toBeInTheDocument();
  });
});

describe('ResultMetrics', () => {
  it("shows every metric of the result under its test's requirement", () => {
    const passed = { is_successful: true, reason: 'ok' } as MetricResult;
    const result = {
      test: { requirement: { name: 'Refunds once' } },
      test_metrics: { metrics: { 'One refund': passed, Polite: passed } },
    } as unknown as TestResultDetail;
    render(
      <ThemeProvider theme={lightTheme}>
        <ResultMetrics result={result} />
      </ThemeProvider>
    );

    expect(screen.getByText('Refunds once')).toBeInTheDocument();
    expect(screen.getByText('2/2')).toBeInTheDocument();
    expect(screen.getByText('One refund')).toBeInTheDocument();
    expect(screen.getByText('Polite')).toBeInTheDocument();
  });
});
