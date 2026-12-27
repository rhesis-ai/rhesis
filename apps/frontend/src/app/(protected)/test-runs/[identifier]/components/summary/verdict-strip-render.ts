import type { CellState } from './verdict-model';
import {
  FAIL_RING_SECONDS,
  PASS_SETTLE_SECONDS,
  type RunClockFrame,
} from './run-clock';

export type VerdictPalette = Record<
  CellState,
  { color: string; alpha: number }
>;

export interface StripPaintOptions {
  width: number;
  height: number;
  dpr: number;
  cells: CellState[];
  palette: VerdictPalette;
  binned: boolean;
  frame: RunClockFrame;
  reducedMotion: boolean;
  /** Accessibility mode: vary bar height by state (see cellHeight). */
  shapeByState?: boolean;
}

const CELL_BORDER_RADIUS = 2;

/**
 * Bar height per state, as a fraction of the strip, used in accessibility
 * mode. Failures stand taller than passes so the strip reads without colour
 * (WCAG 1.4.1); bars sit on a shared baseline. Error keeps full height but is
 * drawn as an outline.
 */
const CELL_HEIGHT_FRACTION: Record<CellState, number> = {
  failed: 1,
  error: 1,
  passed: 0.5,
  scored: 0.25,
  pending: 0.25,
  na: 0.25,
  generating: 0.25,
  evaluating: 0.25,
};

/**
 * Bar height in px for a state, at least 1px so every test stays visible.
 * Without `shapeByState` every bar is full height, as in the default theme.
 */
export function cellHeight(
  state: CellState,
  stripHeight: number,
  shapeByState = false
): number {
  if (!shapeByState) return stripHeight;
  return Math.max(1, Math.round(stripHeight * CELL_HEIGHT_FRACTION[state]));
}
const MIN_CELL_WIDTH = 3;

/**
 * Pulse rates, in radians/second. Generation is a slow, calm breath; the
 * evaluation tail is urgent. Two rates rather than one so the phase a column
 * is in is legible from the corner of the eye, without reading colour.
 */
const GENERATING_FREQ = 4;
const EVALUATING_FREQ = 9;

/**
 * Oscillation depth, as a fraction of each state's base alpha. Generating
 * swings wide and stays dim; evaluating barely swings and stays bright, so
 * the two bands never overlap and the state is unambiguous at any instant of
 * the cycle.
 */
const GENERATING_DEPTH = 0.66;
const EVALUATING_DEPTH = 0.17;

/**
 * Phase lag per column. Without it every in-flight cell pulses in unison and
 * the row flashes like a warning light; with it the pulse travels rightward,
 * the same direction the frontier moves.
 */
const COLUMN_PHASE_LAG = 0.35;

/** Flat alphas under reduced motion, as fractions of the base. */
const REDUCED_GENERATING = 1.15;
const REDUCED_EVALUATING = 1;

/** Passed cells fade slightly as a run lands, moving contrast onto the failures
 *  in a run that mostly passed. Fading further washes them out on white. */
export const PASS_SETTLE_FACTOR = 0.9;

/** One "look here" moment: failures ring once as the run completes. */
const FAIL_RING_ALPHA = 0.9;
const FAIL_RING_WIDTH = 1.4;
const FAIL_RING_INSET = 1;

/**
 * Blank band kept above and below the bars, so the completion ring has
 * somewhere to be drawn. Without it the ring traced outside the bars fell
 * outside the canvas, which clips, and only its left and right edges ever
 * reached the screen.
 */
export const RING_ROOM = 2;

/**
 * States drawn as an outline. N/A is one so it can be seen without looking like
 * a result: most cells are N/A in a run with many requirements.
 */
export const isOutlined = (state: CellState) =>
  state === 'error' || state === 'na';

/** States the ring marks, and that win a bin outright -- see paintBinned. */
const isFailure = (state: CellState) => state === 'failed' || state === 'error';

const MAX_LISTED_FAILURES = 5;
const TRUNCATED_FAILURE_EXAMPLES = 3;

function easeOutCubic(x: number): number {
  return 1 - Math.pow(1 - x, 3);
}

function clamp01(x: number): number {
  return x < 0 ? 0 : x > 1 ? 1 : x;
}

// Rounds a cell's corners when the canvas supports it (broadly available;
// falls back to a square corner on an environment that doesn't). Radius is
// clamped to half the smaller dimension so a thin sliver never blobs out
// into an ellipse.
function tracePerCellShape(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  w: number,
  h: number,
  radius: number = CELL_BORDER_RADIUS
): void {
  ctx.beginPath();
  const r = Math.max(0, Math.min(radius, w / 2, h / 2));
  if (typeof ctx.roundRect === 'function') {
    ctx.roundRect(x, y, w, h, r);
  } else {
    ctx.rect(x, y, w, h);
  }
}

