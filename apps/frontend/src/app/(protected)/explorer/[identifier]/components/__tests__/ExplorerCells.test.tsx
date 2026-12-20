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
  it('counts a one-turn test as 1 turn, like any other', () => {
    renderCell({ turns: [{ input: 'Hi' }] } as TestNode['spec']);
    expect(screen.getByText('1 turn')).toBeInTheDocument();
  });

  it('counts every written turn', () => {
    renderCell({
      turns: [{ input: 'Hi' }, { input: 'Refund?' }],
    } as TestNode['spec']);
    expect(screen.getByText('2 turns')).toBeInTheDocument();
  });

  it('shows no count for a simulation with no written turns', () => {
    renderCell({
      turns: [],
      simulation: { max_turns: 3 },
      expect: { goal: 'Get a refund' },
    } as unknown as TestNode['spec']);
    expect(screen.queryByText(/turns?$/)).not.toBeInTheDocument();
  });
});
