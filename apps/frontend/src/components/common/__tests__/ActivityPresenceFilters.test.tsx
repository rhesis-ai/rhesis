import React from 'react';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import { ThemeProvider } from '@mui/material/styles';
import lightTheme from '@/styles/theme';
import ActivityPresenceFiltersSection from '../ActivityPresenceFilters';

function renderFilters() {
  const onChange = jest.fn();
  render(
    <ThemeProvider theme={lightTheme}>
      <ActivityPresenceFiltersSection
        values={{ tags: 'without', comments: 'with', tasks: 'all' }}
        onChange={onChange}
      />
    </ThemeProvider>
  );
  return onChange;
}

/** The row's segmented control, found from its label. */
function row(label: string) {
  const text = screen.getByText(label);
  const container = text.parentElement;
  if (!container) throw new Error(`No row for ${label}`);
  return within(container);
}

describe('ActivityPresenceFiltersSection', () => {
  it('marks each row’s chosen option as pressed', () => {
    renderFilters();
    expect(
      row('Tags').getByRole('button', { name: 'Without' })
    ).toHaveAttribute('aria-pressed', 'true');
    expect(
      row('Comments').getByRole('button', { name: 'With' })
    ).toHaveAttribute('aria-pressed', 'true');
    expect(row('Tasks').getByRole('button', { name: 'All' })).toHaveAttribute(
      'aria-pressed',
      'true'
    );
  });

  it('reports a new choice for that row only', async () => {
    const onChange = renderFilters();
    await userEvent
      .setup()
      .click(row('Tasks').getByRole('button', { name: 'With' }));

    expect(onChange).toHaveBeenCalledWith({
      tags: 'without',
      comments: 'with',
      tasks: 'with',
    });
  });
});