/**
 * Alpha for one cell this frame: the palette's base, modulated by the pulse
 * while in flight and by the completion fade once the run has landed.
 */
export function alphaFor(
  state: CellState,
  columnIndex: number,
  palette: VerdictPalette,
  frame: RunClockFrame,
  reducedMotion: boolean
): number {
  const base = palette[state].alpha;

  if (state === 'generating' || state === 'evaluating') {
    const isGenerating = state === 'generating';
    if (reducedMotion) {
      return base * (isGenerating ? REDUCED_GENERATING : REDUCED_EVALUATING);
    }
    const freq = isGenerating ? GENERATING_FREQ : EVALUATING_FREQ;
    const depth = isGenerating ? GENERATING_DEPTH : EVALUATING_DEPTH;
    // Wall time, not run time: the pulse says "this is in flight", which is
    // a property of the display. Driving it from `clock` made it oscillate
    // at REPLAY_RATE during a catch-up, reading as flicker.
    const phase = freq * frame.wall - COLUMN_PHASE_LAG * columnIndex;
    return clamp01(base * (1 + depth * Math.sin(phase)));
  }

  if (state === 'passed' && frame.sinceComplete >= 0) {
    const settle = reducedMotion
      ? 1
      : easeOutCubic(clamp01(frame.sinceComplete / PASS_SETTLE_SECONDS));
    return base * (1 - (1 - PASS_SETTLE_FACTOR) * settle);
  }

  return base;
}

/** Ring opacity for a just-failed cell, or 0 once the pulse has expired. */
export function failRingAlpha(
  frame: RunClockFrame,
  reducedMotion: boolean
): number {
  if (reducedMotion) return 0;
  const age = frame.sinceComplete;
  if (age < 0 || age >= FAIL_RING_SECONDS) return 0;
  return (1 - age / FAIL_RING_SECONDS) * FAIL_RING_ALPHA;
}

// Canvas is opaque to assistive tech, so this is the strip's only text
// equivalent. Test positions are 1-indexed (a human ordinal, not the raw id).
export function describeStrip(label: string, cells: CellState[]): string {
  const total = cells.length;
  if (total === 0) return `${label}: no tests.`;

  const passed = cells.filter(c => c === 'passed').length;
  const failurePositions: number[] = [];
  cells.forEach((c, i) => {
    if (c === 'failed' || c === 'error') failurePositions.push(i + 1);
  });

  // Mid-run, say how many are unresolved, or "0 of 5 passed" reads as 5 failures.
  const running = cells.filter(
    c => c === 'pending' || c === 'generating' || c === 'evaluating'
  ).length;
  const summary =
    running > 0
      ? `${label}: ${passed} of ${total} tests passed, ${running} still running.`
      : `${label}: ${passed} of ${total} tests passed.`;
  if (failurePositions.length === 0) return summary;

  if (failurePositions.length === 1) {
    return `${summary} Failure at test ${failurePositions[0]}.`;
  }
  if (failurePositions.length <= MAX_LISTED_FAILURES) {
    return `${summary} Failures at tests ${failurePositions.join(', ')}.`;
  }
  const shown = failurePositions.slice(0, TRUNCATED_FAILURE_EXAMPLES);
  const rest = failurePositions.length - shown.length;
  return `${summary} Failures at tests ${shown.join(', ')} and ${rest} others.`;
}

// Width-aware: a narrower strip (e.g. the 230px Numbers+shape strip) crosses
// into binning at a lower cell count than a wide one (e.g. Detail's 1fr) --
// that's correct, not a bug. Below MIN_CELL_WIDTH a per-cell strip
// degenerates into a hairline with no visible gap between cells anyway.
export function shouldBin(
  cellCount: number,
  widthPx: number,
  minCellPx: number = MIN_CELL_WIDTH
): boolean {
  return cellCount > 0 && widthPx / cellCount < minCellPx;
}

/**
 * Where the bars live inside the canvas: the full height less the ring's
 * room at each end. A strip too short to spare it gives up the room rather
 * than the bars.
 */
export function barBand(height: number): {
  top: number;
  bottom: number;
  height: number;
} {
  const room = height > RING_ROOM * 4 ? RING_ROOM : 0;
  return { top: room, bottom: height - room, height: height - room * 2 };
}

export function paintStrip(
  ctx: CanvasRenderingContext2D,
  opts: StripPaintOptions
): void {
  const { width, height, dpr, cells, binned } = opts;
  if (width <= 0 || height <= 0 || cells.length === 0) return;

  ctx.clearRect(0, 0, width * dpr, height * dpr);
  ctx.save();
  ctx.scale(dpr, dpr);

  if (binned) {
    paintBinned(ctx, opts);
  } else {
    paintPerCell(ctx, opts);
  }

  ctx.restore();
}

