import React from 'react';
import { fireEvent, render, screen } from '@/test-utils';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import SegmentedControl from '@/components/common/SegmentedControl';

const SEGMENTS = [
  { value: 'turn', label: 'Each turn' },
  { value: 'conversation', label: 'The whole conversation' },
];

function Harness({ onChange }: { onChange: (value: string) => void }) {
  const [value, setValue] = React.useState('turn');
  return (
    <>
      <span id="question">What should this metric judge?</span>
      <SegmentedControl
        labelledBy="question"
        segments={SEGMENTS}
        value={value}
        onChange={next => {
          setValue(next);
          onChange(next);
        }}
      />
    </>
  );
}

describe('SegmentedControl', () => {
  it('is a named group whose chosen segment is pressed', async () => {
    const { container } = render(<Harness onChange={jest.fn()} />);
    expect(
      screen.getByRole('group', { name: 'What should this metric judge?' })
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Each turn' })).toHaveAttribute(
      'aria-pressed',
      'true'
    );
    expect(await axe(container)).toHaveNoViolations();
  });

  it('chooses another segment, and keeps the chosen one when pressed again', () => {
    const onChange = jest.fn();
    render(<Harness onChange={onChange} />);
    fireEvent.click(
      screen.getByRole('button', { name: 'The whole conversation' })
    );
    expect(onChange).toHaveBeenLastCalledWith('conversation');
    fireEvent.click(
      screen.getByRole('button', { name: 'The whole conversation' })
    );
    expect(onChange).toHaveBeenCalledTimes(1);
    expect(
      screen.getByRole('button', { name: 'The whole conversation' })
    ).toHaveAttribute('aria-pressed', 'true');
  });
});
