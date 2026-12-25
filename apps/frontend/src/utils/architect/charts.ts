/**
 * Chart specs the Architect's show_chart tool attaches to a reply, and the pure
 * helpers that turn their insights rows into series for `@mui/x-charts`.
 * The rows come from the insights query itself, never from the model.
 */

export type ArchitectChartType =
  | 'line'
  | 'area'
  | 'bar'
  | 'horizontal_bar'
  | 'stacked_bar'
  | 'scatter'
  | 'heat_table'
  | 'radar'
  | 'kpi';

/**
 * From the insights registry: a rate is 0-100, a score is 0-1, a count is a whole
 * number, a duration is in milliseconds and a currency amount is in USD.
 */
export type MeasureKind = 'count' | 'rate' | 'score' | 'duration' | 'currency';

const MS_PER_SECOND = 1000;
const MS_PER_MINUTE = 60 * MS_PER_SECOND;

export interface ChartMeasure {
  key: string;
  kind: MeasureKind;
}

export type ChartRow = Record<string, string | number | boolean | null>;

export interface ArchitectChartSpec {
  title: string;
  chart_type: ArchitectChartType;
  entity?: string | null;
  x?: string | null;
  series?: string | null;
  measures: ChartMeasure[];
  time_grain?: string | null;
  target?: number | null;
  /** x or series values the reply is about, as they appear in the rows. */
  focus?: string[] | null;
  rows: ChartRow[];
  truncated?: boolean;
}

/** Mirrors `ArchitectChartPalette` in the theme, kept here so these helpers stay pure. */
export interface ChartPalette {
  neutral: string;
  neutralLine: string;
  series: string[];
}

export interface ChartSeries {
  label: string;
  measure: ChartMeasure;
  data: Array<number | null>;
}

const PERIOD = 'period';
const MONTHS = [
  'Jan',
  'Feb',
  'Mar',
  'Apr',
  'May',
  'Jun',
  'Jul',
  'Aug',
  'Sep',
  'Oct',
  'Nov',
  'Dec',
];

/** "pass_rate" -> "Pass rate", "test_run" -> "Test run". */
export function humanize(key: string): string {
  const words = key.replace(/_/g, ' ');
  return words.charAt(0).toUpperCase() + words.slice(1);
}

export function formatMeasure(
  value: number | null | undefined,
  kind: MeasureKind
): string {
  if (value === null || value === undefined) return '';
  if (kind === 'rate') return `${Number(value.toFixed(1))}%`;
  if (kind === 'score') return value.toFixed(2);
  if (kind === 'duration') {
    if (value < MS_PER_SECOND) return `${Math.round(value)} ms`;
    // Test runs last minutes; "1102 s" is hard to read.
    if (value >= MS_PER_MINUTE) {
      return `${Number((value / MS_PER_MINUTE).toFixed(1))} min`;
    }
    return `${Number((value / MS_PER_SECOND).toFixed(2))} s`;
  }
  // LLM calls often cost fractions of a cent, so small amounts keep more digits.
  if (kind === 'currency') return `$${value.toFixed(value < 1 ? 4 : 2)}`;
  return value.toLocaleString();
}

/** Period values are ISO bucket start dates in UTC; label them by their grain. */
export function formatPeriod(value: string, grain?: string | null): string {
  const [year, month, day] = value.split('-').map(Number);
  if (!year || !month) return value;
  const monthName = MONTHS[month - 1];
  switch (grain) {
    case 'year':
      return `${year}`;
    case 'quarter':
      return `Q${Math.floor((month - 1) / 3) + 1} ${year}`;
    case 'week':
      return `Week of ${monthName} ${day}`;
    case 'day':
      return `${monthName} ${day}, ${year}`;
    default:
      return `${monthName} ${year}`;
  }
}

export function formatDimension(
  spec: ArchitectChartSpec,
  dimension: string,
  value: ChartRow[string]
): string {
  if (value === null || value === undefined || value === '') return '(none)';
  if (dimension === PERIOD && typeof value === 'string') {
    return formatPeriod(value, spec.time_grain);
  }
  return String(value);
}

/** Distinct values of a dimension, in the order the query returned them. */
function distinctValues(spec: ArchitectChartSpec, dimension: string): string[] {
  const seen = new Set<string>();
  for (const row of spec.rows) {
    seen.add(formatDimension(spec, dimension, row[dimension]));
  }
  return [...seen];
}

