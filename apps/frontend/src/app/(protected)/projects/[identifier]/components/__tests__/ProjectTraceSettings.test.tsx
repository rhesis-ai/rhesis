import React from 'react';
import { render, screen, fireEvent, waitFor, within } from '@/test-utils';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import type { Project } from '@/utils/api-client/interfaces/project';
import ProjectTraceSettings from '../ProjectTraceSettings';

let mockCanUpdate = true;
let mockMaxEvaluationSeconds: number | null = 3600;

jest.mock('@/components/common/Can', () => ({
  useCan: () => mockCanUpdate,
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
    evaluationDefaultSeconds: 600,
    maxEvaluationSeconds: mockMaxEvaluationSeconds,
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

describe('Project evaluation timeout', () => {
  beforeEach(() => {
    mockCanUpdate = true;
    mockMaxEvaluationSeconds = 3600;
  });

  afterEach(() => {
    mockCanUpdate = true;
    mockMaxEvaluationSeconds = 3600;
  });

  it('displays the inherited default', () => {
    render(
      <ProjectTraceSettings project={project} onProjectUpdate={jest.fn()} />
    );

    const input = screen.getByRole('spinbutton', {
      name: 'Evaluation timeout',
    });

    expect(input).toHaveValue(null);
    expect(input).toHaveAttribute('placeholder', '600 (default)');
    expect(screen.getByText('Maximum: 3600 seconds')).toBeInTheDocument();
  });

  it('displays a saved project timeout', () => {
    const configuredProject = {
      ...project,
      attributes: {
        ...project.attributes,
        evaluation_timeout: 1200,
      },
    };

    render(
      <ProjectTraceSettings
        project={configuredProject}
        onProjectUpdate={jest.fn()}
      />
    );

    expect(
      screen.getByRole('spinbutton', { name: 'Evaluation timeout' })
    ).toHaveValue(1200);
  });

  it('saves a timeout and preserves other project attributes', async () => {
    const onProjectUpdate = jest.fn().mockResolvedValue(true);

    render(
      <ProjectTraceSettings
        project={project}
        onProjectUpdate={onProjectUpdate}
      />
    );

    const input = screen.getByRole('spinbutton', {
      name: 'Evaluation timeout',
    });

    fireEvent.change(input, { target: { value: '1200' } });
    fireEvent.blur(input);

    await waitFor(() =>
      expect(onProjectUpdate).toHaveBeenCalledWith({
        attributes: {
          ...project.attributes,
          evaluation_timeout: 1200,
        },
      })
    );
  });

  it('removes the override when the input is cleared', async () => {
    const onProjectUpdate = jest.fn().mockResolvedValue(true);
    const configuredProject = {
      ...project,
      attributes: {
        ...project.attributes,
        evaluation_timeout: 1200,
      },
    };

    render(
      <ProjectTraceSettings
        project={configuredProject}
        onProjectUpdate={onProjectUpdate}
      />
    );

    const input = screen.getByRole('spinbutton', {
      name: 'Evaluation timeout',
    });

    fireEvent.change(input, { target: { value: '' } });
    fireEvent.blur(input);

    await waitFor(() =>
      expect(onProjectUpdate).toHaveBeenCalledWith({
        attributes: project.attributes,
      })
    );
  });

  it.each(['0', '-1', '1.5', '3601'])(
    'does not save an invalid timeout of %s',
    value => {
      const onProjectUpdate = jest.fn();

      render(
        <ProjectTraceSettings
          project={project}
          onProjectUpdate={onProjectUpdate}
        />
      );

      const input = screen.getByRole('spinbutton', {
        name: 'Evaluation timeout',
      });

      fireEvent.change(input, { target: { value } });
      fireEvent.blur(input);

      expect(onProjectUpdate).not.toHaveBeenCalled();
      expect(
        screen.getByText('Enter a whole number between 1 and 3600 seconds.')
      ).toBeInTheDocument();
    }
  );

  it('restores the previous timeout when saving fails', async () => {
    const onProjectUpdate = jest.fn().mockResolvedValue(false);
    const configuredProject = {
      ...project,
      attributes: {
        ...project.attributes,
        evaluation_timeout: 1200,
      },
    };

    render(
      <ProjectTraceSettings
        project={configuredProject}
        onProjectUpdate={onProjectUpdate}
      />
    );

    const input = screen.getByRole('spinbutton', {
      name: 'Evaluation timeout',
    });

    fireEvent.change(input, { target: { value: '1800' } });
    fireEvent.blur(input);

    await waitFor(() => expect(input).toHaveValue(1200));
  });

  it('disables editing without update permission', () => {
    mockCanUpdate = false;

    render(
      <ProjectTraceSettings project={project} onProjectUpdate={jest.fn()} />
    );

    expect(
      screen.getByRole('spinbutton', { name: 'Evaluation timeout' })
    ).toBeDisabled();
  });

  it('disables editing when the server ceiling is unavailable', () => {
    mockMaxEvaluationSeconds = null;

    render(
      <ProjectTraceSettings project={project} onProjectUpdate={jest.fn()} />
    );

    expect(
      screen.getByRole('spinbutton', { name: 'Evaluation timeout' })
    ).toBeDisabled();
  });

  it('displays the effective timeout when the server ceiling is lowered', () => {
    mockMaxEvaluationSeconds = 900;

    const configuredProject = {
      ...project,
      attributes: {
        ...project.attributes,
        evaluation_timeout: 1200,
      },
    };

    render(
      <ProjectTraceSettings
        project={configuredProject}
        onProjectUpdate={jest.fn()}
      />
    );

    expect(
      screen.getByRole('spinbutton', { name: 'Evaluation timeout' })
    ).toHaveValue(900);
  });
});
