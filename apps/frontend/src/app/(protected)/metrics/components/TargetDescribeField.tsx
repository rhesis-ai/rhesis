'use client';

import * as React from 'react';
import Alert from '@mui/material/Alert';
import Box from '@mui/material/Box';
import Button from '@mui/material/Button';
import CircularProgress from '@mui/material/CircularProgress';
import MenuItem from '@mui/material/MenuItem';
import TextField from '@mui/material/TextField';
import Typography from '@mui/material/Typography';
import AutoFixHighIcon from '@mui/icons-material/AutoFixHigh';
import ExpandLessIcon from '@mui/icons-material/ExpandLess';
import ExpandMoreIcon from '@mui/icons-material/ExpandMore';
import Collapse from '@mui/material/Collapse';
import { useAnnounce } from '@/components/common/LiveAnnouncer';
import { useEndpoints } from '@/hooks/useEndpoints';
import {
  TARGET_PREVIEW_TRACES,
  useDescribeTarget,
} from '@/hooks/useMetricTargetBuilder';
import { getApiErrorMessage } from '@/utils/error-utils';
import { escapeODataValue } from '@/utils/odata-filter';
import type { MetricTargetDescription } from '@/utils/api-client/interfaces/metric';
import { BORDER_RADIUS } from '@/styles/theme-constants';
import TargetSummaryText from '@/app/(protected)/metrics/components/TargetSummaryText';
import {
  PRIMARY_ON_GREY,
  TARGET_BUTTON_SX,
} from '@/app/(protected)/metrics/components/target-button-sx';
import { isImeComposing } from '@/utils/keyboard';

/** The longest description the API reads; the backend's `TARGET_DESCRIPTION_MAX_LENGTH`. */
export const TARGET_DESCRIPTION_MAX_LENGTH = 1000;
const ALL_ENDPOINTS = 'all';
const PROJECT_ENDPOINTS_LIMIT = 100;

interface TargetDescribeFieldProps {
  projectId: string | null;
  /** The description, kept by the builder while Describe is closed and reopened. */
  text: string;
  onTextChange: (text: string) => void;
  /**
   * Fill the target's controls with the reading's target; returns why it
   * can't be used (a target this metric can't take), or null once filled.
   */
  onTarget: (
    result: MetricTargetDescription,
    description: string
  ) => string | null;
  /** The project's recent traces hold no span to read against. */
  noTraces: boolean;
  /** Focus the field when it appears, as it does when the panel is opened. */
  focusOnMount?: boolean;
}

function tracesFound(count: number | null | undefined, traces: number) {
  if (count === null || count === undefined) return null;
  return `in ${count} of the last ${traces} traces`;
}

function plural(count: number, one: string, many: string) {
  return `${count} ${count === 1 ? one : many}`;
}

/** What a screen reader hears when a reading arrives. */
function readingAnnouncement(result: MetricTargetDescription): string {
  const read = plural(result.readings.length, 'phrase', 'phrases');
  const missed = result.not_mapped.length
    ? `, ${plural(result.not_mapped.length, 'phrase', 'phrases')} not in the target`
    : '';
  return result.target
    ? `Read ${read}${missed}. The target is filled in.`
    : `Nothing to judge. ${result.problem ?? ''}`.trim();
}

