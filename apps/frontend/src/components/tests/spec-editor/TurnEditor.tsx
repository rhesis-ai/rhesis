'use client';

import * as React from 'react';
import {
  Accordion,
  AccordionDetails,
  AccordionSummary,
  Autocomplete,
  Box,
  Chip,
  FormControlLabel,
  IconButton,
  Paper,
  Switch,
  TextField,
  Tooltip,
  Typography,
} from '@mui/material';
import ArrowDownwardIcon from '@mui/icons-material/ArrowDownward';
import ArrowUpwardIcon from '@mui/icons-material/ArrowUpward';
import DeleteOutlineIcon from '@mui/icons-material/DeleteOutline';
import ExpandMoreIcon from '@mui/icons-material/ExpandMore';
import { BORDER_RADIUS } from '@/styles/theme-constants';
import type { FileResponse } from '@/utils/api-client/interfaces/file';
import type { TestMetric } from '@/utils/api-client/interfaces/test-spec';
import { isGiven, pinnedTurn, turnTarget } from '@/utils/test-spec';
import { listCalls } from './expected-tool-calls-draft';
import type { TurnDraft } from './spec-draft';
import SpecTextField from './SpecTextField';
import TestMetricList from './TestMetricList';
import ToolCallsField from './ToolCallsField';
import { SPEC_COPY } from './strings';

interface TurnEditorProps {
  /** Scopes element ids to one editor, since a page can hold two. */
  idPrefix: string;
  draft: TurnDraft;
  index: number;
  count: number;
  isEditing: boolean;
  showErrors: boolean;
  /** The endpoint can't take message history, so a given turn can't reach it. */
  historyRefused?: boolean;
  /** The test's files, which any turn can send. */
  files: FileResponse[];
  /** Files already on another turn. */
  takenFiles: Set<string>;
  metrics: TestMetric[];
  onChange: (draft: TurnDraft) => void;
  onMetricsChange: (metrics: TestMetric[]) => void;
  /** Switches the turn to or from given history; the parent drops its pinned metrics. */
  onGivenChange: (given: boolean) => void;
  onMove: (to: number) => void;
  onRemove: () => void;
}

function TurnActions({
  index,
  count,
  onMove,
  onRemove,
}: Pick<TurnEditorProps, 'index' | 'count' | 'onMove' | 'onRemove'>) {
  const turn = SPEC_COPY.TURN(index);
  return (
    <Box sx={{ display: 'flex' }}>
      <Tooltip title={SPEC_COPY.MOVE_UP}>
        <span>
          <IconButton
            aria-label={`${SPEC_COPY.MOVE_UP}: ${turn}`}
            disabled={index === 0}
            onClick={() => onMove(index - 1)}
          >
            <ArrowUpwardIcon />
          </IconButton>
        </span>
      </Tooltip>
      <Tooltip title={SPEC_COPY.MOVE_DOWN}>
        <span>
          <IconButton
            aria-label={`${SPEC_COPY.MOVE_DOWN}: ${turn}`}
            disabled={index === count - 1}
            onClick={() => onMove(index + 1)}
          >
            <ArrowDownwardIcon />
          </IconButton>
        </span>
      </Tooltip>
      <Tooltip title={SPEC_COPY.REMOVE_TURN}>
        <IconButton
          aria-label={`${SPEC_COPY.REMOVE_TURN}: ${turn}`}
          onClick={onRemove}
        >
          <DeleteOutlineIcon />
        </IconButton>
      </Tooltip>
    </Box>
  );
}

function TurnFiles({
  draft,
  files,
  takenFiles,
  isEditing,
  label,
  onChange,
}: Pick<
  TurnEditorProps,
  'draft' | 'files' | 'takenFiles' | 'isEditing' | 'onChange'
> & {
  label: string;
}) {
  const chosen = new Set(draft.turn.files ?? []);
  const value = files.filter(file => chosen.has(file.id));
  if (!isEditing) {
    return value.length ? (
      <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap' }}>
        {value.map(file => (
          <Chip key={file.id} size="small" label={file.filename} />
        ))}
      </Box>
    ) : null;
  }
  if (!files.length) {
    return (
      <Typography variant="body2" color="text.secondary">
        {SPEC_COPY.NO_FILES}
      </Typography>
    );
  }
  return (
    <Autocomplete
      multiple
      options={files.filter(file => !takenFiles.has(file.id))}
      value={value}
      getOptionLabel={file => file.filename}
      isOptionEqualToValue={(a, b) => a.id === b.id}
      onChange={(_e, next) =>
        onChange({
          ...draft,
          turn: { ...draft.turn, files: next.map(file => file.id) },
        })
      }
      renderInput={params => <TextField {...params} label={label} />}
    />
  );
}

export function turnHeadingId(idPrefix: string, key: string): string {
  return `${idPrefix}-${key}-heading`;
}

