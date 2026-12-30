import {
  buildInsightsSummarizePrompt,
  buildInsightsSummarizeSessionTitle,
  formatInsightsPeriodLabel,
} from '../insights-summarize-prompt';
import { DEFAULT_INSIGHTS_FILTERS, InsightsFilters } from '../../types';

function filters(overrides: Partial<InsightsFilters> = {}): InsightsFilters {
  return { ...DEFAULT_INSIGHTS_FILTERS, ...overrides };
}

describe('formatInsightsPeriodLabel', () => {
  it('uses time-range labels', () => {
    expect(formatInsightsPeriodLabel(filters({ timeRange: '7d' }))).toBe('7D');
  });

  it('uses run count for explicit selection', () => {
    expect(
      formatInsightsPeriodLabel(
        filters({
          runFilterMode: 'testRuns',
          testRunIds: ['1', '2', '3'],
        })
      )
    ).toBe('3 runs');
  });
});

describe('buildInsightsSummarizeSessionTitle', () => {
  it('includes endpoint and period', () => {
    expect(
      buildInsightsSummarizeSessionTitle({
        endpointName: 'Chatbot',
        filters: filters({ timeRange: '1m' }),
      })
    ).toBe('Insights summary — Chatbot — 1M');
  });
});

describe('buildInsightsSummarizePrompt', () => {
  it('includes RUN_ANALYZE / Insights signals and visible requirements', () => {
    const prompt = buildInsightsSummarizePrompt({
      endpointName: 'Chatbot',
      filters: filters({ timeRange: '7d' }),
      visibleRequirementNames: ['Safety', 'Tone'],
      testRunIds: ['run-1', 'run-2'],
      totalMatched: 2,
    });

    expect(prompt).toContain('Summarize insights');
    expect(prompt).toContain('test results');
    expect(prompt).toContain('Insights handoff');
    expect(prompt).toContain('Endpoint: Chatbot');
    expect(prompt).toContain('Requirements in scope: Safety, Tone');
    expect(prompt).toContain('run-1, run-2');
    expect(prompt).not.toContain('Note:');
  });

  it('repeats the grouping and impact filter for the re-fetch', () => {
    const prompt = buildInsightsSummarizePrompt({
      endpointName: 'Chatbot',
      filters: filters({ groupBy: 'impact', impactIds: ['i-1', 'i-2'] }),
      visibleRequirementNames: ['Safety', 'No impact'],
      testRunIds: ['run-1'],
      totalMatched: 1,
    });

    expect(prompt).toContain('Requirement impacts in scope: Safety, No impact');
    expect(prompt).toContain('group_by=[impact]');
    expect(prompt).toContain('Impact filter (impact_ids): i-1, i-2');
    expect(prompt).toContain('by impact/metric');
  });

  it('names the parent dimension when grouped by parent', () => {
    const prompt = buildInsightsSummarizePrompt({
      endpointName: 'Chatbot',
      filters: filters({ groupBy: 'parent' }),
      visibleRequirementNames: ['Refunds'],
      testRunIds: ['run-1'],
      totalMatched: 1,
    });

    expect(prompt).toContain('group_by=[requirement_parent]');
    expect(prompt).not.toContain('Impact filter');
  });

  it('discloses truncation for time-range (most recent)', () => {
    const prompt = buildInsightsSummarizePrompt({
      endpointName: 'API',
      filters: filters({ runFilterMode: 'timeRange', timeRange: '3m' }),
      visibleRequirementNames: [],
      testRunIds: ['a'],
      totalMatched: 80,
    });
    expect(prompt).toContain('80 runs matched');
    expect(prompt).toContain('most recent');
  });

  it('discloses truncation for explicit selection (first 50 in order)', () => {
    const prompt = buildInsightsSummarizePrompt({
      endpointName: 'API',
      filters: filters({
        runFilterMode: 'testRuns',
        testRunIds: Array.from({ length: 60 }, (_, i) => `id-${i}`),
      }),
      visibleRequirementNames: [],
      testRunIds: ['id-0'],
      totalMatched: 60,
    });
    expect(prompt).toContain('first 50 in selection order');
  });
});
