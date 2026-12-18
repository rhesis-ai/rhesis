import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import '@testing-library/jest-dom';
import ReportTitle from '../ReportTitle';

describe('ReportTitle — Enter during IME composition', () => {
  it('submits on Enter only once the composition is over', () => {
    const onRename = jest.fn().mockResolvedValue(true);
    render(
      <ReportTitle title="Original" canRename={true} onRename={onRename} />
    );

    fireEvent.click(screen.getByRole('button', { name: 'Rename' }));
    const input = screen.getByLabelText('Title');
    fireEvent.change(input, { target: { value: 'にほんご' } });

    fireEvent.keyDown(input, { key: 'Enter', isComposing: true });
    expect(onRename).not.toHaveBeenCalled();

    // Safari: the confirming Enter arrives after composition has ended.
    fireEvent.keyDown(input, { key: 'Enter', keyCode: 229 });
    expect(onRename).not.toHaveBeenCalled();

    fireEvent.keyDown(input, { key: 'Enter' });
    expect(onRename).toHaveBeenCalledWith('にほんご');
  });
});