const CHART_TYPE_NAMES: Record<ArchitectChartType, string> = {
  line: 'Line chart',
  area: 'Area chart',
  bar: 'Bar chart',
  horizontal_bar: 'Bar chart',
  stacked_bar: 'Stacked bar chart',
  scatter: 'Scatter plot',
  heat_table: 'Heat table',
  radar: 'Radar chart',
  kpi: 'Key figure',
};

/**
 * One sentence saying what a chart shows, for screen readers (WCAG 1.1.1),
 * e.g. "Bar chart of pass rate by metric, 6 categories."
 */
export function chartSummary(spec: ArchitectChartSpec): string {
  const measures = spec.measures.map(m => humanize(m.key).toLowerCase());
  const what = measures.length
    ? measures.length > 1
      ? `${measures.slice(0, -1).join(', ')} and ${measures.at(-1)}`
      : measures[0]
    : 'values';
  const by = spec.x ? ` by ${humanize(spec.x).toLowerCase()}` : '';
  const split = spec.series
    ? `, split by ${humanize(spec.series).toLowerCase()}`
    : '';
  const count = spec.x ? xCategories(spec).length : spec.rows.length;
  const unit = spec.x
    ? count === 1
      ? 'category'
      : 'categories'
    : count === 1
      ? 'row'
      : 'rows';
  return `${CHART_TYPE_NAMES[spec.chart_type]} of ${what}${by}${split}, ${count} ${unit}.`;
}

export function xCategories(spec: ArchitectChartSpec): string[] {
  return spec.x ? distinctValues(spec, spec.x) : [];
}

export function seriesValues(spec: ArchitectChartSpec): string[] {
  return spec.series ? distinctValues(spec, spec.series) : [];
}

function numeric(value: ChartRow[string]): number | null {
  return typeof value === 'number' ? value : null;
}

/**
 * One series per series-dimension value (plotting the first measure), or one
 * per measure when there is no series dimension. Data aligns with `xCategories`.
 */
export function buildSeries(spec: ArchitectChartSpec): ChartSeries[] {
  const x = spec.x;
  if (!x) return [];
  const categories = xCategories(spec);
  const index = new Map(categories.map((c, i) => [c, i]));

  if (spec.series) {
    const seriesDim = spec.series;
    const measure = spec.measures[0];
    const bySeries = new Map<string, Array<number | null>>();
    for (const row of spec.rows) {
      const label = formatDimension(spec, seriesDim, row[seriesDim]);
      const data =
        bySeries.get(label) ?? new Array(categories.length).fill(null);
      const position = index.get(formatDimension(spec, x, row[x]));
      if (position !== undefined) data[position] = numeric(row[measure.key]);
      bySeries.set(label, data);
    }
    return [...bySeries.entries()].map(([label, data]) => ({
      label,
      measure,
      data,
    }));
  }

  return spec.measures.map(measure => {
    const data: Array<number | null> = new Array(categories.length).fill(null);
    for (const row of spec.rows) {
      const position = index.get(formatDimension(spec, x, row[x]));
      if (position !== undefined) data[position] = numeric(row[measure.key]);
    }
    return { label: humanize(measure.key), measure, data };
  });
}

export interface RadarShapes {
  categories: string[];
  series: Array<ChartSeries & { data: number[] }>;
  /** What was left out for lack of a value, e.g. "Tone" or "Tone (Bot B)". */
  noData: string[];
}

/**
 * What a radar chart can draw. A shape is one closed line and MUI can't leave a gap in
 * it: null breaks the line, and 0 is a real value. So a series without any value is left
 * out, then each category that one of the others has no value for.
 */
export function radarShapes(spec: ArchitectChartSpec): RadarShapes {
  const categories = xCategories(spec);
  const built = buildSeries(spec);
  const drawn = built.filter(s => s.data.some(v => v !== null));
  if (!drawn.length) return { categories: [], series: [], noData: categories };

  const missing = categories.map((_, i) =>
    drawn.filter(s => s.data[i] === null).map(s => s.label)
  );
  return {
    categories: categories.filter((_, i) => !missing[i].length),
    series: drawn.map(s => ({
      ...s,
      data: s.data.filter(
        (v, i): v is number => v !== null && !missing[i].length
      ),
    })),
    noData: [
      ...built.filter(s => !drawn.includes(s)).map(s => s.label),
      ...categories.flatMap((category, i) => {
        if (!missing[i].length) return [];
        return missing[i].length === drawn.length
          ? [category]
          : [`${category} (${missing[i].join(', ')})`];
      }),
    ],
  };
}

