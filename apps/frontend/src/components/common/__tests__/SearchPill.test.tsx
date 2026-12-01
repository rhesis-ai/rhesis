import React from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import { ThemeProvider } from '@mui/material/styles';
import lightTheme from '@/styles/theme';
import SearchPill from '../SearchPill';

function renderPill(props: Partial<React.ComponentProps<typeof SearchPill>>) {
  const onChange = jest.fn();
  render(
    <ThemeProvider theme={lightTheme}>
      <SearchPill
        value=""
        onChange={onChange}
        placeholder="Search sources..."
        {...props}
      />
    </ThemeProvider>
  );
  return onChange;
}

describe('SearchPill', () => {
  it('offers no clear button while empty', () => {
    renderPill({});
    expect(screen.queryByLabelText('Clear search')).not.toBeInTheDocument();
  });

  it('clears the text and keeps the focus in the field', async () => {
    const onChange = renderPill({ value: 'Test ABC' });
    const user = userEvent.setup();

    // Hidden until hover or focus, which jsdom's styles don't apply.
    await user.click(screen.getByLabelText('Clear search'));

    expect(onChange).toHaveBeenCalledWith('');
    expect(
      screen.getByRole('textbox', { name: 'Search sources...' })
    ).toHaveFocus();
  });

  it('disables the field and offers no clear button when disabled', () => {
    renderPill({ value: 'Test ABC', disabled: true });

    expect(
      screen.getByRole('textbox', { name: 'Search sources...' })
    ).toBeDisabled();
    expect(screen.queryByLabelText('Clear search')).not.toBeInTheDocument();
  });
});
