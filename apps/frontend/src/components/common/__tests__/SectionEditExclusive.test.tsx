import React from 'react';
import { render, screen } from '@testing-library/react';
import '@testing-library/jest-dom';
import { ThemeProvider } from '@mui/material/styles';
import lightTheme from '@/styles/theme';
import {
  SectionEditButton,
  SectionSaveCancelActions,
} from '../SectionCardActions';

/** Two sections on one page: A can be put in edit mode, B only shows Edit. */
function Page({ aEditing }: { aEditing: boolean }) {
  return (
    <ThemeProvider theme={lightTheme}>
      {aEditing ? (
        <SectionSaveCancelActions onSave={jest.fn()} onCancel={jest.fn()} />
      ) : (
        <SectionEditButton onClick={jest.fn()} />
      )}
      <SectionEditButton onClick={jest.fn()} />
    </ThemeProvider>
  );
}

describe('editing one section at a time', () => {
  it('disables the other sections’ Edit while one is open', () => {
    render(<Page aEditing />);
    expect(screen.getByRole('button', { name: 'Edit' })).toBeDisabled();
  });

  it('enables every Edit again once that section closes', () => {
    const { rerender } = render(<Page aEditing />);
    rerender(<Page aEditing={false} />);

    for (const edit of screen.getAllByRole('button', { name: 'Edit' })) {
      expect(edit).toBeEnabled();
    }
  });
});
