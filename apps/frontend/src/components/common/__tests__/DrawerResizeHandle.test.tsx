import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom';
import { ThemeProvider } from '@mui/material/styles';
import lightTheme from '@/styles/theme';
import BaseDrawer from '../BaseDrawer';

function renderDrawer(props: Partial<React.ComponentProps<typeof BaseDrawer>>) {
  render(
    <ThemeProvider theme={lightTheme}>
      <BaseDrawer
        open
        onClose={jest.fn()}
        title="T"
        showHeader={false}
        {...props}
      >
        <div>content</div>
      </BaseDrawer>
    </ThemeProvider>
  );
}

describe('resizable BaseDrawer', () => {
  it('starts at its width and moves its edge with the arrow keys', () => {
    renderDrawer({ width: '75%', resizable: true });
    const handle = screen.getByRole('separator', { name: 'Resize drawer' });
    expect(handle).toHaveAttribute('aria-valuenow', '75');

    fireEvent.keyDown(handle, { key: 'ArrowLeft' });
    expect(handle).toHaveAttribute('aria-valuenow', '80');

    fireEvent.keyDown(handle, { key: 'ArrowRight' });
    fireEvent.keyDown(handle, { key: 'ArrowRight' });
    expect(handle).toHaveAttribute('aria-valuenow', '70');
  });

  it('keeps the width within its limits', () => {
    renderDrawer({ width: '93%', resizable: true });
    const handle = screen.getByRole('separator', { name: 'Resize drawer' });
    fireEvent.keyDown(handle, { key: 'ArrowLeft' });
    expect(handle).toHaveAttribute('aria-valuenow', '95');
  });

  it('has no handle unless asked for', () => {
    renderDrawer({ width: '75%' });
    expect(screen.queryByRole('separator')).not.toBeInTheDocument();
  });
});
