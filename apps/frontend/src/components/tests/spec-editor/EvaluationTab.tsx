'use client';

import * as React from 'react';
import {
  Alert,
  Box,
  Button,
  CircularProgress,
  Collapse,
  IconButton,
  Link,
  Paper,
  TextField,
  Tooltip,
  Typography,
} from '@mui/material';
import AddIcon from '@mui/icons-material/Add';
import CloseIcon from '@mui/icons-material/Close';
import AssignMetricsDrawer from '@/components/common/AssignMetricsDrawer';
import GridBadge from '@/components/common/GridBadge';
import { BORDER_RADIUS } from '@/styles/theme-constants';
import type { ExpectedToolCall } from '@/utils/api-client/interfaces/expected-tool-calls';
import type { TestMetric } from '@/utils/api-client/interfaces/test-spec';
import {
  EVALUATION_SOURCE_KIND,
  type AttachedMetric,
  type EvaluationMetric,
  type EvaluationSource,
  type TestEvaluationEntry,
} from '@/utils/api-client/interfaces/tests';
import {
  type JudgeTexts,
  expectedIn,
  takesNames,
} from '@/constants/question-names';
import { METRIC_TARGET } from '@/utils/metric-targets';
import { pinnedPlace } from '@/utils/test-spec';
import {
  type ConfigDraft,
  sentDrafts,
  setMessage,
  userDrafts,
} from './config-draft';
import { listCalls } from './expected-tool-calls-draft';
import TestInterpretation from './TestInterpretation';
import TestMetricDialog from './TestMetricDialog';
import ToolCallsField from './ToolCallsField';
import { METRIC_COPY, SPEC_COPY } from './strings';

const NEED = {
  RESPONSE: 'response',
  TOOL_CALLS: 'tool_calls',
  GOAL: 'goal',
  RESTRICTIONS: 'restrictions',
  CONTEXT: 'context',
  /** Any of them: a question asking for `{{ expected }}`. */
  ANY: 'expected',
} as const;

const NEW_METRIC_TARGET = { on: METRIC_TARGET.TURN };

interface EvaluationTabProps {
  testId: string;
  draft: ConfigDraft;
  setDraft: (next: ConfigDraft) => void;
  isEditing: boolean;
  showErrors: boolean;
  /** Undefined while loading. */
  entries: TestEvaluationEntry[] | undefined;
  entriesFailed: boolean;
  /** The test's attached metrics as last saved. */
  attachedMetrics: AttachedMetric[];
  /** The saved test has a simulation goal, so it has a reading to show. */
  interpretable: boolean;
  /** Metrics picked since the card opened for editing; the card holds them between tabs. */
  picked: PickedMetric[];
  setPicked: React.Dispatch<React.SetStateAction<PickedMetric[]>>;
  /** Opens a turn's expected response, by its message key. Absent when the test is read-only. */
  writeResponse?: (key: string) => void;
}

/** A metric just attached, which the API hasn't listed yet. */
export interface PickedMetric {
  metric: EvaluationMetric;
  needs?: string[];
}

interface Row {
  key: string;
  metric: EvaluationMetric;
  /** The reference values it reads, as the API lists them; undefined until it has. */
  needs?: string[];
  sources: string[];
  attached: boolean;
  own?: TestMetric;
}

function needsOf({ needs, metric }: Pick<Row, 'needs' | 'metric'>): string[] {
  return needs ?? (metric.requires_ground_truth ? [NEED.RESPONSE] : []);
}

/** What a judge as written needs, before the API has read it. */
function writtenNeeds(
  metric: Pick<TestMetric, 'class_name' | 'requires_ground_truth'> & JudgeTexts
): string[] | undefined {
  if (!takesNames(metric.class_name)) return undefined;
  return [
    ...(metric.requires_ground_truth ? [NEED.RESPONSE] : []),
    ...expectedIn(metric),
  ];
}