/** The focus values that are values of `dimension`, formatted like its labels. */
export function focusLabels(
  spec: ArchitectChartSpec,
  dimension?: string | null
): Set<string> {
  if (!dimension || !spec.focus?.length) return new Set();
  const present = new Set(distinctValues(spec, dimension));
  return new Set(
    spec.focus
      .map(value => formatDimension(spec, dimension, value))
      .filter(label => present.has(label))
  );
}

/**
 * One color per series. With a focus, the focused series take the accent and the
 * rest take the neutral. Without one, several series take the palette in order, and a
 * lone series is neutral as bars (no single point to make) but the accent as a line,
 * since a pale line reads as disabled.
 */
export function seriesColors(
  spec: ArchitectChartSpec,
  labels: string[],
  palette: ChartPalette,
  mark: 'fill' | 'line'
): string[] {
  const neutral = mark === 'line' ? palette.neutralLine : palette.neutral;
  const accent = palette.series[0];
  const focused = focusLabels(spec, spec.series);
  if (focused.size) return labels.map(l => (focused.has(l) ? accent : neutral));
  if (labels.length === 1) return [mark === 'line' ? accent : neutral];
  // The SDK caps charts at the palette's length, so the fallback is only a guard.
  return labels.map((_, i) => palette.series[i] ?? neutral);
}

/** Lines, areas and radar shapes are drawn as lines; bars as fills. */
export function seriesMark(chartType: ArchitectChartType): 'fill' | 'line' {
  return chartType === 'line' || chartType === 'area' || chartType === 'radar'
    ? 'line'
    : 'fill';
}

const SERIES_CHART_TYPES: ArchitectChartType[] = [
  'line',
  'area',
  'bar',
  'horizontal_bar',
  'stacked_bar',
  'radar',
];

/** Legend entries for charts with two or more series, else none. */
export function legendEntries(
  spec: ArchitectChartSpec,
  palette: ChartPalette
): Array<{ label: string; color: string }> {
  if (!SERIES_CHART_TYPES.includes(spec.chart_type)) return [];
  const labels = buildSeries(spec).map(s => s.label);
  if (labels.length < 2) return [];
  const colors = seriesColors(
    spec,
    labels,
    palette,
    seriesMark(spec.chart_type)
  );
  return labels.map((label, i) => ({ label, color: colors[i] }));
}

/** Per-category bar colors when the focus names x values, else null. */
export function categoryColors(
  spec: ArchitectChartSpec,
  categories: string[],
  palette: ChartPalette
): string[] | null {
  const focused = focusLabels(spec, spec.x);
  if (!focused.size) return null;
  return categories.map(c =>
    focused.has(c) ? palette.series[0] : palette.neutral
  );
}

/** Value axis bounds: rates span 0-100 and scores 0-1, so bars compare honestly. */
export function valueBounds(kind: MeasureKind): {
  min?: number;
  max?: number;
} {
  if (kind === 'rate') return { min: 0, max: 100 };
  if (kind === 'score') return { min: 0, max: 1 };
  return { min: 0 };
}

// A bar's value label sits past its end, and the plot clips anything outside it.
const LABEL_HEADROOM = 1.15;

/**
 * The value-axis maximum for bars labelled with their values: past both the
 * kind's fixed top (100% for a rate) and the largest value, so the longest
 * bar's label still fits inside the plot.
 */
export function labelledAxisMax(
  kind: MeasureKind,
  values: Array<number | null>
): number | undefined {
  const numbers = values.filter((v): v is number => v !== null);
  if (numbers.length === 0) return undefined;
  const top = Math.max(valueBounds(kind).max ?? 0, ...numbers);
  return top > 0 ? top * LABEL_HEADROOM : undefined;
}

/**
 * Where a value sits between bad (0) and good (1), for heat-table shading.
 * Other kinds have no fixed scale, so they shade by size relative to the largest.
 */
export function heatPosition(
  value: number,
  kind: MeasureKind,
  maxCount: number
): number {
  if (kind === 'rate') return Math.min(Math.max(value / 100, 0), 1);
  if (kind === 'score') return Math.min(Math.max(value, 0), 1);
  return maxCount > 0 ? value / maxCount : 0;
}

/** Rates and scores have a good direction; everything else is shaded by size. */
export function hasGoodDirection(kind: MeasureKind): boolean {
  return kind === 'rate' || kind === 'score';
}

/** Table columns for the "show data" view: x, series, then the measures. */
export function dataColumns(spec: ArchitectChartSpec): string[] {
  return [
    ...[spec.x, spec.series].filter((d): d is string => Boolean(d)),
    ...spec.measures.map(m => m.key),
  ];
}
