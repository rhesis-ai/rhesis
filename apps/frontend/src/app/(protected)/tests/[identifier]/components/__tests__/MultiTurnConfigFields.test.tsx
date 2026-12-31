import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import '@testing-library/jest-dom';
import MultiTurnConfigFields, {
  createMultiTurnDraft,
  type MultiTurnDraft,
} from '../MultiTurnConfigFields';

let draft: MultiTurnDraft;

function Editor({ minTurns }: { minTurns?: number }) {
  const [value, setValue] = React.useState(() =>
    createMultiTurnDraft({ goal: 'g', max_turns: 10, min_turns: minTurns })
  );
  draft = value;
  return <MultiTurnConfigFields draft={value} setDraft={setValue} isEditing />;
}

const moveSlider = (index: number, value: number) =>
  fireEvent.change(screen.getAllByRole('slider')[index], { target: { value } });

describe('turn configuration', () => {
  it('shows a test without a minimum as ending from the first turn', () => {
    render(<Editor />);
    expect(screen.getByText('Min: 1')).toBeInTheDocument();
  });

  it('leaves an unset minimum unset when only the maximum moves', () => {
    render(<Editor />);
    moveSlider(1, 20);
    expect(draft).toMatchObject({ max_turns: 20 });
    expect(draft.min_turns).toBeUndefined();
  });

  it('saves a minimum once it is moved', () => {
    render(<Editor />);
    moveSlider(0, 4);
    expect(draft).toMatchObject({ min_turns: 4, max_turns: 10 });
  });
});