function sourceLine(source: EvaluationSource): string | null {
  if (source.kind === EVALUATION_SOURCE_KIND.TEST_SET) {
    return SPEC_COPY.FROM_TEST_SET(source.name ?? '');
  }
  if (source.kind === EVALUATION_SOURCE_KIND.REQUIREMENT) {
    return SPEC_COPY.FROM_REQUIREMENT;
  }
  if (source.kind === EVALUATION_SOURCE_KIND.PROJECT) {
    return SPEC_COPY.FROM_PROJECT;
  }
  return null;
}

function ownMetric(metric: TestMetric): EvaluationMetric {
  return {
    id: metric.id,
    name: metric.name,
    description: metric.description,
    backend: metric.backend,
    score_type: metric.score_type,
    class_name: metric.class_name,
    requires_ground_truth: metric.requires_ground_truth,
    target: metric.target,
  };
}

function callLabel(call: ExpectedToolCall): string {
  if (!call.arguments) return call.name;
  const args = Object.entries(call.arguments)
    .map(([key, value]) => `${key}=${JSON.stringify(value)}`)
    .join(', ');
  return `${call.name}(${args})`;
}

function CallChips({ calls }: { calls: ExpectedToolCall[] | null }) {
  if (!calls?.length) {
    return (
      <Typography variant="body2" color="text.secondary">
        {calls ? SPEC_COPY.NO_CALLS_HINT : SPEC_COPY.NO_TOOL_CALLS}
      </Typography>
    );
  }
  return (
    <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap' }}>
      {calls.map((call, index) => (
        <GridBadge
          // Read-only and never reordered; the same call can repeat.
          // eslint-disable-next-line react/no-array-index-key
          key={`${call.name}-${index}`}
          size="detail"
          label={callLabel(call)}
        />
      ))}
    </Box>
  );
}

/** What the search should find in each sent turn. */
function ExpectedContext({
  draft,
  setDraft,
  isEditing,
}: Pick<EvaluationTabProps, 'draft' | 'setDraft' | 'isEditing'>) {
  const sent = sentDrafts(draft);
  const written = sent.filter(({ item }) => item.context.length > 0);
  // Adding or removing a text moves the keyboard to where the next step is.
  const focusNext = React.useRef<string | null>(null);
  const focusOn = (key: string) => (element: HTMLElement | null) => {
    if (!element || focusNext.current !== key) return;
    focusNext.current = null;
    element.focus();
  };
  if (!isEditing && !written.length) {
    return (
      <Typography variant="body2" color="text.secondary">
        {SPEC_COPY.NO_CONTEXT}
      </Typography>
    );
  }
  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1.5 }}>
      {(isEditing ? sent : written).map(({ item, place }) => {
        const save = (context: string[], focus?: number) => {
          setDraft(setMessage(draft, item.key, { context }));
          if (focus !== undefined) focusNext.current = `${item.key}-${focus}`;
        };
        return (
          <Box
            key={item.key}
            sx={{ display: 'flex', flexDirection: 'column', gap: 1 }}
          >
            {sent.length > 1 && (
              <Typography variant="caption" color="text.secondary">
                {SPEC_COPY.CONTEXT_FOR(place, item.message.content)}
              </Typography>
            )}
            {item.context.map((text, index) =>
              isEditing ? (
                <Box
                  // Plain texts with no id of their own.
                  // eslint-disable-next-line react/no-array-index-key
                  key={index}
                  sx={{ display: 'flex', alignItems: 'flex-start', gap: 1 }}
                >
                  <TextField
                    fullWidth
                    size="small"
                    multiline
                    label={SPEC_COPY.CONTEXT_ITEM(place, index)}
                    inputRef={focusOn(`${item.key}-${index}`)}
                    value={text}
                    onChange={e =>
                      save(
                        item.context.map((c, i) =>
                          i === index ? e.target.value : c
                        )
                      )
                    }
                  />
                  <IconButton
                    size="small"
                    aria-label={SPEC_COPY.REMOVE_CONTEXT(place, index)}
                    onClick={() =>
                      save(
                        item.context.filter((_, i) => i !== index),
                        // The text after it, or the Add button after the last.
                        index
                      )
                    }
                  >
                    <CloseIcon fontSize="small" />
                  </IconButton>
                </Box>
              ) : (
                <Typography
                  // eslint-disable-next-line react/no-array-index-key
                  key={index}
                  variant="body2"
                  sx={{ whiteSpace: 'pre-wrap' }}
                >
                  {text}
                </Typography>
              )
            )}
            {isEditing && (
              <Box>
                <Button
                  size="small"
                  startIcon={<AddIcon />}
                  ref={focusOn(`${item.key}-${item.context.length}`)}
                  onClick={() =>
                    save([...item.context, ''], item.context.length)
                  }
                >
                  {SPEC_COPY.ADD_CONTEXT}
                </Button>
              </Box>
            )}
          </Box>
        );
      })}
    </Box>
  );
}

