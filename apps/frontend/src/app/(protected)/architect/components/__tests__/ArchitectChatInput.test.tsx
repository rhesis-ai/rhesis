import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import '@testing-library/jest-dom';
import ArchitectChatInput from '../ArchitectChatInput';

describe('ArchitectChatInput — Enter during IME composition', () => {
  it('sends on Enter only once the composition is over', () => {
    const onSend = jest.fn();
    render(<ArchitectChatInput onSend={onSend} />);
    const input = screen.getByRole('textbox');
    fireEvent.change(input, { target: { value: 'にほんご' } });

    fireEvent.keyDown(input, { key: 'Enter', isComposing: true });
    expect(onSend).not.toHaveBeenCalled();

    // Safari: the confirming Enter arrives after composition has ended.
    fireEvent.keyDown(input, { key: 'Enter', keyCode: 229 });
    expect(onSend).not.toHaveBeenCalled();

    fireEvent.keyDown(input, { key: 'Enter' });
    expect(onSend).toHaveBeenCalledWith('にほんご', undefined);
  });
});
