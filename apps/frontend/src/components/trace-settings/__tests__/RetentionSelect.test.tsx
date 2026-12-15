import React from 'react';
import { render, screen, fireEvent, waitFor, within } from '@/test-utils';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import RetentionSelect from '../RetentionSelect';

const previewTraceRetention = jest.fn();
jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getOrganizationsClient: () => ({ previewTraceRetention }),
  })),
}));

const mockShow = jest.fn();
jest.mock('@/components/common/NotificationContext', () => ({
  useNotifications: () => ({ show: mockShow }),
}));

function renderSelect(onSave: jest.Mock, value: number | null = null) {
  return render(
    <>
      <span id="retention-label">Keep traces for</span>
      <RetentionSelect
        labelId="retention-label"
        value={value}
        inheritLabel="Organization default"
        inheritDetail="90 days"
        inherited={90}
        ceiling={90}
        projectId="project-1"
        scopeName="Claims Assistant"
        onSave={onSave}
      />
    </>
  );
}

function choose(option: string) {
  fireEvent.mouseDown(
    screen.getByRole('combobox', { name: 'Keep traces for' })
  );
  fireEvent.click(within(screen.getByRole('listbox')).getByText(option));
}

describe('RetentionSelect', () => {
  beforeEach(() => jest.clearAllMocks());

  it('asks before a shorter window, with the traces it would delete', async () => {
    previewTraceRetention.mockResolvedValue(41_200);
    const onSave = jest.fn().mockResolvedValue(undefined);
    const { baseElement } = renderSelect(onSave);

    choose('30 days');

    const dialog = await screen.findByRole('alertdialog');
    expect(previewTraceRetention).toHaveBeenCalledWith(30, 'project-1');
    expect(dialog).toHaveTextContent('About 41,200 traces in Claims Assistant');
    expect(onSave).not.toHaveBeenCalled();
    expect(await axe(baseElement)).toHaveNoViolations();

    fireEvent.click(
      within(dialog).getByRole('button', { name: 'Delete older traces' })
    );
    await waitFor(() => expect(onSave).toHaveBeenCalledWith(30));
  });

  it('saves straight away when nothing would be deleted', async () => {
    previewTraceRetention.mockResolvedValue(0);
    const onSave = jest.fn().mockResolvedValue(undefined);
    renderSelect(onSave);

    choose('30 days');

    await waitFor(() => expect(onSave).toHaveBeenCalledWith(30));
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
  });

  it('saves a longer window without asking', async () => {
    const onSave = jest.fn().mockResolvedValue(undefined);
    renderSelect(onSave, 30);

    choose('Organization default');

    await waitFor(() => expect(onSave).toHaveBeenCalledWith(null));
    expect(previewTraceRetention).not.toHaveBeenCalled();
  });
});
