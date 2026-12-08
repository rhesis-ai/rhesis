import React from 'react';
import { fireEvent, render, screen } from '@/test-utils';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import { UseSavedTargetButton } from '../SavedTargetParts';
import type { SavedTarget } from '@/utils/api-client/interfaces/saved-target';

const LONG_SUMMARY =
  'each tool call named `issue_refund` or `cancel_order` inside `billing_agent` where `rhesis.reported.metadata.channel` is not `internal`';

const target = {
  id: 't-1',
  name: 'Refund and cancellation tool calls in billing_agent outside internal test chats',
  target: { on: 'tool_call' },
  target_summary: LONG_SUMMARY,
  metric_count: 3,
} as unknown as SavedTarget;

describe('UseSavedTargetButton', () => {
  it('cuts a long name and summary to one line each and shows the full text on focus', async () => {
    const { baseElement } = render(
      <UseSavedTargetButton
        targets={[target]}
        onPick={jest.fn()}
        offered={['tool_call']}
      />
    );

    fireEvent.click(
      screen.getByRole('button', { name: /use a saved target/i })
    );

    const option = await screen.findByRole('menuitem');
    fireEvent.focus(option);
    const tooltip = await screen.findByRole('tooltip');
    expect(tooltip).toHaveTextContent('issue_refund or cancel_order');
    expect(tooltip).toHaveTextContent(target.name);
    expect(tooltip).toHaveTextContent('used by 3 metrics');
    expect(tooltip.textContent).not.toContain('`');
    expect(option).toHaveAccessibleDescription(tooltip.textContent ?? '');
    expect(option.querySelectorAll('.MuiTypography-noWrap')).toHaveLength(2);
    // A bare component has no page landmarks to sit in.
    expect(
      await axe(baseElement, { rules: { region: { enabled: false } } })
    ).toHaveNoViolations();
  });
});
