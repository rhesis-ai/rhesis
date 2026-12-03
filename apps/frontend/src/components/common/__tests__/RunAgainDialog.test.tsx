import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import RunAgainDialog from '../RunAgainDialog';

const DESCRIPTION = "Start a new run with this run's settings.";

function renderDialog(
  props: Partial<React.ComponentProps<typeof RunAgainDialog>> = {}
) {
  const onRunAgain = jest.fn().mockResolvedValue(undefined);
  const onClose = jest.fn();
  const utils = render(
    <RunAgainDialog
      open
      onClose={onClose}
      description={DESCRIPTION}
      usesExperiment={false}
      onRunAgain={onRunAgain}
      {...props}
    />
  );
  return { ...utils, onRunAgain, onClose };
}

describe('RunAgainDialog', () => {
  it('runs the same tests again in one step', async () => {
    const { onRunAgain, onClose } = renderDialog();

    const dialog = screen.getByRole('dialog');
    expect(dialog).toHaveAccessibleName('Run again');
    expect(dialog).toHaveAccessibleDescription(DESCRIPTION);
    expect(screen.queryByText('Parameter versions')).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Run again' }));

    expect(onRunAgain).toHaveBeenCalledWith({ failures_only: false });
    await waitFor(() => expect(onClose).toHaveBeenCalled());
  });

  it('sends only failures and the current versions when chosen', async () => {
    const { onRunAgain, container } = renderDialog({ usesExperiment: true });
    expect(await axe(container)).toHaveNoViolations();

    await userEvent.click(
      screen.getByRole('checkbox', { name: 'Only failed and errored tests' })
    );
    expect(
      screen.getByRole('radio', { name: 'The ones this run used' })
    ).toBeChecked();
    await userEvent.click(
      screen.getByRole('radio', { name: 'The current ones' })
    );
    await userEvent.click(screen.getByRole('button', { name: 'Run again' }));

    expect(onRunAgain).toHaveBeenCalledWith({
      failures_only: true,
      parameter_versions: 'current',
    });
  });

  it("shows the API's reason and stays open when the run can't start", async () => {
    const onRunAgain = jest
      .fn()
      .mockRejectedValue(
        new Error('API error: 422 - This run has no failed or errored tests.')
      );
    const { onClose } = renderDialog({ onRunAgain });

    await userEvent.click(screen.getByRole('button', { name: 'Run again' }));

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'This run has no failed or errored tests.'
    );
    expect(onClose).not.toHaveBeenCalled();
  });

  it('offers the full settings only when asked to', async () => {
    const onChangeSettings = jest.fn();
    renderDialog({ onChangeSettings });

    await userEvent.click(
      screen.getByRole('button', { name: 'Change settings' })
    );

    expect(onChangeSettings).toHaveBeenCalled();
  });
});
