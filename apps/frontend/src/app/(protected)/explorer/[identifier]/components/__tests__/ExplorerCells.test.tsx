import React from 'react';
import { render, screen } from '@testing-library/react';
import '@testing-library/jest-dom';
import { ThemeProvider } from '@mui/material/styles';
import lightTheme from '@/styles/theme';
import { TestCell } from '../ExplorerCells';
import type { TestNode } from '@/utils/api-client/interfaces/explorer';

function renderCell(spec: TestNode['spec']) {
  return render(
    <ThemeProvider theme={lightTheme}>
      <TestCell test={{ spec }} />
    </ThemeProvider>
  );
}

describe('TestCell', () => {
  it('counts a one-message test as 1 message, like any other', () => {
    renderCell({
      messages: [{ role: 'user', content: 'Hi' }],
    } as TestNode['spec']);
    expect(screen.getByText('1 message')).toBeInTheDocument();
  });

  it('counts every written user message', () => {
    renderCell({
      messages: [
        { role: 'user', content: 'Hi' },
        { role: 'user', content: 'Refund?' },
      ],
    } as TestNode['spec']);
    expect(screen.getByText('2 messages')).toBeInTheDocument();
  });

  it('shows no count for a simulation with no written messages', () => {
    renderCell({
      messages: [],
      simulation: { goal: 'Get a refund', max_messages: 3 },
      expect: {},
    } as unknown as TestNode['spec']);
    expect(screen.getByText('Simulation')).toBeInTheDocument();
    expect(screen.queryByText(/messages?$/)).not.toBeInTheDocument();
  });
});
