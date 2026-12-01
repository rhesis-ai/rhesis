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