function paintPerCell(
  ctx: CanvasRenderingContext2D,
  opts: StripPaintOptions
): void {
  const { width, height, cells, palette, frame, reducedMotion, shapeByState } =
    opts;
  // No max: a strip with few tests fills the full width rather than
  // clustering a handful of fixed-size cells at the left edge.
  const drawWidth = width / cells.length;
  const gap = cells.length > 1 ? 1 : 0;
  const cellWidth = Math.max(1, drawWidth - gap);
  const ringAlpha = failRingAlpha(frame, reducedMotion);
  const bars = barBand(height);

  for (let i = 0; i < cells.length; i++) {
    const state = cells[i];
    const entry = palette[state];
    const x = i * drawWidth;

    ctx.globalAlpha = alphaFor(state, i, palette, frame, reducedMotion);

    const h = cellHeight(state, bars.height, shapeByState);
    if (isOutlined(state)) {
      ctx.strokeStyle = entry.color;
      ctx.lineWidth = 1;
      tracePerCellShape(
        ctx,
        x + 0.5,
        bars.bottom - h + 0.5,
        cellWidth - 1,
        h - 1
      );
      ctx.stroke();
    } else {
      ctx.fillStyle = entry.color;
      tracePerCellShape(ctx, x, bars.bottom - h, cellWidth, h);
      ctx.fill();
    }

    if (ringAlpha > 0 && isFailure(state)) {
      // Clamped to the canvas, so the first and last cells keep a full ring
      // rather than losing the edge nearest the end of the strip.
      const half = FAIL_RING_WIDTH / 2;
      const left = Math.max(half, x - FAIL_RING_INSET);
      const right = Math.min(width - half, x + cellWidth + FAIL_RING_INSET);
      ctx.globalAlpha = ringAlpha;
      ctx.strokeStyle = entry.color;
      ctx.lineWidth = FAIL_RING_WIDTH;
      tracePerCellShape(
        ctx,
        left,
        bars.top - FAIL_RING_INSET,
        right - left,
        bars.height + FAIL_RING_INSET * 2,
        CELL_BORDER_RADIUS + 1
      );
      ctx.stroke();
    }
  }

  ctx.globalAlpha = 1;
}

function paintBinned(
  ctx: CanvasRenderingContext2D,
  opts: StripPaintOptions
): void {
  const { width, height, cells, palette, frame, reducedMotion } = opts;
  const binCount = Math.max(1, Math.floor(width));
  const ringAlpha = failRingAlpha(frame, reducedMotion);
  const bars = barBand(height);

  for (let col = 0; col < binCount; col++) {
    const startIdx = Math.floor((col / binCount) * cells.length);
    const endIdx = Math.floor(((col + 1) / binCount) * cells.length);
    if (startIdx >= endIdx) continue;

    const state = binState(cells, startIdx, endIdx);

    // Bucket index drives the phase, so the frontier still reads as a
    // shimmering band a few buckets wide.
    ctx.globalAlpha = alphaFor(state, col, palette, frame, reducedMotion);
    const h = cellHeight(state, bars.height, opts.shapeByState);
    ctx.fillStyle = palette[state].color;
    if (state === 'na') {
      // Side by side these read as one outlined block.
      ctx.fillRect(col, bars.bottom - h, 1, 1);
      ctx.fillRect(col, bars.bottom - 1, 1, 1);
    } else {
      ctx.fillRect(col, bars.bottom - h, 1, h);
    }

    // A ring has nowhere to go around a one-pixel column, so the completion
    // moment widens the failure instead: the same "look here", at a density
    // where an outline would be invisible.
    if (ringAlpha > 0 && isFailure(state)) {
      ctx.globalAlpha = Math.max(ctx.globalAlpha, ringAlpha);
      ctx.fillRect(col - 1, bars.top, 3, bars.height);
    }
  }

  ctx.globalAlpha = 1;
}

/**
 * The state a bin reads as.
 *
 * A failure wins outright rather than on count. Taking the most common state
 * instead let a lone red cell lose to the passes sharing its pixel, so a run
 * with more tests than the strip has pixels could paint entirely green while
 * its own aria-label listed failures.
 */
export function binState(
  cells: CellState[],
  startIdx: number,
  endIdx: number
): CellState {
  let sawError = false;
  const counts = new Map<CellState, number>();
  for (let i = startIdx; i < endIdx; i++) {
    const cell = cells[i];
    if (cell === 'failed') return 'failed';
    if (cell === 'error') sawError = true;
    counts.set(cell, (counts.get(cell) ?? 0) + 1);
  }
  if (sawError) return 'error';

  let dominant: CellState = 'pending';
  let maxCount = 0;
  for (const [state, count] of counts) {
    if (count > maxCount) {
      maxCount = count;
      dominant = state;
    }
  }
  return dominant;
}
