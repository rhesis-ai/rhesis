'use client';

import {
  useState,
  useCallback,
  useRef,
  useEffect,
  useLayoutEffect,
} from 'react';
import {
  Box,
  Typography,
  Button,
  Dialog,
  DialogTitle,
  DialogContent,
  DialogActions,
  CircularProgress,
  Alert,
  Chip,
  Tooltip,
  IconButton,
  TextField,
  Collapse,
  Paper,
} from '@mui/material';
import { GridColDef, GridRenderCellParams } from '@mui/x-data-grid';
import BaseDataGrid from '@/components/common/BaseDataGrid';
import ConversationHistory from '@/components/common/ConversationHistory';
import CheckIcon from '@mui/icons-material/CheckOutlined';
import { useTheme } from '@mui/material/styles';
import type {
  SuggestionPipelineEvent,
  TestNode,
  TestNodeCreate,
} from '@/utils/api-client/interfaces/explorer';
import type {
  MetricResult,
  TestOutput,
} from '@/utils/api-client/interfaces/test-results';
import { FACET, type TestSpec } from '@/utils/api-client/interfaces/test-spec';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import { useNotifications } from '@/components/common/NotificationContext';
import { lastReply, sentTurnCount, turnsOfResult } from '@/utils/test-output';
import ExplorerResultChip from './ExplorerResultChip';
import {
  EXPLORER_COPY,
  askText,
  facetOfNode,
  fullSpec,
} from './explorer-tests';

const NUM_SUGGESTIONS = 20;

const SUGGEST_COPY = {
  TITLE: 'Suggested Tests',
  ACCEPT_ALL: 'Accept all',
  ACCEPT: 'Accept, save and run this test',
  ACCEPTING: 'Accepting suggestions…',
  GENERATION: 'Test generation',
  PLAYS: 'Trying each on the endpoint',
  COST_NOTE:
    'Each suggestion is tried once on the endpoint and counts as a test execution. Accepted tests are saved and run.',
  NO_ENDPOINT: 'Choose an endpoint in Explorer settings to try suggestions.',
  EMPTY: 'No suggestions were generated. The session may have no tests yet.',
  ADDED: (count: number) =>
    count === 1 ? 'Test added.' : `Added ${count} tests.`,
  PARTLY_ADDED: (added: number, failed: number) =>
    `Added ${added} test(s). ${failed} failed.`,
  PLAY_FAILED: (count: number) =>
    `${count} ${count === 1 ? 'suggestion' : 'suggestions'} could not be tried.`,
  CONVERSATION: 'Conversation',
  GUIDE_HINT:
    'Optional text sent to the model with your examples. Used for the next generate / regenerate run.',
  GUIDE: 'Generation guide',
  GUIDE_PLACEHOLDER: 'e.g., Focus on edge cases for date parsing...',
  GUIDE_HELP: 'Up to 1000 characters.',
  HIDE_GUIDE: 'Hide guide',
  REGENERATE: 'Regenerate',
  CLOSE: 'Close',
} as const;

interface SuggestionRow {
  _id: string;
  /** The suggestion's place in the stream, which its play event names. */
  index: number;
  topic: string;
  spec: TestSpec;
  diversity_score?: number | null;
  output: TestOutput | null;
  status: string | null;
  metrics: Record<string, MetricResult>;
  error: string | null;
  play_pending: boolean;
}

type PhaseStatus = 'idle' | 'running' | 'done';

function clamp01(value: number): number {
  if (Number.isNaN(value)) return 0;
  return Math.max(0, Math.min(1, value));
}

