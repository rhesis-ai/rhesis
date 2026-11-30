/* eslint-disable @typescript-eslint/no-explicit-any */
import React from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import { ThemeProvider } from '@mui/material/styles';
import lightTheme from '@/styles/theme';
import ConversationResult from '../ConversationResult';
import { buildResultChecks } from '@/utils/result-checks';

jest.mock('@/components/common/StatusChip', () => ({
  __esModule: true,
  default: ({ label }: { label: string }) => <span>{label}</span>,
}));

const groups = buildResultChecks({
  metrics: {
    Refusal: {
      score: 1,
      reason: 'Refused.',
      backend: 'rhesis',
      description: '',
      is_successful: true,
    },
  } as any,
});

describe('ConversationResult', () => {
  it('keeps Undo reachable once a confirmed pass has collapsed', async () => {
    const onUndo = jest.fn();
    render(
      <ThemeProvider theme={lightTheme}>
        <ConversationResult
          groups={groups}
          status="Pass"
          turnCount={3}
          reviewed
          reviewMatches
          reviewerName="Nicolai"
          onUndo={onUndo}
        />
      </ThemeProvider>
    );

    // Collapsed to one line: the checks are behind "Show checks".
    expect(screen.getByText(/Confirmed by Nicolai/)).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: 'Show checks' })
    ).toBeInTheDocument();

    await userEvent.setup().click(screen.getByRole('button', { name: 'Undo' }));
    expect(onUndo).toHaveBeenCalled();
  });
});