/** The metrics that judge this test, where each comes from, and what they compare with. */
export default function EvaluationTab({
  testId,
  draft,
  setDraft,
  isEditing,
  showErrors,
  entries,
  entriesFailed,
  attachedMetrics,
  interpretable,
  picked,
  setPicked,
  writeResponse,
}: EvaluationTabProps) {
  const [drawerOpen, setDrawerOpen] = React.useState(false);
  // undefined: closed; null: writing a new one.
  const [editingOwn, setEditingOwn] = React.useState<
    TestMetric | null | undefined
  >(undefined);
  const [showReading, setShowReading] = React.useState(false);
  const readingId = React.useId();

  const known = React.useMemo(() => {
    const map = new Map<string, EvaluationMetric>();
    attachedMetrics.forEach(m =>
      map.set(String(m.id), { ...m, id: String(m.id) })
    );
    entries?.forEach(e => map.set(String(e.metric.id), e.metric));
    picked.forEach(({ metric }) => map.set(metric.id, metric));
    return map;
  }, [attachedMetrics, entries, picked]);

  const needsById = new Map(entries?.map(e => [String(e.metric.id), e.needs]));
  const pickedNeeds = new Map(picked.map(p => [p.metric.id, p.needs]));
  const ownIds = new Set(draft.metrics.map(m => m.id));
  const attached = new Set(draft.attachedIds);
  const rows: Row[] = [];
  const listed = new Set<string>();
  for (const entry of entries ?? []) {
    const id = String(entry.metric.id);
    if (entry.own || ownIds.has(id)) continue;
    const sources = entry.sources
      .map(sourceLine)
      .filter((line): line is string => !!line);
    if (!sources.length && !attached.has(id)) continue;
    // Goal Achievement is a default of every project, and has nothing to say here.
    const onlyDefault =
      !attached.has(id) &&
      entry.sources.every(s => s.kind === EVALUATION_SOURCE_KIND.PROJECT);
    if (onlyDefault && entry.needs?.includes(NEED.GOAL) && !draft.simulate) {
      continue;
    }
    rows.push({
      key: id,
      metric: entry.metric,
      needs: entry.needs,
      sources,
      attached: attached.has(id),
    });
    listed.add(id);
  }
  for (const id of draft.attachedIds) {
    if (listed.has(id)) continue;
    const metric = known.get(id);
    rows.push({
      key: id,
      metric: metric ?? { id, name: id },
      needs: needsById.get(id) ?? pickedNeeds.get(id),
      sources: [],
      attached: true,
    });
  }
  for (const metric of draft.metrics) {
    rows.push({
      key: metric.id,
      metric: ownMetric(metric),
      needs: writtenNeeds(metric) ?? needsById.get(metric.id),
      sources: [],
      attached: false,
      own: metric,
    });
  }

  const takenIds = React.useMemo(
    () => new Set(rows.map(row => row.key)),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- rows is rebuilt each render
    [JSON.stringify(rows.map(row => row.key))]
  );

  const callsNeeded = rows.some(row => needsOf(row).includes(NEED.TOOL_CALLS));
  const contextNeeded = rows.some(row => needsOf(row).includes(NEED.CONTEXT));
  const sent = sentDrafts(draft);
  const anyContext = sent.some(({ item }) => item.context.length > 0);
  const withoutResponse = sent.filter(({ item }) => !item.response.trim());
  const testCalls = listCalls(draft.calls);
  const turnCalls = sent.filter(({ item }) => item.calls.expected);
  const nothingExpected =
    !draft.simulate &&
    withoutResponse.length === sent.length &&
    !anyContext &&
    !turnCalls.length &&
    testCalls === null;

  const saveOwn = (metric: TestMetric) => {
    const exists = draft.metrics.some(m => m.id === metric.id);
    setDraft({
      ...draft,
      metrics: exists
        ? draft.metrics.map(m => (m.id === metric.id ? metric : m))
        : [...draft.metrics, metric],
    });
    setEditingOwn(undefined);
  };

  const removeRow = (row: Row) =>
    setDraft(
      row.own
        ? { ...draft, metrics: draft.metrics.filter(m => m.id !== row.key) }
        : {
            ...draft,
            attachedIds: draft.attachedIds.filter(id => id !== row.key),
          }
    );

  const describe = (row: Row): React.ReactNode => {
    const needs = needsOf(row);
    if (needs.includes(NEED.GOAL)) {
      return draft.simulate
        ? SPEC_COPY.READS_GOAL(row.metric.name)
        : SPEC_COPY.NEEDS_SIMULATION(row.metric.name);
    }
    if (needs.includes(NEED.RESPONSE)) {
      return SPEC_COPY.COMPARES_RESPONSE(row.metric.name);
    }
    return row.metric.description;
  };

  /** Why a metric can't judge yet, and the turn to write an expected response in. */
  const lacking = (row: Row): { why: string; write?: string } | null => {
    const needs = needsOf(row);
    const pin = row.own ? pinnedPlace(row.own) : null;
    // A pin past the written turns is on one Penelope plays.
    const written = pin !== null && pin < userDrafts(draft).length;
    if (written && !sent.some(({ place }) => place === pin)) {
      return { why: SPEC_COPY.PINNED_TO_HISTORY(pin) };
    }
    const judged = ({ place }: { place: number }) =>
      pin === null || place === pin;
    const missing = (what: string, turns: typeof sent) =>
      sent.length === 1
        ? SPEC_COPY.TEST_LACKS(what)
        : SPEC_COPY.TURNS_LACK(
            what,
            turns.map(({ place }) => place)
          );
    const noResponse = withoutResponse.filter(judged);
    if (needs.includes(NEED.RESPONSE) && noResponse.length) {
      return {
        why: missing(SPEC_COPY.A_RESPONSE, noResponse),
        write: noResponse[0].item.key,
      };
    }
    const noContext = sent.filter(
      turn => judged(turn) && !turn.item.context.length
    );
    if (needs.includes(NEED.CONTEXT) && noContext.length) {
      return { why: missing(SPEC_COPY.A_CONTEXT, noContext) };
    }
    if (
      needs.includes(NEED.TOOL_CALLS) &&
      testCalls === null &&
      !turnCalls.length
    ) {
      return { why: SPEC_COPY.TEST_LACKS(SPEC_COPY.SOME_CALLS) };
    }
    if (
      needs.includes(NEED.RESTRICTIONS) &&
      !(draft.simulate && draft.simulation.restrictions?.trim())
    ) {
      return { why: SPEC_COPY.TEST_LACKS(SPEC_COPY.SOME_RESTRICTIONS) };
    }
    return needs.includes(NEED.ANY) && nothingExpected
      ? { why: SPEC_COPY.NOTHING_EXPECTED, write: noResponse[0]?.item.key }
      : null;
  };

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
      <Typography variant="body2" color="text.secondary">
        {SPEC_COPY.EVALUATION_HINT}
      </Typography>
      {entriesFailed && (
        <Alert severity="warning">{SPEC_COPY.LOAD_EVALUATION_FAILED}</Alert>
      )}
      {entries === undefined && !entriesFailed && (
        <CircularProgress size={20} />
      )}
      {entries !== undefined && rows.length === 0 && (
        <Typography variant="body2" color="text.secondary">
          {SPEC_COPY.NO_METRICS}
        </Typography>
      )}
      {rows.map(row => {
        const place = row.own ? pinnedPlace(row.own) : null;
        const removable = isEditing && (row.attached || !!row.own);
        const origin = row.own
          ? [SPEC_COPY.WRITTEN_FOR_TEST]
          : [
              ...row.sources,
              ...(row.attached ? [SPEC_COPY.ADDED_ON_TEST] : []),
            ];
        const lack = lacking(row);
        const says = describe(row);
        const needsGoalMissing =
          needsOf(row).includes(NEED.GOAL) && !draft.simulate;
        return (
          <Paper
            key={row.key}
            variant="outlined"
            sx={{
              p: 2,
              borderRadius: BORDER_RADIUS.sm,
              display: 'flex',
              flexDirection: 'column',
              gap: 1,
            }}
          >
            <Box
              sx={{
                display: 'flex',
                alignItems: 'baseline',
                gap: 1,
                flexWrap: 'wrap',
              }}
            >
              {isEditing && row.own ? (
                <Link
                  component="button"
                  type="button"
                  underline="hover"
                  variant="subtitle2"
                  onClick={() => setEditingOwn(row.own)}
                  aria-label={METRIC_COPY.EDIT(row.metric.name)}
                >
                  {row.metric.name}
                </Link>
              ) : (
                <Typography variant="subtitle2" component="h3">
                  {row.metric.name}
                </Typography>
              )}
              {place !== null && (
                <Typography variant="caption" color="text.secondary">
                  {SPEC_COPY.ON_TURN(place)}
                </Typography>
              )}
              <Box sx={{ flexGrow: 1 }} />
              {removable && (
                <Tooltip title={SPEC_COPY.REMOVE_METRIC(row.metric.name)}>
                  <IconButton
                    size="small"
                    aria-label={SPEC_COPY.REMOVE_METRIC(row.metric.name)}
                    onClick={() => removeRow(row)}
                  >
                    <CloseIcon fontSize="small" />
                  </IconButton>
                </Tooltip>
              )}
            </Box>
            <Box sx={{ display: 'flex', flexDirection: 'column' }}>
              {origin.map(line => (
                <Typography key={line} variant="caption" color="text.secondary">
                  {line}
                </Typography>
              ))}
            </Box>
            {lack ? (
              <Typography variant="body2" color="warning.main">
                {lack.why}{' '}
                {writeResponse && lack.write && (
                  <Link
                    component="button"
                    type="button"
                    variant="body2"
                    onClick={() => lack.write && writeResponse(lack.write)}
                  >
                    {SPEC_COPY.WRITE_RESPONSE}
                  </Link>
                )}
              </Typography>
            ) : (
              says && (
                <Typography
                  variant="body2"
                  color={needsGoalMissing ? 'warning.main' : 'text.secondary'}
                >
                  {says}
                </Typography>
              )
            )}
          </Paper>
        );
      })}
      {isEditing && (
        <Box>
          <Button
            size="small"
            variant="outlined"
            startIcon={<AddIcon />}
            onClick={() => setDrawerOpen(true)}
          >
            {SPEC_COPY.ADD_METRIC}
          </Button>
        </Box>
      )}
      {rows.some(row => row.sources.length > 0) && (
        <Typography variant="caption" color="text.secondary">
          {SPEC_COPY.INHERITED_HINT}
        </Typography>
      )}

      {(isEditing || callsNeeded || testCalls !== null) && (
        <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1 }}>
          <Typography variant="subtitle2" component="h3">
            {SPEC_COPY.TOOL_CALLS}
          </Typography>
          <Typography variant="caption" color="text.secondary">
            {SPEC_COPY.TOOL_CALLS_HINT}
          </Typography>
          {isEditing ? (
            <ToolCallsField
              list={draft.calls}
              onChange={calls => setDraft({ ...draft, calls })}
              label={SPEC_COPY.TOOL_CALLS}
              idPrefix="test-calls"
              isEditing
              showErrors={showErrors}
            />
          ) : (
            <CallChips calls={testCalls} />
          )}
        </Box>
      )}
      {turnCalls.map(({ item, place }) => (
        <Box
          key={item.key}
          sx={{ display: 'flex', flexDirection: 'column', gap: 1 }}
        >
          <Typography variant="subtitle2" component="h3">
            {SPEC_COPY.TURN_TOOL_CALLS(place)}
          </Typography>
          {isEditing ? (
            <ToolCallsField
              list={item.calls}
              onChange={calls =>
                setDraft(setMessage(draft, item.key, { calls }))
              }
              label={SPEC_COPY.TURN_TOOL_CALLS(place)}
              idPrefix={`reply-${item.key}-calls`}
              isEditing
              showErrors={showErrors}
            />
          ) : (
            <CallChips calls={listCalls(item.calls)} />
          )}
        </Box>
      ))}

      {(isEditing || contextNeeded || anyContext) &&
        draft.messages.length > 0 && (
          <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1 }}>
            <Typography variant="subtitle2" component="h3">
              {SPEC_COPY.CONTEXT}
            </Typography>
            <Typography variant="caption" color="text.secondary">
              {SPEC_COPY.CONTEXT_HINT}
            </Typography>
            <ExpectedContext
              draft={draft}
              setDraft={setDraft}
              isEditing={isEditing}
            />
          </Box>
        )}

      {interpretable && draft.simulate && (
        <Box>
          <Link
            component="button"
            type="button"
            underline="hover"
            variant="body2"
            aria-expanded={showReading}
            aria-controls={readingId}
            onClick={() => setShowReading(!showReading)}
          >
            {showReading
              ? SPEC_COPY.HIDE_INTERPRETATION
              : SPEC_COPY.INTERPRETATION}
          </Link>
          <Collapse in={showReading} id={readingId} unmountOnExit>
            <Box sx={{ mt: 1.5 }}>
              <TestInterpretation testId={testId} />
            </Box>
          </Collapse>
        </Box>
      )}

      <AssignMetricsDrawer
        open={drawerOpen}
        onClose={() => setDrawerOpen(false)}
        takenIds={takenIds}
        onAssign={async metrics => {
          setPicked(prev => [
            ...prev,
            ...metrics.map(m => ({
              metric: {
                id: String(m.id),
                name: m.name,
                description: m.description,
                backend: m.backend_type?.type_value ?? null,
                score_type: m.score_type ?? null,
                class_name: m.class_name ?? null,
                requires_ground_truth: m.ground_truth_required ?? null,
              },
              needs: writtenNeeds({
                ...m,
                class_name: m.class_name ?? '',
                requires_ground_truth: m.ground_truth_required,
              }),
            })),
          ]);
          setDraft({
            ...draft,
            attachedIds: [
              ...draft.attachedIds,
              ...metrics.map(m => String(m.id)),
            ],
          });
        }}
        onCreateNew={() => {
          setDrawerOpen(false);
          setEditingOwn(null);
        }}
        createNewLabel={METRIC_COPY.WRITE_FOR_TEST}
      />
      {editingOwn !== undefined && (
        <TestMetricDialog
          open
          metric={editingOwn}
          defaultTarget={NEW_METRIC_TARGET}
          takenNames={draft.metrics
            .filter(m => m.id !== editingOwn?.id)
            .map(m => m.name)}
          onClose={() => setEditingOwn(undefined)}
          onSave={saveOwn}
        />
      )}
    </Box>
  );
}