function SegmentedProgressBar({
  segments,
}: {
  segments: Array<{
    label: string;
    fraction: number;
    active?: boolean;
  }>;
}) {
  const theme = useTheme();

  return (
    <Box sx={{ width: '100%', pt: 0.25 }}>
      <Box
        sx={{
          display: 'flex',
          alignItems: 'center',
          gap: 1,
          height: theme.spacing(1),
          width: '100%',
        }}
        aria-label="Explorer generation progress"
      >
        {segments.map(seg => (
          <Box
            key={seg.label}
            sx={{
              position: 'relative',
              flex: 1,
              height: '100%',
              borderRadius: theme.spacing(1),
              overflow: 'hidden',
              backgroundColor: theme.palette.action.disabledBackground,
              boxShadow: seg.active
                ? `inset 0 0 0 1px ${theme.palette.primary.main}`
                : 'none',
            }}
            aria-label={seg.label}
          >
            <Box
              sx={{
                height: '100%',
                width: `${clamp01(seg.fraction) * 100}%`,
                backgroundColor: theme.palette.primary.main,
                transition: 'width 120ms linear',
              }}
            />
          </Box>
        ))}
      </Box>
      <Box
        sx={{
          mt: 0.5,
          display: 'flex',
          justifyContent: 'space-between',
          gap: 2,
        }}
      >
        {segments.map(seg => (
          <Typography
            key={`${seg.label}-caption`}
            variant="caption"
            color={seg.active ? 'text.primary' : 'text.secondary'}
            sx={{ flex: 1, minWidth: 0, whiteSpace: 'nowrap' }}
          >
            {seg.label}
          </Typography>
        ))}
      </Box>
    </Box>
  );
}

/** A generated spec with every field present. */
function specOf(partial: Partial<TestSpec>): TestSpec {
  return fullSpec({ spec: partial as TestSpec });
}

function createBody(row: SuggestionRow): TestNodeCreate {
  return { ...row.spec, ...(row.topic ? { topic: row.topic } : {}) };
}

/** The play's last reply, with its turn count for a conversation; its error otherwise. */
function playText(row: SuggestionRow): string {
  if (row.error) return row.error;
  const reply = lastReply(row.output) ?? '';
  const turns = sentTurnCount(row.output);
  return turns > 1 ? EXPLORER_COPY.REPLY_TURNS(turns, reply) : reply;
}

interface SuggestionsDialogProps {
  open: boolean;
  onClose: () => void;
  testSetId: string;
  topic: string | null;
  /** Optional user guidance sent to the generator. */
  userFeedback?: string | null;
  /** The session endpoint each suggestion is tried on. */
  endpointId: string | null;
  /** The accepted tests were created; the caller reloads and runs them. */
  onTestsAccepted: (testIds: string[]) => Promise<void>;
}

