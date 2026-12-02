import React from 'react';
import { act, render, screen, waitFor, fireEvent, within } from '@/test-utils';
import '@testing-library/jest-dom';
import TraceMetricsSummary from '../TraceMetricsSummary';
import type { TraceMetricsResponse } from '@/utils/api-client/interfaces/telemetry';

const getMetrics = jest.fn();

jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getTelemetryClient: () => ({ getMetrics }),
  })),
}));

function metrics(
  overrides: Partial<TraceMetricsResponse> = {}
): TraceMetricsResponse {
  return {
    total_traces: 226,
    enriched_traces: 226,
    priced_traces: 226,
    total_spans: 3089,
    total_tokens: 571062,
    total_input_tokens: 412000,
    total_output_tokens: 159062,
    total_cost_usd: 0.19,
    total_input_cost_usd: 0.12,
    total_output_cost_usd: 0.07,
    models_used: ['gpt-4o', 'gemini-2.5-flash'],
    providers_used: ['openai', 'gemini'],
    error_spans: 40,
    error_rate: 0.0129,
    avg_duration_ms: 812,
    p50_duration_ms: 600,
    p95_duration_ms: 2400,
    p99_duration_ms: 4100,
    operation_breakdown: {
      'llm.invoke': 1800,
      'agent.invoke': 900,
      span: 300,
      'tool.invoke': 60,
      'embedding.create': 29,
    },
    ...overrides,
  };
}

function renderTiles(props: Record<string, unknown> = {}) {
  return render(<TraceMetricsSummary projectId="project-1" {...props} />);
}

/** The tiles hold placeholders until the numbers arrive; wait them out. */
async function waitForFigures() {
  await waitFor(() =>
    expect(document.querySelector('.MuiSkeleton-root')).toBeNull()
  );
}

/** Hovers the (i) next to a tile's title and returns the tooltip it opens. */
async function openInfoTooltip(title: string) {
  await waitForFigures();
  const card = screen.getByText(title).closest('.MuiCard-root');
  if (!(card instanceof HTMLElement))
    throw new Error(`${title} card not found`);
  fireEvent.mouseOver(within(card).getByTestId('InfoOutlinedIcon'));
  return screen.findByRole('tooltip');
}

const openCostTooltip = () => openInfoTooltip('Cost');

/** The span-type rows in the Traces tooltip, as "label count", in order. */
function spanTypeRows(tooltip: HTMLElement) {
  return within(tooltip)
    .getAllByTestId('span-type-row')
    .map(row =>
      Array.from(row.children)
        .map(cell => cell.textContent)
        .join(' ')
    );
}

