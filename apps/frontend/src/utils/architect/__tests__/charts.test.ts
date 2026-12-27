import {
  ArchitectChartSpec,
  ChartPalette,
  buildSeries,
  categoryColors,
  chartSummary,
  dataColumns,
  focusLabels,
  legendEntries,
  seriesColors,
  seriesMark,
  formatMeasure,
  formatPeriod,
  heatPosition,
  labelledAxisMax,
  radarShapes,
  valueBounds,
  xCategories,
} from '../charts';

const base: ArchitectChartSpec = {
  title: 't',
  chart_type: 'line',
  x: 'period',
  measures: [{ key: 'pass_rate', kind: 'rate' }],
  time_grain: 'week',
  rows: [],
};

describe('architect chart helpers', () => {
  it('formats measures by kind', () => {
    expect(formatMeasure(66.666, 'rate')).toBe('66.7%');
    expect(formatMeasure(0.6429, 'score')).toBe('0.64');
    expect(formatMeasure(1200, 'count')).toBe((1200).toLocaleString());
    expect(formatMeasure(null, 'rate')).toBe('');
    expect(formatMeasure(850.4, 'duration')).toBe('850 ms');
    expect(formatMeasure(1500, 'duration')).toBe('1.5 s');
    expect(formatMeasure(1102000, 'duration')).toBe('18.4 min');
    expect(formatMeasure(0.0123456, 'currency')).toBe('$0.0123');
    expect(formatMeasure(12.5, 'currency')).toBe('$12.50');
  });

  it('labels periods by their grain', () => {
    expect(formatPeriod('2026-08-31', 'week')).toBe('Week of Aug 31');
    expect(formatPeriod('2026-09-01', 'month')).toBe('Sep 2026');
    expect(formatPeriod('2026-07-01', 'quarter')).toBe('Q3 2026');
    expect(formatPeriod('2026-01-01', 'year')).toBe('2026');
    expect(formatPeriod('2026-09-15', 'day')).toBe('Sep 15, 2026');
  });

  it('builds one series per measure without a series dimension', () => {
    const spec: ArchitectChartSpec = {
      ...base,
      measures: [
        { key: 'passed', kind: 'count' },
        { key: 'failed', kind: 'count' },
      ],
      rows: [
        { period: '2026-08-31', passed: 4, failed: 2 },
        { period: '2026-09-14', passed: 3, failed: 3 },
      ],
    };

    expect(xCategories(spec)).toEqual(['Week of Aug 31', 'Week of Sep 14']);
    expect(buildSeries(spec).map(s => [s.label, s.data])).toEqual([
      ['Passed', [4, 3]],
      ['Failed', [2, 3]],
    ]);
  });

  it('pivots a series dimension and leaves gaps as null', () => {
    const spec: ArchitectChartSpec = {
      ...base,
      series: 'endpoint',
      rows: [
        { period: '2026-08-31', endpoint: 'A', pass_rate: 66.67 },
        { period: '2026-09-14', endpoint: 'B', pass_rate: 50 },
      ],
    };

    expect(buildSeries(spec).map(s => [s.label, s.data])).toEqual([
      ['A', [66.67, null]],
      ['B', [null, 50]],
    ]);
  });

  it('bounds rates and scores so bars compare honestly', () => {
    expect(valueBounds('rate')).toEqual({ min: 0, max: 100 });
    expect(valueBounds('score')).toEqual({ min: 0, max: 1 });
    expect(valueBounds('count')).toEqual({ min: 0 });
  });

  it('leaves room past the longest labelled bar', () => {
    expect(labelledAxisMax('rate', [64, 98])).toBeCloseTo(115);
    expect(labelledAxisMax('count', [3, null, 40])).toBeCloseTo(46);
    expect(labelledAxisMax('count', [null])).toBeUndefined();
    expect(labelledAxisMax('rate', [null])).toBeUndefined();
  });

  it('places heat values between bad and good', () => {
    expect(heatPosition(25, 'rate', 0)).toBe(0.25);
    expect(heatPosition(0.9, 'score', 0)).toBe(0.9);
    expect(heatPosition(5, 'count', 10)).toBe(0.5);
    expect(heatPosition(300, 'duration', 1200)).toBe(0.25);
  });

  it('lists data columns as dimensions then measures', () => {
    expect(dataColumns({ ...base, series: 'endpoint' })).toEqual([
      'period',
      'endpoint',
      'pass_rate',
    ]);
  });
});

