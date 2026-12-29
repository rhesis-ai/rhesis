import React from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import SpanTreeView from '../SpanTreeView';
import type { SpanNode } from '@/utils/api-client/interfaces/telemetry';

function span(overrides: Partial<SpanNode>): SpanNode {
  return {
    span_id: 'root',
    span_name: 'agent.run',
    span_kind: 'INTERNAL',
    span_type: 'span',
    start_time: '2026-01-01T12:00:00.000Z',
    end_time: '2026-01-01T12:00:01.000Z',
    duration_ms: 1000,
    status_code: 'OK',
    attributes: {},
    events: [],
    children: [],
    ...overrides,
  } as SpanNode;
}

describe('SpanTreeView keyboard access', () => {
  it('selects a span with the keyboard', async () => {
    const user = userEvent.setup();
    const onSpanSelect = jest.fn();
    const child = span({ span_id: 'child', span_name: 'tool.call' });
    const root = span({ children: [child] });

    render(
      <SpanTreeView
        spans={[root]}
        selectedSpan={null}
        onSpanSelect={onSpanSelect}
      />
    );

    const buttons = screen
      .getAllByRole('button', { pressed: false })
      .filter(b => b.textContent?.includes('tool.call'));
    expect(buttons).toHaveLength(1);

    buttons[0].focus();
    await user.keyboard('{Enter}');

    expect(onSpanSelect).toHaveBeenCalledTimes(1);
    expect(onSpanSelect).toHaveBeenCalledWith(child);
  });

  it('marks the selected span as pressed', () => {
    const root = span({});
    render(
      <SpanTreeView
        spans={[root]}
        selectedSpan={root}
        onSpanSelect={jest.fn()}
      />
    );
    expect(screen.getByRole('button', { pressed: true })).toHaveTextContent(
      'agent.run'
    );
  });
});

describe('SpanTreeView conversation turns', () => {
  const turn = (id: string, start: string, end: string, ms: number) =>
    span({ span_id: id, start_time: start, end_time: end, duration_ms: ms });

  it('scales each turn on its own and shows the gap before it', () => {
    const first = turn(
      'turn-1',
      '2026-01-01T12:00:00.000Z',
      '2026-01-01T12:00:02.000Z',
      2000
    );
    const second = turn(
      'turn-2',
      '2026-01-01T12:00:12.000Z',
      '2026-01-01T12:00:14.000Z',
      2000
    );
    second.children = [
      span({
        span_id: 'step',
        span_name: 'llm.call',
        start_time: '2026-01-01T12:00:13.000Z',
        end_time: '2026-01-01T12:00:14.000Z',
        duration_ms: 1000,
      }),
    ];

    const { container } = render(
      <SpanTreeView
        spans={[first, second]}
        selectedSpan={null}
        onSpanSelect={jest.fn()}
        isConversationTrace
      />
    );

    expect(screen.getByText('Timeline per message')).toBeInTheDocument();
    expect(screen.getByText('Message 2')).toBeInTheDocument();
    expect(
      screen.getByText('10.00s after previous message')
    ).toBeInTheDocument();

    // The step fills the second half of its own turn, not a sliver of the trace.
    const row = container.querySelector('[data-span-id="step"]') as HTMLElement;
    const bar = row.querySelector('[aria-hidden] > div') as HTMLElement;
    expect(bar.style.left || getComputedStyle(bar).left).toBe('50%');
    expect(getComputedStyle(bar).width).toBe('50%');
  });
});

describe('SpanTreeView verdict badges', () => {
  it("names each judged span's worst verdict, not by colour alone", () => {
    const passed = span({ span_id: 'tool', span_name: 'tool.call' });
    const skipped = span({ span_id: 'kb', span_name: 'retrieval' });
    const root = span({ children: [passed, skipped] });

    render(
      <SpanTreeView
        spans={[root]}
        selectedSpan={null}
        onSpanSelect={jest.fn()}
        spanVerdicts={{ root: 'fail', tool: 'pass', kb: 'not_applicable' }}
      />
    );

    expect(
      screen.getByRole('img', { name: 'Evaluation: Failed' })
    ).toBeInTheDocument();
    expect(
      screen.getByRole('img', { name: 'Evaluation: Passed' })
    ).toBeInTheDocument();
    expect(
      screen.getByRole('img', { name: 'Evaluation: Not applicable' })
    ).toBeInTheDocument();
    // The badge is part of the span's button, so its name reaches keyboard users.
    expect(
      screen
        .getAllByRole('button')
        .find(b => b.textContent?.includes('tool.call'))
    ).toHaveAccessibleName(expect.stringContaining('Evaluation: Passed'));
  });

  it('shows no badge on a span nothing judged', () => {
    render(
      <SpanTreeView
        spans={[span({})]}
        selectedSpan={null}
        onSpanSelect={jest.fn()}
        spanVerdicts={{}}
      />
    );
    expect(screen.queryByRole('img')).not.toBeInTheDocument();
  });
});
