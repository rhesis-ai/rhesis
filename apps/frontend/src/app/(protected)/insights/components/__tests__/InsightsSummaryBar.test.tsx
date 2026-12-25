import React from 'react';
import { render, screen } from '@testing-library/react';
import '@testing-library/jest-dom';
import InsightsSummaryBar from '../InsightsSummaryBar';

describe('InsightsSummaryBar', () => {
  it('shows test results wording', () => {
    render(
      <InsightsSummaryBar
        summary={{ total: 20, passed: 10, failed: 10, pass_rate: 50 }}
        endpointName="Insurance Chatbot"
      />
    );

    expect(screen.getByText(/50\.0%/)).toBeInTheDocument();
    expect(
      screen.getByText(
        /\(10\/20 test results passed, 10\/20 failed\) · Insurance Chatbot/
      )
    ).toBeInTheDocument();
  });

  it('omits the failed clause when nothing failed', () => {
    render(
      <InsightsSummaryBar
        summary={{ total: 10, passed: 10, failed: 0, pass_rate: 100 }}
      />
    );

    expect(
      screen.getByText(/\(10\/10 test results passed\)/)
    ).toBeInTheDocument();
    expect(screen.queryByText(/failed/)).not.toBeInTheDocument();
  });

  it('says there is no data when nothing was judged', () => {
    render(
      <InsightsSummaryBar
        summary={{ total: 0, passed: 0, failed: 0, pass_rate: null }}
        endpointName="Insurance Chatbot"
      />
    );

    expect(screen.getByText('No data')).toBeInTheDocument();
    expect(screen.getByText(/Insurance Chatbot/)).toBeInTheDocument();
    expect(screen.queryByText(/%/)).not.toBeInTheDocument();
    expect(
      screen.getByRole('progressbar', { name: 'Pass rate' })
    ).toHaveAttribute('aria-valuetext', 'No data');
  });

  it('still shows 0% when everything failed', () => {
    render(
      <InsightsSummaryBar
        summary={{ total: 2, passed: 0, failed: 2, pass_rate: 0 }}
      />
    );

    expect(screen.getByText('0.0%')).toBeInTheDocument();
    expect(screen.queryByText('No data')).not.toBeInTheDocument();
    expect(
      screen.getByRole('progressbar', { name: 'Pass rate' })
    ).not.toHaveAttribute('aria-valuetext');
  });
});
