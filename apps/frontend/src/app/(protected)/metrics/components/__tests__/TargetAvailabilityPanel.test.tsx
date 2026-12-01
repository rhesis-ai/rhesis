import React from 'react';
import { render, screen, within } from '@/test-utils';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';

import TargetAvailabilityPanel, {
  availabilityText,
} from '../TargetAvailabilityPanel';
import type {
  EndpointTargetAvailability,
  TargetAvailabilityReport,
} from '@/utils/api-client/interfaces/metric';

const mockAnnounce = jest.fn();
jest.mock('@/components/common/LiveAnnouncer', () => ({
  useAnnounce: () => mockAnnounce,
}));

beforeEach(() => mockAnnounce.mockClear());

const SEEN: EndpointTargetAvailability = {
  endpoint_id: 'ep-1',
  name: 'Support API',
  availability: 'seen',
  traces: 30,
  recent_traces: 42,
};
const NOT_POSSIBLE: EndpointTargetAvailability = {
  endpoint_id: 'ep-2',
  name: 'Bare REST',
  availability: 'not_possible',
  traces: 0,
  recent_traces: 12,
  hint: 'Map tool_calls in the response mapping, or turn on trace context.',
};
const NOT_SEEN: EndpointTargetAvailability = {
  endpoint_id: 'ep-3',
  name: 'Quiet',
  availability: 'not_seen',
  traces: 0,
  recent_traces: 0,
  hint: 'If the endpoint makes them, map tool_calls in its response or send traces.',
};

function report(
  overrides: Partial<TargetAvailabilityReport> = {}
): TargetAvailabilityReport {
  return {
    since: '2026-11-24T00:00:00Z',
    endpoints: [SEEN, NOT_POSSIBLE, NOT_SEEN],
    more_endpoints: false,
    partial: false,
    ...overrides,
  };
}

function renderPanel(
  overrides: Partial<React.ComponentProps<typeof TargetAvailabilityPanel>> = {}
) {
  return render(
    <TargetAvailabilityPanel
      report={report()}
      stale={false}
      error={null}
      blocked={null}
      noProject={false}
      days={7}
      {...overrides}
    />
  );
}

function panel() {
  return screen.getByRole('region', { name: 'Reported by' });
}

describe('TargetAvailabilityPanel', () => {
  it('lists each endpoint with its status in words and how to get the rest', async () => {
    const { container } = renderPanel();

    const items = within(panel()).getAllByRole('listitem');
    expect(items).toHaveLength(3);
    expect(items[0]).toHaveTextContent(
      'Support APISeen in 30 of 42 recent traces'
    );
    expect(items[1]).toHaveTextContent(
      "Bare RESTCan't report it with its current settingsMap tool_calls"
    );
    expect(items[2]).toHaveTextContent('QuietNo recent traces yet');
    expect(mockAnnounce).toHaveBeenCalledWith('Reported by 1 of 3 endpoints.');
    expect(
      within(items[0]).getByRole('link', { name: 'Support API' })
    ).toHaveAttribute('href', '/endpoints/ep-1');
    expect(panel()).toHaveTextContent('from their traces of the last 7 days');
    expect(await axe(container)).toHaveNoViolations();
  });

  it('says when reading the traces ran out of time, and when more endpoints exist', async () => {
    const unread = { ...NOT_SEEN, recent_traces: null, hint: null };
    const { container } = renderPanel({
      report: report({
        partial: true,
        more_endpoints: true,
        endpoints: [NOT_POSSIBLE, unread],
      }),
    });

    expect(screen.getByTestId('target-availability-partial')).toHaveTextContent(
      "only what each endpoint's settings allow"
    );
    // Its traces weren't read: the row doesn't claim it has none.
    const items = within(panel()).getAllByRole('listitem');
    expect(items[1]).toHaveTextContent(
      'QuietIts settings allow it. Its traces took too long to check'
    );
    expect(items[1]).not.toHaveTextContent('No recent traces');
    expect(mockAnnounce).toHaveBeenCalledWith(
      "Reading the endpoints' traces took too long, so only their settings were checked."
    );
    expect(panel()).toHaveTextContent('Showing the first 2 endpoints by name.');
    expect(await axe(container)).toHaveNoViolations();
  });

  it('says when the project has no endpoints', async () => {
    const { container } = renderPanel({ report: report({ endpoints: [] }) });

    expect(panel()).toHaveTextContent('This project has no endpoints yet.');
    expect(await axe(container)).toHaveNoViolations();
  });

  it('shows an error', async () => {
    const { container } = renderPanel({
      report: undefined,
      error: new Error('API error: 500 - boom'),
    });

    expect(screen.getByTestId('target-availability-error')).toBeInTheDocument();
    expect(await axe(container)).toHaveNoViolations();
  });

  it('is busy while loading, and waits for a project and a complete target', async () => {
    const { container, rerender } = renderPanel({
      report: undefined,
      stale: true,
    });
    expect(panel()).toHaveAttribute('aria-busy', 'true');
    expect(screen.getByRole('status')).toHaveTextContent(
      'Checking the endpoints'
    );
    expect(await axe(container)).toHaveNoViolations();

    rerender(
      <TargetAvailabilityPanel
        report={undefined}
        stale={false}
        error={null}
        blocked={null}
        noProject
        days={7}
      />
    );
    expect(panel()).toHaveTextContent('No project is selected');
    expect(await axe(container)).toHaveNoViolations();
  });

  it('words a seen endpoint with one trace in the singular', () => {
    expect(availabilityText({ ...SEEN, traces: 1, recent_traces: 1 })).toBe(
      'Seen in 1 of 1 recent trace'
    );
    expect(availabilityText({ ...NOT_SEEN, recent_traces: 5 })).toBe(
      'Not seen in its 5 recent traces'
    );
  });
});