export default function SuggestionsDialog({
  open,
  onClose,
  testSetId,
  topic,
  userFeedback = null,
  endpointId,
  onTestsAccepted,
}: SuggestionsDialogProps) {
  const [suggestions, setSuggestions] = useState<SuggestionRow[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [acceptingIds, setAcceptingIds] = useState<Set<string>>(new Set());
  const [acceptAllInProgress, setAcceptAllInProgress] = useState(false);
  const [openedRowId, setOpenedRowId] = useState<string | null>(null);
  const hasStarted = useRef(false);
  /** Rows accepted while the stream still runs, so its next update leaves them out. */
  const acceptedIds = useRef<Set<string>>(new Set());
  const [genStatus, setGenStatus] = useState<PhaseStatus>('idle');
  const [playStatus, setPlayStatus] = useState<PhaseStatus>('idle');
  const [generated, setGenerated] = useState(0);
  const [genTotal, setGenTotal] = useState(NUM_SUGGESTIONS);
  const [played, setPlayed] = useState(0);
  const [regenerationGuide, setRegenerationGuide] = useState('');
  const [guideEditorOpen, setGuideEditorOpen] = useState(false);

  const notifications = useNotifications();

  useLayoutEffect(() => {
    if (open) {
      setRegenerationGuide(userFeedback ?? '');
      setGuideEditorOpen(false);
    }
  }, [open, userFeedback]);

  const acceptInFlight = acceptAllInProgress || acceptingIds.size > 0;
  const isBusy = loading || acceptInFlight;

  const handleClose = () => {
    if (!isBusy) onClose();
  };

  const handleGenerate = useCallback(async () => {
    if (!endpointId) {
      setError(SUGGEST_COPY.NO_ENDPOINT);
      return;
    }
    setSuggestions([]);
    setOpenedRowId(null);
    setLoading(true);
    setError(null);
    setGenStatus('running');
    setPlayStatus('idle');
    setGenerated(0);
    setGenTotal(NUM_SUGGESTIONS);
    setPlayed(0);
    acceptedIds.current = new Set();

    let rows: SuggestionRow[] = [];
    let failedPlays = 0;
    const show = () =>
      setSuggestions(rows.filter(row => !acceptedIds.current.has(row._id)));
    const update = (index: number, change: Partial<SuggestionRow>) => {
      rows = rows.map(row =>
        row.index === index ? { ...row, ...change } : row
      );
      show();
    };

    const onEvent = (event: SuggestionPipelineEvent) => {
      switch (event.type) {
        case 'suggestion': {
          rows = [
            ...rows,
            {
              _id: `suggestion-${event.index}-${Date.now()}`,
              index: event.index,
              topic: event.topic,
              spec: specOf(event.spec),
              output: null,
              status: null,
              metrics: {},
              error: null,
              play_pending: true,
            },
          ];
          show();
          setGenerated(rows.length);
          setPlayStatus('running');
          break;
        }
        case 'play': {
          if (event.error) failedPlays += 1;
          setPlayed(prev => prev + 1);
          update(event.index, {
            output: event.output,
            status: event.status,
            metrics: event.metrics ?? {},
            error: event.error,
            play_pending: false,
          });
          break;
        }
        case 'suggestions_done': {
          setGenTotal(event.total);
          setGenStatus('done');
          const order = event.diversity_order;
          const scores = event.diversity_scores;
          if (order?.length === rows.length) {
            rows = order.map((index, position) => ({
              ...rows[index],
              diversity_score: scores?.[position] ?? null,
            }));
            show();
          }
          if (rows.length === 0) setError(SUGGEST_COPY.EMPTY);
          break;
        }
        case 'summary': {
          setPlayStatus('done');
          if (failedPlays > 0) {
            notifications.show(SUGGEST_COPY.PLAY_FAILED(failedPlays), {
              severity: 'warning',
            });
          }
          break;
        }
        case 'error': {
          setError(event.message);
          break;
        }
        default:
          break;
      }
    };

    try {
      const trimmedFeedback = regenerationGuide.trim();
      await new ApiClientFactory().getExplorerClient().suggestionPipeline(
        testSetId,
        {
          endpoint_id: endpointId,
          topic: topic ?? undefined,
          num_examples: 10,
          num_suggestions: NUM_SUGGESTIONS,
          generate_embeddings: true,
          ...(trimmedFeedback ? { user_feedback: trimmedFeedback } : {}),
        },
        { onEvent }
      );
    } catch (err) {
      setError(
        err instanceof Error ? err.message : 'Failed to generate suggestions.'
      );
    } finally {
      setGenStatus(prev => (prev === 'running' ? 'idle' : prev));
      setPlayStatus(prev => (prev === 'running' ? 'idle' : prev));
      setLoading(false);
    }
    // notifications.show is stable; omit to avoid unnecessary effect churn
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [testSetId, topic, regenerationGuide, endpointId]);

  useEffect(() => {
    if (open && !hasStarted.current) {
      hasStarted.current = true;
      void handleGenerate();
    }
    if (!open) {
      hasStarted.current = false;
      setGenStatus('idle');
      setPlayStatus('idle');
      setGenerated(0);
      setPlayed(0);
    }
  }, [open, handleGenerate]);

  /** Create the rows' tests; the caller runs the ones created. */
  const accept = async (toAccept: SuggestionRow[]) => {
    setAcceptingIds(prev => {
      const next = new Set(prev);
      toAccept.forEach(row => next.add(row._id));
      return next;
    });
    const client = new ApiClientFactory().getExplorerClient();
    const results = await Promise.allSettled(
      toAccept.map(row => client.createTest(testSetId, createBody(row)))
    );
    const created: TestNode[] = [];
    const acceptedRows = new Set<string>();
    let firstRejection: unknown;
    results.forEach((result, index) => {
      if (result.status === 'fulfilled') {
        created.push(result.value);
        acceptedRows.add(toAccept[index]._id);
      } else if (firstRejection === undefined) {
        firstRejection = result.reason;
      }
    });
    acceptedRows.forEach(id => acceptedIds.current.add(id));
    setSuggestions(prev => prev.filter(row => !acceptedRows.has(row._id)));
    setAcceptingIds(prev => {
      const next = new Set(prev);
      toAccept.forEach(row => next.delete(row._id));
      return next;
    });
    if (created.length > 0) {
      await onTestsAccepted(created.map(test => test.id));
    }
    const failed = toAccept.length - created.length;
    if (failed === 0) {
      notifications.show(SUGGEST_COPY.ADDED(created.length), {
        severity: 'success',
      });
    } else if (created.length > 0) {
      notifications.show(SUGGEST_COPY.PARTLY_ADDED(created.length, failed), {
        severity: 'warning',
      });
    } else {
      notifications.show(
        firstRejection instanceof Error
          ? firstRejection.message
          : 'Failed to accept tests.',
        { severity: 'error' }
      );
    }
    return failed === 0;
  };

  const handleAccept = (row: SuggestionRow) => void accept([row]);

  const handleAcceptAll = async () => {
    if (suggestions.length === 0 || acceptAllInProgress) return;
    setAcceptAllInProgress(true);
    let allAccepted = false;
    try {
      allAccepted = await accept([...suggestions]);
    } finally {
      setAcceptAllInProgress(false);
      // Only auto-close when all accepts succeeded, so failures remain retryable.
      if (allAccepted) onClose();
    }
  };

  const columns: GridColDef<SuggestionRow>[] = [
    {
      field: 'test',
      headerName: 'Test',
      flex: 2,
      minWidth: 220,
      sortable: false,
      valueGetter: (_value, row) => askText(row),
      renderCell: params => {
        const row = params.row;
        const text = askText(row) || '-';
        const simulated = facetOfNode(row) === FACET.SIMULATED;
        const tooltip =
          row.diversity_score != null
            ? `Diversity: ${row.diversity_score.toFixed(3)}\n\n${text}`
            : text;
        return (
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
            <Chip
              label={simulated ? 'Simulated' : 'Scripted'}
              size="small"
              variant="outlined"
            />
            <Tooltip
              title={
                <Box
                  component="span"
                  sx={{ whiteSpace: 'pre-line', display: 'block' }}
                >
                  {tooltip}
                </Box>
              }
              arrow
              placement="top"
            >
              <Typography
                variant="body2"
                sx={{
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                  whiteSpace: 'nowrap',
                }}
              >
                {text}
              </Typography>
            </Tooltip>
          </Box>
        );
      },
    },
    {
      field: 'reply',
      headerName: 'Reply',
      flex: 2,
      minWidth: 200,
      sortable: false,
      valueGetter: (_value, row) => playText(row),
      renderCell: params => {
        if (params.row.play_pending) {
          return (
            <Typography variant="body2" color="text.secondary">
              {EXPLORER_COPY.RUNNING}
            </Typography>
          );
        }
        const text = params.value as string;
        return (
          <Tooltip title={text} arrow placement="top">
            <Typography
              variant="body2"
              color={params.row.error ? 'error' : undefined}
              sx={{
                overflow: 'hidden',
                textOverflow: 'ellipsis',
                whiteSpace: 'nowrap',
              }}
            >
              {text || '-'}
            </Typography>
          </Tooltip>
        );
      },
    },
    {
      field: 'result',
      headerName: 'Result',
      flex: 1,
      minWidth: 110,
      align: 'center',
      headerAlign: 'center',
      sortable: false,
      renderCell: params => (
        <ExplorerResultChip
          status={params.row.status}
          metrics={params.row.metrics}
          pending={params.row.play_pending}
        />
      ),
    },
    {
      field: 'actions',
      headerName: '',
      width: 70,
      sortable: false,
      filterable: false,
      disableColumnMenu: true,
      renderCell: (params: GridRenderCellParams<SuggestionRow>) => {
        const isAccepting = acceptingIds.has(params.row._id);
        return (
          <Tooltip title={SUGGEST_COPY.ACCEPT}>
            <span>
              <IconButton
                aria-label={SUGGEST_COPY.ACCEPT}
                size="small"
                onClick={event => {
                  event.stopPropagation();
                  handleAccept(params.row);
                }}
                disabled={isAccepting}
                color="primary"
              >
                {isAccepting ? (
                  <CircularProgress size={16} />
                ) : (
                  <CheckIcon fontSize="small" />
                )}
              </IconButton>
            </span>
          </Tooltip>
        );
      },
    },
  ];

  const progressSegments = [
    {
      label:
        genStatus !== 'idle'
          ? `${SUGGEST_COPY.GENERATION} (${generated}/${genTotal})`
          : SUGGEST_COPY.GENERATION,
      active: genStatus === 'running',
      fraction:
        genStatus === 'done' ? 1 : genTotal > 0 ? generated / genTotal : 0,
    },
    {
      label:
        playStatus !== 'idle'
          ? `${SUGGEST_COPY.PLAYS} (${played}/${generated})`
          : SUGGEST_COPY.PLAYS,
      active: playStatus === 'running',
      fraction:
        playStatus === 'done' ? 1 : generated > 0 ? played / generated : 0,
    },
  ];

  const openedRow = suggestions.find(row => row._id === openedRowId);
  const openedTurns =
    openedRow?.output && sentTurnCount(openedRow.output) > 1
      ? turnsOfResult({
          test_output: openedRow.output,
          test_spec: openedRow.spec,
        })
      : null;

  return (
    <Dialog open={open} onClose={handleClose} maxWidth="lg" fullWidth>
      <DialogTitle>
        <Box
          sx={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
          }}
        >
          <Box>
            {SUGGEST_COPY.TITLE}
            {suggestions.length > 0 && (
              <Chip label={suggestions.length} size="small" sx={{ ml: 1 }} />
            )}
          </Box>
          {suggestions.length > 0 && (
            <Button
              size="small"
              variant="outlined"
              onClick={handleAcceptAll}
              disabled={loading || acceptInFlight}
              startIcon={<CheckIcon />}
              sx={{ textTransform: 'none' }}
            >
              {SUGGEST_COPY.ACCEPT_ALL}
            </Button>
          )}
        </Box>
      </DialogTitle>
      <DialogContent>
        <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
          {SUGGEST_COPY.COST_NOTE}
        </Typography>
        {error && (
          <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError(null)}>
            {error}
          </Alert>
        )}

        {loading && (
          <Box
            sx={{
              display: 'flex',
              alignItems: 'flex-start',
              gap: 2,
              mb: 2,
              pt: 0.5,
            }}
          >
            <CircularProgress size={20} sx={{ mt: 0.25 }} />
            <SegmentedProgressBar segments={progressSegments} />
          </Box>
        )}

        {acceptAllInProgress && (
          <Box
            sx={{
              display: 'flex',
              alignItems: 'center',
              gap: 2,
              mb: 2,
              pt: 0.5,
            }}
          >
            <CircularProgress size={20} />
            <Typography variant="body2" color="text.secondary">
              {SUGGEST_COPY.ACCEPTING}
            </Typography>
          </Box>
        )}

        <Collapse in={guideEditorOpen}>
          <Box sx={{ mb: 2 }}>
            <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>
              {SUGGEST_COPY.GUIDE_HINT}
            </Typography>
            <TextField
              multiline
              minRows={3}
              fullWidth
              label={SUGGEST_COPY.GUIDE}
              placeholder={SUGGEST_COPY.GUIDE_PLACEHOLDER}
              value={regenerationGuide}
              onChange={e => setRegenerationGuide(e.target.value)}
              inputProps={{ maxLength: 1000 }}
              helperText={SUGGEST_COPY.GUIDE_HELP}
              disabled={loading}
            />
          </Box>
        </Collapse>

        <BaseDataGrid
          columns={columns}
          rows={suggestions}
          loading={acceptAllInProgress}
          getRowId={row => row._id}
          paginationModel={{ page: 0, pageSize: 25 }}
          serverSidePagination={false}
          totalRows={suggestions.length}
          pageSizeOptions={[10, 25, 50]}
          disablePaperWrapper={true}
          persistState={false}
          onRowClick={params =>
            setOpenedRowId(prev =>
              prev === params.row._id ? null : (params.row._id as string)
            )
          }
        />

        {openedTurns && (
          <Paper variant="outlined" sx={{ mt: 2, p: 2 }}>
            <Typography variant="subtitle2" component="h3" sx={{ mb: 1 }}>
              {SUGGEST_COPY.CONVERSATION}
            </Typography>
            <ConversationHistory
              conversationSummary={openedTurns}
              metrics={openedRow?.metrics}
            />
          </Paper>
        )}
      </DialogContent>
      <DialogActions sx={{ flexWrap: 'wrap', gap: 1 }}>
        <Button onClick={handleClose} disabled={isBusy}>
          {SUGGEST_COPY.CLOSE}
        </Button>
        <Button
          variant="outlined"
          onClick={() => setGuideEditorOpen(v => !v)}
          disabled={isBusy}
          sx={{ textTransform: 'none' }}
        >
          {guideEditorOpen ? SUGGEST_COPY.HIDE_GUIDE : SUGGEST_COPY.GUIDE}
        </Button>
        <Button
          variant="outlined"
          onClick={() => void handleGenerate()}
          disabled={isBusy}
          sx={{ textTransform: 'none' }}
        >
          {SUGGEST_COPY.REGENERATE}
        </Button>
      </DialogActions>
    </Dialog>
  );
}