describe('TraceMetricsSummary', () => {
  beforeEach(() => {
    getMetrics.mockReset();
    getMetrics.mockResolvedValue(metrics());
  });

  it('keeps placeholder tiles until the numbers arrive', () => {
    getMetrics.mockReturnValue(new Promise(() => {}));
    const { container } = renderTiles();

    // Placeholders, not an empty row the tiles later pop into.
    expect(
      container.querySelectorAll('.MuiSkeleton-root').length
    ).toBeGreaterThan(0);
    expect(screen.queryByText('226')).not.toBeInTheDocument();
  });

  it("drops the previous scope's figures while the next one loads", async () => {
    getMetrics.mockResolvedValueOnce(metrics());
    const { rerender } = renderTiles();
    expect(await screen.findByText('226')).toBeInTheDocument();

    getMetrics.mockReturnValue(new Promise(() => {}));
    rerender(<TraceMetricsSummary projectId="project-1" environment="prod" />);

    expect(screen.queryByText('226')).not.toBeInTheDocument();
    expect(document.querySelector('.MuiSkeleton-root')).not.toBeNull();
  });

  it('reads a named range once, though its timestamps move', async () => {
    getMetrics.mockResolvedValue(metrics());
    const { rerender } = renderTiles({
      timeRange: '7d',
      startTimeAfter: '2026-11-26T10:00:00Z',
    });
    expect(await screen.findByText('226')).toBeInTheDocument();

    rerender(
      <TraceMetricsSummary
        projectId="project-1"
        timeRange="7d"
        startTimeAfter="2026-11-26T10:00:05Z"
      />
    );

    expect(screen.getByText('226')).toBeInTheDocument();
    expect(getMetrics).toHaveBeenCalledTimes(1);
  });

  it('keeps the figures on screen during a refresh', async () => {
    getMetrics.mockResolvedValueOnce(metrics());
    const { rerender } = renderTiles({ refreshTrigger: 0 });
    expect(await screen.findByText('226')).toBeInTheDocument();

    getMetrics.mockReturnValue(new Promise(() => {}));
    rerender(<TraceMetricsSummary projectId="project-1" refreshTrigger={1} />);

    expect(screen.getByText('226')).toBeInTheDocument();
  });

  it('renders nothing without a project to scope to', () => {
    const { container } = renderTiles({ projectId: null });

    expect(container).toBeEmptyDOMElement();
    expect(getMetrics).not.toHaveBeenCalled();
  });

  it('counts traces, and names the kinds of work in them', async () => {
    renderTiles();

    expect(await screen.findByText('226')).toBeInTheDocument();
    expect(screen.getByText('5 span types')).toBeInTheDocument();
  });

  it('keeps the span-type caption plain text, with no hover of its own', async () => {
    renderTiles();

    fireEvent.mouseOver(await screen.findByText('5 span types'));

    // Give a tooltip the chance to open before asserting it did not.
    await act(async () => {
      await new Promise(resolve => setTimeout(resolve, 150));
    });
    expect(screen.queryByRole('tooltip')).not.toBeInTheDocument();
  });

  it('lists each span type with its count in the Traces (i)', async () => {
    renderTiles();

    const tooltip = await openInfoTooltip('Traces');

    expect(spanTypeRows(tooltip)).toEqual([
      'LLM call 1,800',
      'Agent 900',
      'Span 300',
      'Tool 60',
      'Embedding 29',
    ]);
  });

  it('shows a span type it has no label for by its raw key', async () => {
    getMetrics.mockResolvedValue(
      metrics({ operation_breakdown: { 'llm.invoke': 5, chain: 2 } })
    );
    renderTiles();

    const tooltip = await openInfoTooltip('Traces');

    expect(spanTypeRows(tooltip)).toEqual(['LLM call 5', 'chain 2']);
  });

  it('drops the Traces (i) when there are no span types to list', async () => {
    getMetrics.mockResolvedValue(metrics({ operation_breakdown: {} }));
    renderTiles();

    await waitForFigures();
    const card = screen.getByText('Traces').closest('.MuiCard-root');
    if (!(card instanceof HTMLElement))
      throw new Error('Traces card not found');
    expect(
      within(card).queryByTestId('InfoOutlinedIcon')
    ).not.toBeInTheDocument();
  });

  it('counts spans, with how many failed', async () => {
    renderTiles();

    expect(await screen.findByText('3,089')).toBeInTheDocument();
    expect(screen.getByText('40 errors · 99% ok')).toBeInTheDocument();
  });

  it('reports the failed spans the API counted, not a figure rebuilt from the rate', async () => {
    // error_rate is rounded to four places, so multiplying it back by the span
    // count lands on the wrong integer for most inputs: 3 errors in 11,667
    // spans rounds to 0.0003, which reads back as 4.
    getMetrics.mockResolvedValue(
      metrics({ total_spans: 11667, error_spans: 3, error_rate: 0.0003 })
    );
    renderTiles();

    expect(await screen.findByText(/3 errors/)).toBeInTheDocument();
    expect(screen.queryByText(/4 errors/)).not.toBeInTheDocument();
  });

  it('never claims everything is ok while reporting errors', async () => {
    // Rounding the share put "1 error \u00b7 100% ok" on screen for any scope
    // past 199 spans -- a sentence that argues with itself.
    getMetrics.mockResolvedValue(
      metrics({ total_spans: 11667, error_spans: 3, error_rate: 0.0003 })
    );
    renderTiles();

    expect(
      await screen.findByText('3 errors \u00b7 99% ok')
    ).toBeInTheDocument();
  });

  it('lists the span types busiest first, so the tooltip does not reshuffle', async () => {
    // The endpoint groups without an ORDER BY, so the keys arrive in whatever
    // order the database produced them. Ties fall back to the label.
    getMetrics.mockResolvedValue(
      metrics({
        operation_breakdown: {
          'tool.invoke': 60,
          retrieval: 60,
          'llm.invoke': 1800,
          'agent.invoke': 900,
        },
      })
    );
    renderTiles();

    const tooltip = await openInfoTooltip('Traces');

    expect(spanTypeRows(tooltip)).toEqual([
      'LLM call 1,800',
      'Agent 900',
      'Retrieval 60',
      'Tool 60',
    ]);
  });

  it('says one error rather than one errors', async () => {
    getMetrics.mockResolvedValue(
      metrics({ error_spans: 1, error_rate: 0.0003 })
    );
    renderTiles();

    expect(await screen.findByText(/^1 error ·/)).toBeInTheDocument();
  });

  it('says so plainly when nothing errored', async () => {
    getMetrics.mockResolvedValue(metrics({ error_spans: 0, error_rate: 0 }));
    renderTiles();

    expect(await screen.findByText('No errors')).toBeInTheDocument();
  });

  it('leads usage with cost, and captions it with total tokens only', async () => {
    renderTiles();

    expect(await screen.findByText('$0.19')).toBeInTheDocument();
    expect(screen.getByText('571,062 tokens')).toBeInTheDocument();
    expect(screen.queryByText(/412,000 input/)).not.toBeInTheDocument();
  });

  it('puts input and output tokens in the cost tooltip', async () => {
    renderTiles();

    const tooltip = await openCostTooltip();
    await waitFor(() => {
      expect(tooltip).toHaveTextContent(
        'What the LLM calls in these traces cost'
      );
    });
    expect(
      within(tooltip).getByText('412,000 input tokens')
    ).toBeInTheDocument();
    expect(
      within(tooltip).getByText('159,062 output tokens')
    ).toBeInTheDocument();
  });

  it('does not describe the project-wide page as a single run', async () => {
    renderTiles();

    const tooltip = await openCostTooltip();
    await waitFor(() => {
      expect(tooltip).toHaveTextContent(
        'total tokens used by your application'
      );
    });
    expect(tooltip).not.toHaveTextContent('this run');
  });

  it("words the tooltip for a run's Traces tab", async () => {
    renderTiles({ testRunId: 'run-1', costScope: 'run-traces' });

    const tooltip = await openCostTooltip();
    await waitFor(() => {
      expect(tooltip).toHaveTextContent(
        'What the LLM calls traced during this run cost'
      );
    });
    expect(tooltip).toHaveTextContent('total tokens used by the endpoint');
  });

  it('leaves the token lines out of the tooltip when both are zero', async () => {
    getMetrics.mockResolvedValue(
      metrics({ total_input_tokens: 0, total_output_tokens: 0 })
    );
    renderTiles();

    const tooltip = await openCostTooltip();
    await waitFor(() => {
      expect(tooltip).toHaveTextContent(
        'What the LLM calls in these traces cost'
      );
    });
    expect(tooltip).not.toHaveTextContent('input tokens');
    expect(tooltip).not.toHaveTextContent('output tokens');
  });

  it('renders separators as characters, not as escape sequences', async () => {
    // JSX text children do not process backslash escapes, so a "\u00b7"
    // written into one reaches the browser verbatim. Waits for a tile first:
    // a negative assertion on an empty page passes for the wrong reason.
    renderTiles();
    await screen.findByText('$0.19');

    expect(document.body.textContent).not.toMatch(/\\u[0-9a-f]{4}/i);
  });

  it('names the models rather than only counting them', async () => {
    renderTiles();

    expect(await screen.findByText('2')).toBeInTheDocument();
    expect(screen.getByText('models')).toBeInTheDocument();
    expect(screen.getByText('openai/gpt-4o +1')).toBeInTheDocument();
  });

  it('falls back to tokens while enrichment is still pricing', async () => {
    getMetrics.mockResolvedValue(
      metrics({ enriched_traces: 100, priced_traces: 0, total_cost_usd: 0 })
    );
    renderTiles();

    expect(await screen.findByText('Working out the cost')).toBeInTheDocument();
    expect(screen.queryByText('$0.00')).not.toBeInTheDocument();

    const tooltip = await openCostTooltip();
    expect(
      await within(tooltip).findByText('412,000 input tokens')
    ).toBeInTheDocument();
    expect(
      within(tooltip).getByText('159,062 output tokens')
    ).toBeInTheDocument();
  });

  it('says there is no cost data once enrichment has finished', async () => {
    getMetrics.mockResolvedValue(
      metrics({ priced_traces: 0, total_cost_usd: 0 })
    );
    renderTiles();

    expect(await screen.findByText('No cost data')).toBeInTheDocument();
    // The same explanation the test run summary offers, from the same module.
    expect(screen.getByRole('link', { name: 'Why?' })).toHaveAttribute(
      'href',
      expect.stringContaining('tracing/costs')
    );

    const tooltip = await openCostTooltip();
    await waitFor(() => {
      expect(tooltip).toHaveTextContent(
        'Rhesis works out cost from the model name'
      );
    });
    expect(
      within(tooltip).getByText('412,000 input tokens')
    ).toBeInTheDocument();
    expect(
      within(tooltip).getByText('159,062 output tokens')
    ).toBeInTheDocument();
  });

  it('shows a real $0.00 for a scope that was priced and free', async () => {
    getMetrics.mockResolvedValue(metrics({ total_cost_usd: 0 }));
    renderTiles();

    expect(await screen.findByText('$0.00')).toBeInTheDocument();
    expect(screen.queryByText('No cost data')).not.toBeInTheDocument();
  });

  it('holds every tile back for a project that has traced nothing', async () => {
    getMetrics.mockResolvedValue(
      metrics({ total_traces: 0, total_spans: 0, total_tokens: 0 })
    );
    const { container } = renderTiles();

    expect(getMetrics).toHaveBeenCalled();
    // The placeholders give way to nothing once the answer is in.
    await waitFor(() => expect(container).toBeEmptyDOMElement());
  });

  it('warns that the totals ignore filters the endpoint cannot honor', async () => {
    renderTiles({ hasUnsupportedFilters: true });

    expect(
      await screen.findByText(/Totals cover the whole project/)
    ).toBeInTheDocument();
  });

  it('narrows to one run when given one', async () => {
    renderTiles({ testRunId: 'run-1' });

    await waitFor(() => expect(getMetrics).toHaveBeenCalled());
    expect(getMetrics).toHaveBeenCalledWith(
      expect.objectContaining({ test_run_id: 'run-1' })
    );
  });
});