/** One written turn: what the user says, its files, and what it expects or was given. */
export default function TurnEditor(props: TurnEditorProps) {
  const {
    idPrefix,
    draft,
    index,
    isEditing,
    showErrors,
    historyRefused = false,
    metrics,
    onChange,
    onMetricsChange,
    onGivenChange,
  } = props;
  const headingId = turnHeadingId(idPrefix, draft.key);
  const { turn } = draft;
  const given = isGiven(turn);
  const setTurn = (changes: Partial<TurnDraft['turn']>) =>
    onChange({ ...draft, turn: { ...draft.turn, ...changes } });
  const turnMetrics = metrics.filter(m => pinnedTurn(m) === index);
  const target = React.useMemo(() => turnTarget(index), [index]);
  const calls = listCalls(draft.calls);
  const hasExpected = !!turn.expect?.response?.trim() || calls !== null;
  const turnLabel = SPEC_COPY.TURN(index);
  const refused = given && historyRefused;

  return (
    <Paper
      component="section"
      variant="outlined"
      aria-labelledby={headingId}
      sx={{
        p: 2,
        borderRadius: BORDER_RADIUS.md,
        bgcolor: refused ? 'action.hover' : undefined,
        display: 'flex',
        flexDirection: 'column',
        gap: 2,
      }}
    >
      <Box
        sx={{
          display: 'flex',
          alignItems: 'center',
          gap: 1,
          flexWrap: 'wrap',
        }}
      >
        <Typography
          id={headingId}
          tabIndex={-1}
          variant="subtitle1"
          component="h3"
        >
          {turnLabel}
        </Typography>
        {given && !isEditing && (
          <Chip
            size="small"
            variant="outlined"
            label={SPEC_COPY.GIVEN_HISTORY}
          />
        )}
        <Box sx={{ flexGrow: 1 }} />
        {isEditing && (
          <>
            <FormControlLabel
              control={
                <Switch
                  checked={given}
                  onChange={e => onGivenChange(e.target.checked)}
                />
              }
              label={SPEC_COPY.GIVEN_HISTORY}
            />
            <TurnActions {...props} />
          </>
        )}
      </Box>

      <SpecTextField
        label={SPEC_COPY.USER_SAYS}
        value={turn.input}
        onChange={input => setTurn({ input })}
        isEditing={isEditing}
        required
        alwaysShow
        error={
          showErrors && !turn.input.trim() ? SPEC_COPY.USER_SAYS_REQUIRED : null
        }
      />
      <TurnFiles {...props} label={`${SPEC_COPY.FILES}, ${turnLabel}`} />

      {given ? (
        <>
          <SpecTextField
            label={SPEC_COPY.ASSISTANT_REPLIED}
            value={turn.reply}
            onChange={reply => setTurn({ reply })}
            isEditing={isEditing}
            alwaysShow
          />
          {refused ? (
            <Typography variant="caption" color="text.secondary">
              {SPEC_COPY.HISTORY_REFUSED}
            </Typography>
          ) : (
            isEditing && (
              <Typography variant="caption" color="text.secondary">
                {SPEC_COPY.GIVEN_HISTORY_HINT}
              </Typography>
            )
          )}
        </>
      ) : (
        (isEditing || hasExpected) && (
          <Accordion
            disableGutters
            variant="outlined"
            defaultExpanded={hasExpected}
            slotProps={{ heading: { component: 'h4' } }}
          >
            <AccordionSummary expandIcon={<ExpandMoreIcon />}>
              <Typography variant="subtitle2" component="span">
                {SPEC_COPY.EXPECTED}
              </Typography>
            </AccordionSummary>
            <AccordionDetails
              sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}
            >
              <SpecTextField
                label={SPEC_COPY.EXPECTED_RESPONSE}
                value={turn.expect?.response}
                onChange={response =>
                  setTurn({ expect: { ...turn.expect, response } })
                }
                isEditing={isEditing}
                helperText={SPEC_COPY.EXPECTED_RESPONSE_HINT}
              />
              <ToolCallsField
                list={draft.calls}
                onChange={list => onChange({ ...draft, calls: list })}
                label={`${SPEC_COPY.TOOL_CALLS}, ${turnLabel}`}
                idPrefix={`turn-${draft.key}-calls`}
                isEditing={isEditing}
                showErrors={showErrors}
              />
            </AccordionDetails>
          </Accordion>
        )
      )}

      {/* A given turn is history, never judged on its own. */}
      {!given && (
        <TestMetricList
          label={SPEC_COPY.METRICS_ON_TURN}
          metrics={turnMetrics}
          allMetrics={metrics}
          defaultTarget={target}
          isEditing={isEditing}
          onChange={onMetricsChange}
        />
      )}
    </Paper>
  );
}
