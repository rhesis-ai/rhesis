import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import {
  PROJECT_DEFAULT_COPY,
  ProjectDefaultSection,
} from '../ProjectDefaultSection';
import type { MetricDetail } from '@/utils/api-client/interfaces/metric';

const mockUpdateMetric = jest.fn();
const mockGetMetric = jest.fn();

jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getMetricsClient: () => ({
      updateMetric: mockUpdateMetric,
      getMetric: mockGetMetric,
    }),
  })),
}));

jest.mock('@/components/common/NotificationContext', () => ({
  useNotifications: () => ({ show: jest.fn() }),
}));

function metric(overrides: Partial<MetricDetail> = {}): MetricDetail {
  return {
    id: 'metric-1',
    name: 'Goal Achievement',
    project_default: true,
    ...overrides,
  } as MetricDetail;
}

describe('ProjectDefaultSection', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    mockGetMetric.mockResolvedValue(metric({ project_default: false }));
  });

  it('says whether the metric is a project default', async () => {
    const { container } = render(
      <ProjectDefaultSection metric={metric()} editable onSaved={jest.fn()} />
    );

    expect(screen.getByText(PROJECT_DEFAULT_COPY.ON)).toBeInTheDocument();
    expect(screen.getByText(PROJECT_DEFAULT_COPY.HINT_ON)).toBeInTheDocument();
    expect(await axe(container)).toHaveNoViolations();
  });

  it('turns the default off', async () => {
    const onSaved = jest.fn();
    const { container } = render(
      <ProjectDefaultSection metric={metric()} editable onSaved={onSaved} />
    );

    fireEvent.click(screen.getByRole('button', { name: /edit/i }));
    const toggle = screen.getByRole('switch', {
      name: PROJECT_DEFAULT_COPY.TITLE,
    });
    expect(toggle).toBeChecked();
    expect(await axe(container)).toHaveNoViolations();
    fireEvent.click(toggle);
    expect(screen.getByText(PROJECT_DEFAULT_COPY.HINT_OFF)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /save/i }));

    await waitFor(() =>
      expect(mockUpdateMetric).toHaveBeenCalledWith('metric-1', {
        project_default: false,
      })
    );
    await waitFor(() =>
      expect(onSaved).toHaveBeenCalledWith(
        expect.objectContaining({ project_default: false })
      )
    );
  });

  it('offers no edit without the right to change metrics', () => {
    render(
      <ProjectDefaultSection
        metric={metric()}
        editable={false}
        onSaved={jest.fn()}
      />
    );

    expect(
      screen.queryByRole('button', { name: /edit/i })
    ).not.toBeInTheDocument();
  });
});