describe('architect chart colors', () => {
  const palette: ChartPalette = {
    neutral: 'gray',
    neutralLine: 'dark-gray',
    series: ['accent', 'second', 'third', 'fourth'],
  };
  const topics: ArchitectChartSpec = {
    title: 't',
    chart_type: 'horizontal_bar',
    x: 'topic',
    measures: [{ key: 'pass_rate', kind: 'rate' }],
    rows: [
      { topic: 'Visa', pass_rate: 56 },
      { topic: 'Baggage', pass_rate: 92 },
    ],
  };
  const byEndpoint: ArchitectChartSpec = {
    ...base,
    series: 'endpoint',
    rows: [
      { period: '2026-09-07', endpoint: 'v1', pass_rate: 70 },
      { period: '2026-09-07', endpoint: 'v2', pass_rate: 80 },
      { period: '2026-09-07', endpoint: 'v3', pass_rate: 75 },
    ],
  };

  it('keeps a lone bar series gray and a lone line in the accent', () => {
    expect(seriesColors(topics, ['Pass rate'], palette, 'fill')).toEqual([
      'gray',
    ]);
    expect(seriesColors(base, ['Pass rate'], palette, 'line')).toEqual([
      'accent',
    ]);
  });

  it('gives several series the palette in order', () => {
    expect(
      seriesColors(byEndpoint, ['v1', 'v2', 'v3'], palette, 'line')
    ).toEqual(['accent', 'second', 'third']);
  });

  it('puts a focused series in the accent and the rest in gray', () => {
    const spec = { ...byEndpoint, focus: ['v2'] };
    expect(seriesColors(spec, ['v1', 'v2', 'v3'], palette, 'line')).toEqual([
      'dark-gray',
      'accent',
      'dark-gray',
    ]);
  });

  it('colors focused bars by category, and none without a focus', () => {
    const categories = xCategories(topics);
    expect(categoryColors(topics, categories, palette)).toBeNull();
    expect(
      categoryColors({ ...topics, focus: ['Visa'] }, categories, palette)
    ).toEqual(['accent', 'gray']);
  });

  it('matches a period focus by its ISO date', () => {
    const spec = { ...byEndpoint, focus: ['2026-09-07'] };
    expect([...focusLabels(spec, 'period')]).toEqual(['Week of Sep 7']);
    expect(focusLabels(spec, 'endpoint').size).toBe(0);
  });

  it('lists legend entries only for two or more series', () => {
    expect(legendEntries(topics, palette)).toEqual([]);
    expect(legendEntries(byEndpoint, palette)).toEqual([
      { label: 'v1', color: 'accent' },
      { label: 'v2', color: 'second' },
      { label: 'v3', color: 'third' },
    ]);
  });

  it('draws lines, areas and radar shapes as lines', () => {
    expect(seriesMark('area')).toBe('line');
    expect(seriesMark('stacked_bar')).toBe('fill');
  });
});

