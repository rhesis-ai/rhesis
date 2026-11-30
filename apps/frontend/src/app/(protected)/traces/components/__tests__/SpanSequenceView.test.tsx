import React from 'react';
import { render, screen } from '@testing-library/react';
import '@testing-library/jest-dom';
import { ThemeProvider } from '@mui/material/styles';
import lightTheme from '@/styles/theme';
import SpanSequenceView from '../SpanSequenceView';
import type { SpanNode } from '@/utils/api-client/interfaces/telemetry';

// jsdom has no ResizeObserver; the view only uses it to track its width.
beforeAll(() => {
  global.ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver;
});

const span = (overrides: Partial<SpanNode>): SpanNode =>
  ({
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
  }) as SpanNode;

describe('SpanSequenceView verdict badges', () => {
  it("names a judged span's verdict beside its activation box", () => {
    const tool = span({
      span_id: 'tool',
      span_name: 'tool.call',
      start_time: '2026-01-01T12:00:00.200Z',
      end_time: '2026-01-01T12:00:00.400Z',
      duration_ms: 200,
    });
    render(
      <ThemeProvider theme={lightTheme}>
        <SpanSequenceView
          spans={[span({ children: [tool] })]}
          selectedSpan={null}
          onSpanSelect={jest.fn()}
          spanVerdicts={{ tool: 'fail' }}
        />
      </ThemeProvider>
    );

    const badges = screen.getAllByTestId('sequence-verdict');
    // One badge, on the call row only; the return row has none.
    expect(badges).toHaveLength(1);
    expect(
      screen.getByRole('img', { name: 'Evaluation of tool.call: Failed' })
    ).toBeInTheDocument();
  });

  it('shows no badge without verdicts', () => {
    render(
      <ThemeProvider theme={lightTheme}>
        <SpanSequenceView
          spans={[span({})]}
          selectedSpan={null}
          onSpanSelect={jest.fn()}
        />
      </ThemeProvider>
    );
    expect(screen.queryByTestId('sequence-verdict')).not.toBeInTheDocument();
  });
});
