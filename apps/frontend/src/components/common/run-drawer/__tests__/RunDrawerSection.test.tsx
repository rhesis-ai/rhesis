import React from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import RunDrawerSection from '../RunDrawerSection';

const renderSection = (collapse: boolean) => (
  <RunDrawerSection
    title="Endpoint"
    summary="Only endpoint"
    collapse={collapse}
  >
    <div>Picker</div>
  </RunDrawerSection>
);

const toggle = () => screen.getByRole('button', { name: /endpoint/i });

describe('RunDrawerSection collapse', () => {
  it('unfolds again when the collapse it applied is lifted', () => {
    const { rerender } = render(renderSection(true));
    expect(toggle()).toHaveAttribute('aria-expanded', 'false');

    rerender(renderSection(false));
    expect(toggle()).toHaveAttribute('aria-expanded', 'true');
  });

  it('leaves a section the user closed closed', async () => {
    const user = userEvent.setup();
    const { rerender } = render(renderSection(false));
    await user.click(toggle());
    expect(toggle()).toHaveAttribute('aria-expanded', 'false');

    rerender(renderSection(false));
    expect(toggle()).toHaveAttribute('aria-expanded', 'false');
  });
});

describe('RunDrawerSection pending', () => {
  function Harness({
    pending,
    collapse,
  }: {
    pending: boolean;
    collapse: boolean;
  }) {
    return (
      <RunDrawerSection
        title="Run against"
        pending={pending}
        collapse={collapse}
      >
        <div>fields</div>
      </RunDrawerSection>
    );
  }

  it('does not re-fold a section the user opened when pending flips', async () => {
    // A background refetch turns `pending` on and off again without the fold
    // itself changing. The effect wakes on `pending` too, and used to re-apply
    // the fold, shutting a section the reader had opened by hand.
    const pane = (pending: boolean) => (
      <RunDrawerSection
        title="Endpoint"
        summary="Only endpoint"
        collapse
        pending={pending}
      >
        <div>Picker</div>
      </RunDrawerSection>
    );
    const { rerender } = render(pane(false));
    expect(toggle()).toHaveAttribute('aria-expanded', 'false');

    await userEvent.click(toggle());
    expect(toggle()).toHaveAttribute('aria-expanded', 'true');

    rerender(pane(true));
    rerender(pane(false));
    expect(toggle()).toHaveAttribute('aria-expanded', 'true');
  });

  it('stays folded while what decides it is still loading', () => {
    render(<Harness pending collapse={false} />);

    // Open meanwhile, the section would show its fields and fold again the
    // moment the only endpoint arrived and got picked.
    expect(
      screen.getByRole('button', { name: /run against/i })
    ).toHaveAttribute('aria-expanded', 'false');
  });

  it('opens once there turns out to be a choice', () => {
    const { rerender } = render(<Harness pending collapse={false} />);
    rerender(<Harness pending={false} collapse={false} />);

    expect(
      screen.getByRole('button', { name: /run against/i })
    ).toHaveAttribute('aria-expanded', 'true');
  });

  it('stays folded when the choice was made for the user', () => {
    const { rerender } = render(<Harness pending collapse={false} />);
    rerender(<Harness pending={false} collapse />);

    expect(
      screen.getByRole('button', { name: /run against/i })
    ).toHaveAttribute('aria-expanded', 'false');
  });

  it('opens later if the choice comes back', () => {
    const { rerender } = render(<Harness pending collapse={false} />);
    rerender(<Harness pending={false} collapse />);
    rerender(<Harness pending={false} collapse={false} />);

    expect(
      screen.getByRole('button', { name: /run against/i })
    ).toHaveAttribute('aria-expanded', 'true');
  });

  it('mounts folded when the fold is already called for', () => {
    render(<Harness pending={false} collapse />);

    // Not open-then-fold: the initial state has to read `collapse` too, or the
    // section shows itself for a frame on its way to hiding.
    expect(
      screen.getByRole('button', { name: /run against/i })
    ).toHaveAttribute('aria-expanded', 'false');
  });
});
