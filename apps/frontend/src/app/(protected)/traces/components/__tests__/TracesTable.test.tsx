import React from 'react';
import { render, screen, fireEvent } from '@/test-utils';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';

import TracesTable from '../TracesTable';
import type { TraceSummary } from '@/utils/api-client/interfaces/telemetry';
import {
  TracesToolbarContext,
  type TracesToolbarState,
} from '../TracesToolbar';

function renderTable(
  toolbar: Partial<TracesToolbarState> = {},
  traces: TraceSummary[] = []
) {
  const state: TracesToolbarState = {
    view: 'traces',
    searchQuery: '',
    setSearchQuery: jest.fn(),
    openFilterDrawer: jest.fn(),
    hasActiveDrawerFilters: false,
    activeFilterCount: 0,
    ...toolbar,
  };
  render(
    <TracesToolbarContext.Provider value={state}>
      <TracesTable
        traces={traces}
        loading={false}
        onRowClick={jest.fn()}
        totalCount={traces.length}
        page={0}
        pageSize={50}
        onPageChange={jest.fn()}
        onPageSizeChange={jest.fn()}
      />
    </TracesToolbarContext.Provider>
  );
}

describe('TracesTable toolbar', () => {
  it('has no turn-type pill tabs (the filter lives in the drawer)', async () => {
    renderTable();

    expect(
      await screen.findByPlaceholderText('Search operations…')
    ).toBeInTheDocument();
    expect(screen.queryByText('One turn')).not.toBeInTheDocument();
    expect(screen.queryByText('Conversation')).not.toBeInTheDocument();
  });

  it('switches to the spans view', async () => {
    const onViewChange = jest.fn();
    renderTable({ onViewChange });

    fireEvent.click(await screen.findByRole('button', { name: 'Spans' }));

    expect(onViewChange).toHaveBeenCalledWith('spans');
  });

  it('hides the switch when no handler is given', async () => {
    renderTable();

    await screen.findByPlaceholderText('Search operations…');
    expect(
      screen.queryByRole('button', { name: 'Spans' })
    ).not.toBeInTheDocument();
  });
});

describe('TracesTable evaluation column', () => {
  const skipped: TraceSummary = {
    trace_id: 'trace-1',
    project_id: 'project-1',
    environment: 'development',
    start_time: '2026-11-23T10:00:00Z',
    duration_ms: 120,
    span_count: 1,
    root_operation: 'chat',
    trace_metrics_status: 'Skipped',
    execution: 'not_run',
    verdict: null,
    has_annotations: true,
    last_annotation: {
      status: { name: 'Pass' },
    } as TraceSummary['last_annotation'],
  };

  it('shows a skipped trace without an annotation conflict', async () => {
    renderTable({}, [skipped]);

    expect(await screen.findByText('Skipped')).toBeInTheDocument();
    expect(screen.getByLabelText('Annotated')).toBeInTheDocument();
  });
});

describe('TracesTable trace type icon', () => {
  const trace: TraceSummary = {
    trace_id: 'trace-1',
    project_id: 'project-1',
    environment: 'development',
    start_time: '2026-11-23T10:00:00Z',
    duration_ms: 120,
    span_count: 1,
    root_operation: 'chat',
    execution: 'not_run',
    verdict: null,
  };

  it('names a trace by its turns, not by the removed test types', async () => {
    renderTable({}, [
      trace,
      { ...trace, trace_id: 'trace-2', conversation_id: 'c' },
    ]);

    expect(await screen.findByLabelText('One turn')).toBeInTheDocument();
    expect(screen.getByLabelText('Conversation')).toBeInTheDocument();
  });
});

describe('TracesTable agent column', () => {
  const base: TraceSummary = {
    trace_id: 'trace-1',
    project_id: 'project-1',
    environment: 'development',
    start_time: '2026-11-23T10:00:00Z',
    duration_ms: 120,
    span_count: 1,
    root_operation: 'ai.agent.run',
    execution: 'not_run',
    verdict: null,
  };

  it('shows the agent that ran the trace', async () => {
    renderTable({}, [{ ...base, agent_name: 'planner' }]);

    expect(await screen.findByText('Agent')).toBeInTheDocument();
    expect(screen.getByText('planner')).toBeInTheDocument();
  });
});

describe('TracesTable conversation waiting to go quiet', () => {
  const waiting: TraceSummary = {
    trace_id: 'trace-2',
    project_id: 'project-1',
    environment: 'production',
    conversation_id: 'conv-1',
    start_time: '2026-11-23T10:00:00Z',
    duration_ms: 120,
    span_count: 4,
    root_operation: 'function.chat',
    execution: 'ok',
    verdict: 'pass',
    trace_metrics_status: 'Pass' as TraceSummary['trace_metrics_status'],
    conversation_quiet_until: new Date(Date.now() + 4 * 60_000).toISOString(),
  };

  it('says the conversation metrics wait, and when they run', async () => {
    renderTable({}, [waiting]);

    const badge = await screen.findByTestId('conversation-quiet');
    expect(badge).toHaveTextContent('Waiting for quiet · in 4 minutes');
    expect(await axe(badge)).toHaveNoViolations();
  });

  it('marks the verdict as standing only so far', async () => {
    renderTable({}, [waiting]);

    // In words, not in styling: a reader who cannot see the difference still gets it.
    const badge = await screen.findByTestId('verdict-so-far');
    expect(badge).toHaveTextContent('Pass so far');
    expect(screen.queryByText('Pass')).not.toBeInTheDocument();
    expect(await axe(badge)).toHaveNoViolations();
  });

  it('states the verdict plainly once nothing is pending', async () => {
    const { conversation_quiet_until: _pending, ...settled } = waiting;
    renderTable({}, [settled]);

    expect(await screen.findByText('Pass')).toBeInTheDocument();
    expect(screen.queryByText('Pass so far')).not.toBeInTheDocument();
    expect(screen.queryByTestId('conversation-quiet')).not.toBeInTheDocument();
  });
});