describe('chartSummary', () => {
  it('names the chart type, measure, axis and category count', () => {
    expect(
      chartSummary({
        ...base,
        chart_type: 'horizontal_bar',
        x: 'topic',
        rows: [
          { topic: 'Claims', pass_rate: 25 },
          { topic: 'Billing', pass_rate: 60 },
        ],
      })
    ).toBe('Bar chart of pass rate by topic, 2 categories.');
  });

  it('mentions a series split and several measures', () => {
    expect(
      chartSummary({
        ...base,
        chart_type: 'stacked_bar',
        x: 'metric',
        series: 'status',
        measures: [
          { key: 'passed', kind: 'count' },
          { key: 'failed', kind: 'count' },
        ],
        rows: [{ metric: 'A', status: 'x', passed: 1, failed: 2 }],
      })
    ).toBe(
      'Stacked bar chart of passed and failed by metric, split by status, 1 category.'
    );
  });
});

describe('radarShapes', () => {
  const radar = (
    rows: ArchitectChartSpec['rows'],
    series: string | null = null
  ) => radarShapes({ ...base, chart_type: 'radar', x: 'metric', series, rows });
  const drawn = ({ series }: ReturnType<typeof radar>) =>
    Object.fromEntries(series.map(s => [s.label, s.data]));

  it('leaves out a metric without a value and keeps a real 0', () => {
    // Tone errored on every result; Safety was judged and always failed.
    const shapes = radar([
      { metric: 'Fluency', pass_rate: 80 },
      { metric: 'Tone', pass_rate: null },
      { metric: 'Safety', pass_rate: 0 },
      { metric: 'Accuracy', pass_rate: 60 },
    ]);

    expect(shapes.categories).toEqual(['Fluency', 'Safety', 'Accuracy']);
    expect(drawn(shapes)).toEqual({ 'Pass rate': [80, 0, 60] });
    expect(shapes.noData).toEqual(['Tone']);
  });

  it('says which series has no value when the others do', () => {
    const shapes = radar(
      [
        { metric: 'Fluency', endpoint: 'Bot A', pass_rate: 80 },
        { metric: 'Tone', endpoint: 'Bot A', pass_rate: 90 },
        { metric: 'Safety', endpoint: 'Bot A', pass_rate: null },
        { metric: 'Accuracy', endpoint: 'Bot A', pass_rate: 0 },
        { metric: 'Fluency', endpoint: 'Bot B', pass_rate: 70 },
        // Tone never ran on Bot B, so the query has no row for it.
        { metric: 'Safety', endpoint: 'Bot B', pass_rate: null },
        { metric: 'Accuracy', endpoint: 'Bot B', pass_rate: 50 },
      ],
      'endpoint'
    );

    expect(shapes.categories).toEqual(['Fluency', 'Accuracy']);
    expect(drawn(shapes)).toEqual({ 'Bot A': [80, 0], 'Bot B': [70, 50] });
    expect(shapes.noData).toEqual(['Tone (Bot B)', 'Safety']);
  });

  it('leaves out a series without any value, not the metrics of the others', () => {
    const shapes = radar(
      [
        { metric: 'Fluency', endpoint: 'Bot A', pass_rate: null },
        { metric: 'Tone', endpoint: 'Bot A', pass_rate: null },
        { metric: 'Fluency', endpoint: 'Bot B', pass_rate: 70 },
        { metric: 'Tone', endpoint: 'Bot B', pass_rate: 40 },
      ],
      'endpoint'
    );

    expect(shapes.categories).toEqual(['Fluency', 'Tone']);
    expect(drawn(shapes)).toEqual({ 'Bot B': [70, 40] });
    expect(shapes.noData).toEqual(['Bot A']);
  });

  it('draws a series that failed everywhere, at 0', () => {
    const shapes = radar([
      { metric: 'Fluency', pass_rate: 0 },
      { metric: 'Tone', pass_rate: 0 },
    ]);

    expect(drawn(shapes)).toEqual({ 'Pass rate': [0, 0] });
    expect(shapes.noData).toEqual([]);
  });

  it('draws nothing when no metric has a value', () => {
    expect(
      radar([
        { metric: 'Fluency', pass_rate: null },
        { metric: 'Tone', pass_rate: null },
      ])
    ).toEqual({ categories: [], series: [], noData: ['Fluency', 'Tone'] });
  });
});