/** How the description was read, and what it could not map. */
export function DescribeResult({
  result,
  refused,
  inRow = false,
}: {
  result: MetricTargetDescription;
  refused: string | null;
  /** Shown under the "Read from your description" row, which names it already. */
  inRow?: boolean;
}) {
  const headingId = React.useId();
  return (
    <Box
      role="region"
      aria-labelledby={inRow ? undefined : headingId}
      aria-label={inRow ? 'How we read it' : undefined}
      data-testid="target-describe-result"
      sx={{
        mt: inRow ? 0 : 1.5,
        p: 2,
        border: 1,
        borderColor: 'divider',
        borderRadius: BORDER_RADIUS.sm,
        display: 'flex',
        flexDirection: 'column',
        gap: 1.5,
      }}
    >
      {!inRow && (
        <Typography id={headingId} variant="subtitle1" component="h3">
          How we read it
        </Typography>
      )}
      {result.readings.length > 0 ? (
        <Box component="ul" sx={{ m: 0, pl: 2.5 }}>
          {result.readings.map(reading => (
            <li key={reading.phrase} data-testid="target-describe-reading">
              <Typography variant="body2">
                “{reading.phrase}” as{' '}
                <TargetSummaryText summary={reading.reading} />
                {tracesFound(reading.matching_traces, result.traces) && (
                  <Typography
                    component="span"
                    variant="body2"
                    color="text.secondary"
                  >
                    {', '}
                    {tracesFound(reading.matching_traces, result.traces)}
                  </Typography>
                )}
              </Typography>
              {reading.notes.map(note => (
                <Typography
                  key={note}
                  variant="caption"
                  color="text.secondary"
                  component="p"
                >
                  <TargetSummaryText summary={note} />
                </Typography>
              ))}
            </li>
          ))}
        </Box>
      ) : (
        <Typography variant="body2" color="text.secondary">
          Nothing in the description maps onto what the last {result.traces}{' '}
          traces carry.
        </Typography>
      )}
      {(result.problem || refused) && (
        <Alert
          severity="warning"
          role="note"
          data-testid="target-describe-problem"
        >
          <TargetSummaryText summary={refused ?? result.problem ?? ''} />
        </Alert>
      )}
      {result.not_mapped.length > 0 && (
        <Alert
          severity="info"
          role="note"
          data-testid="target-describe-not-mapped"
          sx={{ '& .MuiAlert-message': { width: '100%' } }}
        >
          <Typography variant="body2" sx={{ fontWeight: 'medium' }}>
            Not in the target, because no trace records them
          </Typography>
          <Box component="ul" sx={{ m: 0, pl: 2.5 }}>
            {result.not_mapped.map(item => (
              <li key={item.phrase}>
                <Typography variant="body2">
                  “{item.phrase}”{/* The problem above already says why. */}
                  {item.reason !== result.problem && (
                    <>
                      : <TargetSummaryText summary={item.reason} />
                    </>
                  )}
                </Typography>
              </li>
            ))}
          </Box>
        </Alert>
      )}
      {result.target && !refused && !inRow && (
        <Typography variant="body2" color="text.secondary">
          The target is filled in from this. Change anything in it; the
          description is kept only as a note.
        </Typography>
      )}
    </Box>
  );
}

/**
 * "Describe what to judge": one line by default, it reads the description
 * against the latest traces and fills the target's own controls, so the
 * result stays editable. What it could not map is listed, never guessed.
 */
export default function TargetDescribeField({
  projectId,
  text,
  onTextChange,
  onTarget,
  noTraces,
  focusOnMount = false,
}: TargetDescribeFieldProps) {
  const inputRef = React.useRef<HTMLTextAreaElement>(null);
  React.useEffect(() => {
    if (focusOnMount) inputRef.current?.focus();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- only when the panel opens
  }, []);
  const describe = useDescribeTarget();
  const announce = useAnnounce();
  const { data: endpoints } = useEndpoints(
    {
      skip: 0,
      limit: PROJECT_ENDPOINTS_LIMIT,
      sort_by: 'name',
      sort_order: 'asc',
      $filter: `project_id eq '${escapeODataValue(projectId ?? '')}'`,
    },
    !!projectId
  );
  const [endpointId, setEndpointId] = React.useState(ALL_ENDPOINTS);
  const [refused, setRefused] = React.useState<string | null>(null);
  const busy = describe.isPending;
  const description = text.trim();
  const canGenerate = !!projectId && !noTraces && !!description;

  const generate = () => {
    if (!canGenerate || busy) return;
    setRefused(null);
    describe.mutate(
      {
        project_id: projectId ?? '',
        description,
        traces: TARGET_PREVIEW_TRACES,
        ...(endpointId !== ALL_ENDPOINTS ? { endpoint_id: endpointId } : {}),
      },
      {
        onSuccess: result => {
          const problem = result.target ? onTarget(result, description) : null;
          setRefused(problem);
          announce(problem ?? readingAnnouncement(result));
        },
        onError: error =>
          announce(
            getApiErrorMessage(error, 'The description could not be read.')
          ),
      }
    );
  };

  const reset = () => {
    if (describe.data || describe.error) describe.reset();
    setRefused(null);
  };

  return (
    <Box data-testid="target-describe">
      <Box
        sx={{
          display: 'flex',
          flexDirection: { xs: 'column', sm: 'row' },
          alignItems: { xs: 'stretch', sm: 'flex-start' },
          gap: 1.5,
        }}
      >
        <TextField
          size="small"
          fullWidth
          multiline
          maxRows={4}
          label="Describe what to judge"
          inputRef={inputRef}
          placeholder="For example: every refund the billing agent makes, except internal test chats"
          value={text}
          onChange={event => {
            onTextChange(event.target.value);
            reset();
          }}
          onKeyDown={event => {
            if (
              event.key === 'Enter' &&
              !event.shiftKey &&
              !isImeComposing(event)
            ) {
              event.preventDefault();
              generate();
            }
          }}
          helperText={`Reads the last ${TARGET_PREVIEW_TRACES} traces and fills in the target, using only what they carry. Enter generates; Shift+Enter starts a new line.`}
          slotProps={{
            // Shrunk, as "Which one?" is: the resting label fails contrast on the dark input.
            inputLabel: { shrink: true },
            htmlInput: {
              maxLength: TARGET_DESCRIPTION_MAX_LENGTH,
              'data-testid': 'target-describe-input',
            },
          }}
        />
        {(endpoints?.length ?? 0) > 1 && (
          <TextField
            select
            size="small"
            label="Traces from"
            value={endpointId}
            onChange={event => {
              setEndpointId(event.target.value);
              reset();
            }}
            sx={{ minWidth: theme => theme.spacing(25), flexShrink: 0 }}
            data-testid="target-describe-endpoint"
          >
            <MenuItem value={ALL_ENDPOINTS}>All endpoints</MenuItem>
            {endpoints?.map(endpoint => (
              <MenuItem key={endpoint.id} value={String(endpoint.id)}>
                {endpoint.name}
              </MenuItem>
            ))}
          </TextField>
        )}
        <Button
          variant="outlined"
          startIcon={
            busy ? (
              <CircularProgress size="1em" color="inherit" />
            ) : (
              <AutoFixHighIcon />
            )
          }
          onClick={generate}
          // Kept enabled while busy, so focus stays on it; a second click does nothing.
          disabled={!canGenerate}
          data-testid="target-describe-generate"
          sx={{ ...TARGET_BUTTON_SX, flexShrink: 0 }}
        >
          {busy ? 'Reading traces…' : 'Generate'}
        </Button>
      </Box>
      <Box aria-busy={busy}>
        {noTraces && projectId && (
          <Alert
            severity="info"
            role="note"
            sx={{ mt: 1.5 }}
            data-testid="target-describe-empty"
          >
            There are no recent traces to read a description against yet. Send
            traces from an endpoint, or pick a target instead.
          </Alert>
        )}
        {describe.error && (
          <Alert
            severity="error"
            sx={{ mt: 1.5 }}
            data-testid="target-describe-error"
          >
            {getApiErrorMessage(
              describe.error,
              'The description could not be read. Try again.'
            )}
          </Alert>
        )}
        {describe.data && !busy && (
          <DescribeResult result={describe.data} refused={refused} />
        )}
      </Box>
    </Box>
  );
}

