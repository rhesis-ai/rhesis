import React from 'react';
import { render, screen, fireEvent, waitFor, within } from '@/test-utils';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import type { Project } from '@/utils/api-client/interfaces/project';
import ProjectTraceSettings from '../ProjectTraceSettings';

jest.mock('@/components/common/Can', () => ({
  useCan: () => true,
  useCanWithStatus: () => ({ allowed: true, loading: false }),
  Can: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  can: () => true,
}));

jest.mock('@/components/common/NotificationContext', () => ({
  useNotifications: () => ({ show: jest.fn() }),
}));

jest.mock('@/components/trace-settings/useOrganizationTraceSettings', () => ({
  useOrganizationTraceSettings: () => ({
    loading: false,
    retentionDays: 30,
    samplingRate: 0.5,
    maxRetentionDays: 90,
    defaultRetentionDays: 90,
    effectiveRetentionDays: 30,
    quietDefaultMinutes: 5,
    save: jest.fn(),
  }),
}));

const project = {
  id: 'project-1',
  name: 'Claims Assistant',
  attributes: {
    trace_metrics: ['m-1'],
    trace_sampling_rate: 0.25,
  },
} as unknown as Project;

describe('ProjectTraceSettings', () => {
  it('shows what the project inherits from its organization', async () => {
    const { container } = render(
      <ProjectTraceSettings project={project} onProjectUpdate={jest.fn()} />
    );

    expect(
      screen.getByRole('combobox', { name: 'Keep traces for' })
    ).toHaveTextContent('30 days (default)');
    expect(
      screen.getByRole('combobox', { name: 'Evaluation sampling' })
    ).toHaveTextContent('25% of traces');
    expect(
      screen.getByText(/Empty keeps the default of 5 minutes/)
    ).toBeInTheDocument();
    expect(await axe(container)).toHaveNoViolations();
  });

  it('shows and saves the project sampling rate', async () => {
    const onProjectUpdate = jest.fn().mockResolvedValue(true);
    render(
      <ProjectTraceSettings
        project={project}
        onProjectUpdate={onProjectUpdate}
      />
    );
    const select = screen.getByRole('combobox', {
      name: 'Evaluation sampling',
    });
    expect(select).toHaveTextContent('25% of traces');

    fireEvent.mouseDown(select);
    fireEvent.click(
      within(screen.getByRole('listbox')).getByText('10% of traces')
    );

    await waitFor(() =>
      expect(onProjectUpdate).toHaveBeenCalledWith({
        attributes: {
          trace_metrics: ['m-1'],
          trace_sampling_rate: 0.1,
        },
      })
    );
  });
});
