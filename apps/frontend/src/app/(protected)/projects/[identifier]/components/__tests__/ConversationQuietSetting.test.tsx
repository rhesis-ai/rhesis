import React from 'react';
import { render, screen, fireEvent, waitFor } from '@/test-utils';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';

import ConversationQuietSetting from '../ConversationQuietSetting';

const mockShow = jest.fn();
jest.mock('@/components/common/NotificationContext', () => ({
  useNotifications: () => ({ show: mockShow }),
}));
import type { Project } from '@/utils/api-client/interfaces/project';

const project = {
  id: 'project-1',
  name: 'P',
  attributes: { trace_metrics: ['m-1'] },
} as unknown as Project;

describe('ConversationQuietSetting', () => {
  it('saves the quiet period in seconds next to the trace metrics', async () => {
    const onProjectUpdate = jest.fn().mockResolvedValue(true);
    const { container } = render(
      <ConversationQuietSetting
        project={project}
        onProjectUpdate={onProjectUpdate}
      />
    );
    expect(await axe(container)).toHaveNoViolations();

    const field = screen.getByLabelText(
      'Judge a conversation after it is quiet for'
    );
    fireEvent.change(field, { target: { value: '2' } });
    fireEvent.blur(field);

    await waitFor(() =>
      expect(onProjectUpdate).toHaveBeenCalledWith({
        attributes: { trace_metrics: ['m-1'], conversation_quiet_seconds: 120 },
      })
    );
  });

  it('refuses a period out of range and says why', async () => {
    const onProjectUpdate = jest.fn();
    const { container } = render(
      <ConversationQuietSetting
        project={project}
        onProjectUpdate={onProjectUpdate}
      />
    );
    const field = screen.getByLabelText(
      'Judge a conversation after it is quiet for'
    );
    fireEvent.change(field, { target: { value: '0' } });
    fireEvent.blur(field);

    expect(screen.getByText('Between 1 and 60 minutes.')).toBeInTheDocument();
    expect(onProjectUpdate).not.toHaveBeenCalled();
    expect(await axe(container)).toHaveNoViolations();
  });

  it('shows the stored period and clears it back to the default', async () => {
    const onProjectUpdate = jest.fn().mockResolvedValue(true);
    render(
      <ConversationQuietSetting
        project={
          {
            ...project,
            attributes: { conversation_quiet_seconds: 86_400 },
          } as Project
        }
        onProjectUpdate={onProjectUpdate}
      />
    );
    const field = screen.getByLabelText(
      'Judge a conversation after it is quiet for'
    );
    // Shown as the backend clamps it.
    expect(field).toHaveValue(60);

    fireEvent.change(field, { target: { value: '' } });
    fireEvent.blur(field);
    await waitFor(() =>
      expect(onProjectUpdate).toHaveBeenCalledWith({ attributes: {} })
    );
  });
});