function phraseCount(result: MetricTargetDescription): string {
  return plural(result.readings.length, 'phrase', 'phrases');
}

/**
 * The band at the top of the frame round what a description built: the
 * description, "Read as N phrases" (how each was read, and what was not
 * mapped) and "Edit description". A saved metric reopened has no reading, only
 * its note.
 */
export function DescribeFrameHeader({
  description,
  result,
  onEdit,
}: {
  description: string;
  result: MetricTargetDescription | null;
  onEdit: () => void;
}) {
  const id = React.useId();
  const [open, setOpen] = React.useState(false);
  const buttonSx = { ...TARGET_BUTTON_SX, color: PRIMARY_ON_GREY };
  return (
    <>
      <Box
        data-testid="target-describe-frame-header"
        sx={{
          bgcolor: 'action.hover',
          px: 2,
          py: 1.5,
          display: 'flex',
          flexWrap: 'wrap',
          alignItems: 'center',
          gap: 1.5,
        }}
      >
        <AutoFixHighIcon aria-hidden sx={{ color: PRIMARY_ON_GREY }} />
        <Box sx={{ flex: 1, minWidth: 0 }}>
          <Typography
            variant="caption"
            component="p"
            sx={{ fontWeight: 'bold', color: PRIMARY_ON_GREY }}
          >
            Built from your description
          </Typography>
          <Typography
            variant="body2"
            data-testid="target-describe-frame-text"
            sx={{ overflowWrap: 'anywhere' }}
          >
            “{description}”
          </Typography>
        </Box>
        {result && (
          <Button
            endIcon={open ? <ExpandLessIcon /> : <ExpandMoreIcon />}
            aria-expanded={open}
            aria-controls={open ? `${id}-reading` : undefined}
            onClick={() => setOpen(o => !o)}
            data-testid="target-describe-reading-toggle"
            sx={buttonSx}
          >
            Read as {phraseCount(result)}
            {result.not_mapped.length
              ? `, ${plural(result.not_mapped.length, 'not mapped', 'not mapped')}`
              : ''}
          </Button>
        )}
        <Button
          onClick={onEdit}
          data-testid="target-describe-edit"
          sx={buttonSx}
        >
          Edit description
        </Button>
      </Box>
      {result && (
        <Collapse in={open} unmountOnExit>
          <Box id={`${id}-reading`} sx={{ px: 2, pt: 2 }}>
            <DescribeResult result={result} refused={null} inRow />
          </Box>
        </Collapse>
      )}
    </>
  );
}
