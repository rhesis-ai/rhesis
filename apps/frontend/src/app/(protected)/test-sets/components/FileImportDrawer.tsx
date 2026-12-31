'use client';

import React from 'react';
import {
  Drawer,
  Button,
  Typography,
  Stack,
  Alert,
  CircularProgress,
  Box,
  Stepper,
  Step,
  StepLabel,
  LinearProgress,
  TextField,
  Chip,
  IconButton,
  Tooltip,
  alpha,
  Paper,
  Select,
  MenuItem,
  FormControl,
  Pagination,
  useTheme,
} from '@mui/material';
import {
  AutoFixHigh as AutoFixHighIcon,
  CheckCircle as CheckCircleIcon,
  ErrorOutline as ErrorOutlineIcon,
  WarningAmber as WarningAmberIcon,
  Close as CloseIcon,
  ArrowForward as ArrowForwardIcon,
} from '@mui/icons-material';
import { DataGrid, GridColDef } from '@mui/x-data-grid';
import DragAndDropUpload from '@/components/common/DragAndDropUpload';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import { getImportErrorMessage } from '@/utils/api-client/import-error-utils';
import type {
  AnalyzeResponse,
  ParseResponse,
  PreviewPage,
  PreviewRow,
  ConfirmResponse,
} from '@/utils/api-client/interfaces/import';
import { BACKDROP_COLORS, BORDER_RADIUS } from '@/styles/theme';
import { rem } from '@/styles/theme-constants';
import { SPEC_COPY } from '@/components/tests/spec-editor/strings';

interface FileImportDrawerProps {
  open: boolean;
  onClose: () => void;
  onSuccess?: (testSetId: string) => void;
}

const STEPS = ['Upload & Map', 'Inspect Data', 'Import'];

const ACCEPTED_EXTENSIONS = '.json,.jsonl,.csv,.xlsx,.xls';

/** The fields a column can map to, by the import API's names. A record key the API maps to itself is one too. */
const TARGET_FIELDS = [
  { value: '', label: '(skip)' },
  { value: 'topic', label: 'Topic' },
  { value: 'category', label: 'Category' },
  { value: 'requirement', label: 'Requirement' },
  { value: 'input', label: SPEC_COPY.USER_SAYS },
  { value: 'expected_response', label: 'Expected Response' },
  { value: 'messages', label: 'Messages (JSON)' },
  { value: 'simulation', label: 'Simulation (JSON)' },
  { value: 'expect', label: 'Expect (JSON)' },
  { value: 'expected_tool_calls', label: 'Expected Tool Calls (JSON)' },
  { value: 'simulate', label: 'Has simulation' },
  { value: 'goal', label: 'Goal' },
  { value: 'instructions', label: SPEC_COPY.INSTRUCTIONS },
  { value: 'restrictions', label: 'Restrictions' },
  { value: 'scenario', label: SPEC_COPY.SCENARIO },
  { value: 'min_messages', label: SPEC_COPY.MIN_TURNS },
  { value: 'max_messages', label: SPEC_COPY.MAX_TURNS },
  { value: 'metrics', label: 'Metrics (JSON)' },
  { value: 'language_code', label: 'Language Code' },
  { value: 'metadata', label: 'Metadata' },
  { value: 'test_parameters', label: 'Test Parameters (JSON)' },
] as const;

/** The targets, plus a record key the API mapped to itself that the list doesn't name. */
function targetsFor(
  current: string | undefined
): ReadonlyArray<{ value: string; label: string }> {
  if (!current || TARGET_FIELDS.some(tf => tf.value === current)) {
    return TARGET_FIELDS;
  }
  return [...TARGET_FIELDS, { value: current, label: current }];
}

/** An old file's nested prompt, whose content is what the user says. */
const PARSED_INPUT_KEY = 'prompt';
/** Preview headers that don't follow from their key. */
const PREVIEW_HEADERS: Record<string, string> = { [PARSED_INPUT_KEY]: 'Input' };

const TITLE_ID = 'file-import-drawer-title';

const MESSAGES_EXAMPLE = '[{"role": "user", "content": "Hi"}]';

export default function FileImportDrawer({
  open,
  onClose,
  onSuccess,
}: FileImportDrawerProps) {
  const theme = useTheme();

  // Step tracking
  const [activeStep, setActiveStep] = React.useState(0);

  // Step 1: Upload & Map
  const [selectedFile, setSelectedFile] = React.useState<File | null>(null);
  const [analyzing, setAnalyzing] = React.useState(false);
  const [analyzeResult, setAnalyzeResult] =
    React.useState<AnalyzeResponse | null>(null);
  const [mapping, setMapping] = React.useState<Record<string, string>>({});

  // Step 2: Inspect
  const [parsing, setParsing] = React.useState(false);
  const [parseResult, setParseResult] = React.useState<ParseResponse | null>(
    null
  );
  const [previewPage, setPreviewPage] = React.useState<PreviewPage | null>(
    null
  );
  const [currentPage, setCurrentPage] = React.useState(1);
  const [loadingPage, setLoadingPage] = React.useState(false);

  // Step 3: Import
  const [testSetName, setTestSetName] = React.useState('');
  const [testSetDescription, setTestSetDescription] = React.useState('');
  const [importing, setImporting] = React.useState(false);
  const [importResult, setImportResult] =
    React.useState<ConfirmResponse | null>(null);

  // Common
  const [error, setError] = React.useState<string>();
  const [importId, setImportId] = React.useState<string>('');

  // AbortController ref — aborts in-flight requests on unmount/close/new file
  const abortRef = React.useRef<AbortController | null>(null);

  const clientFactory = React.useMemo(() => new ApiClientFactory(), []);

  // Abort any pending request and create a fresh controller
  const freshSignal = React.useCallback(() => {
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    return controller.signal;
  }, []);

  // Cleanup on unmount
  React.useEffect(() => {
    return () => {
      abortRef.current?.abort();
    };
  }, []);

  // ── Clean up on close ──────────────────────────────────────────

  const handleClose = async () => {
    abortRef.current?.abort();
    abortRef.current = null;

    if (importId && !importResult) {
      try {
        await clientFactory.getImportClient().cancelImport(importId);
      } catch {
        // Ignore cleanup errors
      }
    }
    resetState();
    onClose();
  };

  const resetState = () => {
    setActiveStep(0);
    setSelectedFile(null);
    setAnalyzing(false);
    setAnalyzeResult(null);
    setMapping({});
    setParsing(false);
    setParseResult(null);
    setPreviewPage(null);
    setCurrentPage(1);
    setLoadingPage(false);
    setTestSetName('');
    setTestSetDescription('');
    setImporting(false);
    setImportResult(null);
    setError(undefined);
    setImportId('');
  };

  // ── Step 1: Upload & Analyze ───────────────────────────────────

  const handleFileSelect = async (file: File) => {
    setSelectedFile(file);
    setError(undefined);
    setAnalyzeResult(null);
    setMapping({});

    const signal = freshSignal();
    try {
      setAnalyzing(true);
      const result = await clientFactory
        .getImportClient()
        .analyzeFile(file, signal);
      if (signal.aborted) return;

      setImportId(result.import_id);
      setTestSetName(`Import: ${file.name}`);

      if (result.confidence >= 1) {
        // Auto-advance: parse first, then populate step-0 state so it's
        // available if the user navigates back.
        const parseOk = await handleParseQuiet(
          result.suggested_mapping,
          result.import_id
        );
        setAnalyzeResult(result);
        setMapping(result.suggested_mapping);
        if (!parseOk) {
          setError(undefined);
        }
      } else {
        setAnalyzeResult(result);
        setMapping(result.suggested_mapping);
      }
    } catch (err: unknown) {
      if (err instanceof Error && err.name === 'AbortError') return;
      setError(getImportErrorMessage(err, 'Failed to analyze file'));
    } finally {
      setAnalyzing(false);
    }
  };

  const handleFileRemove = () => {
    abortRef.current?.abort();
    setSelectedFile(null);
    setAnalyzeResult(null);
    setMapping({});
    setError(undefined);
  };

  const handleMappingChange = (sourceCol: string, targetField: string) => {
    // A skipped column stays in the mapping with no target, so the import drops it.
    setMapping(prev => ({ ...prev, [sourceCol]: targetField }));
  };

  const handleRemapWithLlm = async () => {
    if (!importId) return;
    const signal = freshSignal();
    try {
      setAnalyzing(true);
      setError(undefined);
      const result = await clientFactory
        .getImportClient()
        .remapWithLlm(importId);
      if (signal.aborted) return;
      if (!result.llm_available) {
        setError(result.message || 'No LLM available for AI-assisted mapping');
      } else {
        setMapping(result.mapping);
      }
    } catch (err: unknown) {
      if (err instanceof Error && err.name === 'AbortError') return;
      setError(getImportErrorMessage(err, 'Failed to remap with AI'));
    } finally {
      setAnalyzing(false);
    }
  };

  // ── Step 2: Parse & Preview ────────────────────────────────────

  const handleParse = async (
    overrideMapping?: Record<string, string>,
    overrideImportId?: string
  ) => {
    const mappingToUse = overrideMapping ?? mapping;
    const importIdToUse = overrideImportId ?? importId;
    if (!importIdToUse) return;
    const signal = freshSignal();
    try {
      setParsing(true);
      setError(undefined);
      const result = await clientFactory
        .getImportClient()
        .parseWithMapping(importIdToUse, mappingToUse, signal);
      if (signal.aborted) return;
      setParseResult(result);
      setPreviewPage(result.preview);
      setCurrentPage(1);
      setActiveStep(1);
    } catch (err: unknown) {
      if (err instanceof Error && err.name === 'AbortError') return;
      setError(getImportErrorMessage(err, 'Failed to parse file'));
    } finally {
      setParsing(false);
    }
  };

  /**
   * Like handleParse but returns a boolean and never sets the global error.
   * Used during auto-advance (confidence >= 1).
   */
  const handleParseQuiet = async (
    overrideMapping?: Record<string, string>,
    overrideImportId?: string
  ): Promise<boolean> => {
    const mappingToUse = overrideMapping ?? mapping;
    const importIdToUse = overrideImportId ?? importId;
    if (!importIdToUse) return false;
    const signal = freshSignal();
    try {
      setParsing(true);
      const result = await clientFactory
        .getImportClient()
        .parseWithMapping(importIdToUse, mappingToUse, signal);
      if (signal.aborted) return false;
      setParseResult(result);
      setPreviewPage(result.preview);
      setCurrentPage(1);
      setActiveStep(1);
      return true;
    } catch {
      return false;
    } finally {
      setParsing(false);
    }
  };

  const handlePageChange = async (
    _event: React.ChangeEvent<unknown>,
    page: number
  ) => {
    if (!importId) return;
    const signal = freshSignal();
    try {
      setLoadingPage(true);
      const result = await clientFactory
        .getImportClient()
        .getPreviewPage(importId, page, 50, signal);
      if (signal.aborted) return;
      setPreviewPage(result);
      setCurrentPage(page);
    } catch (err: unknown) {
      if (err instanceof Error && err.name === 'AbortError') return;
      setError(getImportErrorMessage(err, 'Failed to load page'));
    } finally {
      setLoadingPage(false);
    }
  };

  // ── Step 3: Confirm Import ─────────────────────────────────────

  const handleConfirm = async () => {
    if (!importId) return;
    const signal = freshSignal();
    try {
      setImporting(true);
      setError(undefined);
      const result = await clientFactory.getImportClient().confirmImport(
        importId,
        {
          name: testSetName || undefined,
          description: testSetDescription || undefined,
        },
        signal
      );
      if (signal.aborted) return;
      setImportResult(result);
      onSuccess?.(result.id);
    } catch (err: unknown) {
      if (err instanceof Error && err.name === 'AbortError') return;
      setError(getImportErrorMessage(err, 'Failed to create test set'));
    } finally {
      setImporting(false);
    }
  };

  // ── Preview DataGrid columns (memoized) ────────────────────────

  const previewColumns = React.useMemo((): GridColDef[] => {
    const indexColWidth = Number(theme.spacing(7.5).replace('px', ''));
    const statusColWidth = Number(theme.spacing(10).replace('px', ''));
    const dataColMinWidth = Number(theme.spacing(15).replace('px', ''));
    const cols: GridColDef[] = [
      {
        field: 'index',
        headerName: '#',
        width: indexColWidth,
        sortable: false,
      },
      {
        field: 'status',
        headerName: 'Status',
        width: statusColWidth,
        sortable: false,
        renderCell: params => {
          const row = params.row as PreviewRow;
          if (row.errors.length > 0) {
            return (
              <Tooltip title={row.errors.map(e => e.message).join(', ')}>
                <ErrorOutlineIcon color="error" fontSize="small" />
              </Tooltip>
            );
          }
          if (row.warnings.length > 0) {
            return (
              <Tooltip title={row.warnings.map(w => w.message).join(', ')}>
                <WarningAmberIcon color="warning" fontSize="small" />
              </Tooltip>
            );
          }
          return <CheckCircleIcon color="success" fontSize="small" />;
        },
      },
    ];

    const allKeys = new Set<string>();
    previewPage?.rows.forEach(row => {
      Object.keys(row.data).forEach(k => allKeys.add(k));
    });

    for (const key of Array.from(allKeys).sort()) {
      const headerName =
        PREVIEW_HEADERS[key] ??
        key
          .split('_')
          .map(word => word.charAt(0).toUpperCase() + word.slice(1))
          .join(' ');

      cols.push({
        field: `data_${key}`,
        headerName,
        flex: 1,
        minWidth: dataColMinWidth,
        sortable: false,
        valueGetter: (value, row) => {
          const cellValue = row.data?.[key];
          if (cellValue === null || cellValue === undefined) return '';

          if (
            key === PARSED_INPUT_KEY &&
            typeof cellValue === 'object' &&
            cellValue.content
          ) {
            return String(cellValue.content);
          }

          if (typeof cellValue === 'object') return JSON.stringify(cellValue);
          return String(cellValue);
        },
      });
    }

    return cols;
  }, [previewPage, theme]);

  const previewRows = React.useMemo(() => {
    if (!previewPage) return [];
    return previewPage.rows.map(row => ({
      ...row,
      id: row.index,
      index: row.index + 1,
    }));
  }, [previewPage]);

  // ── Render ─────────────────────────────────────────────────────

  const renderStep0 = () => (
    <Stack spacing={3}>
      <Alert severity="info" variant="outlined">
        <Typography variant="body2" sx={{ mb: 0.5 }}>
          <strong>Supported formats:</strong> JSON, JSONL, CSV, Excel
        </Typography>
        <Typography variant="body2">
          Each row is one test: scripted turns, a simulation, or both. Give
          every row a topic; a requirement and a category are optional.
        </Typography>
        <Typography variant="caption" component="div" sx={{ mt: 0.5 }}>
          • <strong>Messages:</strong> a <strong>messages</strong> column
          holding the messages as JSON, e.g. <code>{MESSAGES_EXAMPLE}</code>.
          User messages are sent; an assistant message makes the user message
          before it earlier conversation. For a test of one turn, an{' '}
          <strong>input</strong> column is the shorthand, optionally with
          expected_response and language_code
          <br />• <strong>Simulation:</strong> fill a <strong>goal</strong>, and
          optionally the situation (scenario), how Penelope plays the user
          (instructions), restrictions, min_messages or max_messages. With
          messages, Penelope carries on after them.
        </Typography>
      </Alert>

      <DragAndDropUpload
        onFileSelect={handleFileSelect}
        onFileRemove={handleFileRemove}
        selectedFile={selectedFile}
        accept={ACCEPTED_EXTENSIONS}
        maxSize={10 * 1024 * 1024}
        disabled={analyzing}
      />

      {analyzing && (
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
          <CircularProgress size="small" />
          <Typography variant="body2" color="text.secondary">
            Analyzing file...
          </Typography>
        </Box>
      )}

      {analyzeResult && (
        <Box>
          <Stack
            direction="row"
            alignItems="center"
            justifyContent="space-between"
            sx={{ mb: 1 }}
          >
            <Typography variant="subtitle2">Column Mapping</Typography>
            <Stack direction="row" spacing={1} alignItems="center">
              <Chip
                label={`Confidence: ${Math.round(analyzeResult.confidence * 100)}%`}
                size="small"
                color={analyzeResult.confidence >= 0.7 ? 'success' : 'warning'}
              />
              {analyzeResult.llm_available && (
                <Tooltip title="Re-map using AI">
                  <IconButton
                    size="small"
                    onClick={handleRemapWithLlm}
                    disabled={analyzing}
                  >
                    <AutoFixHighIcon fontSize="small" />
                  </IconButton>
                </Tooltip>
              )}
            </Stack>
          </Stack>

          <Paper
            variant="outlined"
            sx={{ p: 2, maxHeight: theme.spacing(37.5), overflow: 'auto' }}
          >
            <Stack spacing={1.5}>
              {analyzeResult.headers.map(header => (
                <Stack
                  key={header}
                  direction="row"
                  spacing={2}
                  alignItems="center"
                >
                  <Typography
                    variant="body2"
                    sx={{
                      minWidth: theme.spacing(18),
                      fontFamily: 'monospace',
                      fontWeight: 'medium',
                    }}
                  >
                    {header}
                  </Typography>
                  <ArrowForwardIcon
                    sx={{ color: 'text.disabled' }}
                    fontSize="small"
                  />
                  <FormControl
                    size="small"
                    sx={{ minWidth: theme.spacing(22) }}
                  >
                    <Select
                      inputProps={{
                        'aria-label': `Target field for ${header}`,
                      }}
                      value={mapping[header] || ''}
                      onChange={e =>
                        handleMappingChange(header, e.target.value)
                      }
                      displayEmpty
                    >
                      {targetsFor(mapping[header]).map(tf => (
                        <MenuItem key={tf.value} value={tf.value}>
                          {tf.label}
                        </MenuItem>
                      ))}
                    </Select>
                  </FormControl>
                </Stack>
              ))}
            </Stack>
          </Paper>

          {analyzeResult.sample_rows.length > 0 && (
            <Box sx={{ mt: 2 }}>
              <Typography variant="subtitle2" gutterBottom>
                Sample Data (first {analyzeResult.sample_rows.length} rows)
              </Typography>
              <Paper
                variant="outlined"
                sx={{
                  p: 1,
                  maxHeight: theme.spacing(25),
                  overflow: 'auto',
                  backgroundColor: themeArg =>
                    alpha(themeArg.palette.background.default, 0.5),
                }}
              >
                <Typography
                  component="pre"
                  variant="caption"
                  sx={{
                    m: 0,
                    fontFamily: 'monospace',
                    whiteSpace: 'pre-wrap',
                    wordBreak: 'break-word',
                  }}
                >
                  {JSON.stringify(analyzeResult.sample_rows, null, 2)}
                </Typography>
              </Paper>
            </Box>
          )}
        </Box>
      )}
    </Stack>
  );

  const renderStep1 = () => {
    const summary = parseResult?.validation_summary;
    return (
      <Stack spacing={2}>
        {summary && (
          <Stack direction="row" spacing={2} flexWrap="wrap" useFlexGap>
            <Chip
              icon={<CheckCircleIcon />}
              label={`${summary.valid_rows} valid`}
              color="success"
              variant="outlined"
              size="small"
            />
            {summary.error_count > 0 && (
              <Chip
                icon={<ErrorOutlineIcon />}
                label={`${summary.error_count} ${summary.error_count === 1 ? 'error' : 'errors'}`}
                color="error"
                variant="outlined"
                size="small"
              />
            )}
            {summary.warning_count > 0 && (
              <Chip
                icon={<WarningAmberIcon />}
                label={`${summary.warning_count} ${summary.warning_count === 1 ? 'warning' : 'warnings'}`}
                color="warning"
                variant="outlined"
                size="small"
              />
            )}
            <Chip
              label={`${summary.total_rows} total rows`}
              variant="outlined"
              size="small"
            />
          </Stack>
        )}

        {previewPage && (
          <Box sx={{ height: theme.spacing(50), width: '100%' }}>
            {loadingPage && <LinearProgress aria-label="Loading preview" />}
            <DataGrid
              rows={previewRows}
              columns={previewColumns}
              hideFooter
              disableColumnMenu
              density="compact"
              loading={loadingPage}
              sx={{
                '& .MuiDataGrid-cell': {
                  fontSize: theme.typography.body2.fontSize,
                },
              }}
            />
            {previewPage.total_pages > 1 && (
              <Box sx={{ display: 'flex', justifyContent: 'center', mt: 1 }}>
                <Pagination
                  count={previewPage.total_pages}
                  page={currentPage}
                  onChange={handlePageChange}
                  size="small"
                />
              </Box>
            )}
          </Box>
        )}
      </Stack>
    );
  };

  const renderStep2 = () => {
    if (importResult) {
      return (
        <Stack spacing={2} alignItems="center" sx={{ py: 4 }}>
          <CheckCircleIcon
            sx={{ fontSize: theme.spacing(8), color: 'success.main' }}
          />
          <Typography variant="h6">Import Complete!</Typography>
          <Typography variant="body2" color="text.secondary">
            Test set &quot;{importResult.name}&quot; has been created
            successfully.
          </Typography>
        </Stack>
      );
    }

    const summary = parseResult?.validation_summary;
    return (
      <Stack spacing={3}>
        <TextField
          label="Test Set Name"
          fullWidth
          value={testSetName}
          onChange={e => setTestSetName(e.target.value)}
          size="small"
        />
        <TextField
          label="Description (optional)"
          fullWidth
          multiline
          rows={2}
          value={testSetDescription}
          onChange={e => setTestSetDescription(e.target.value)}
          size="small"
        />

        {summary && (
          <Alert
            severity={summary.error_count > 0 ? 'warning' : 'success'}
            variant="outlined"
          >
            <Typography variant="body2">
              {summary.valid_rows} of {summary.total_rows} rows will be
              imported.
              {summary.error_count > 0 && (
                <>
                  {' '}
                  {summary.total_rows - summary.valid_rows} row(s) with errors
                  will be excluded.
                </>
              )}
            </Typography>
          </Alert>
        )}

        {importing && (
          <Box sx={{ width: '100%' }}>
            <LinearProgress aria-label="Creating test set" />
            <Typography
              variant="body2"
              color="text.secondary"
              sx={{ mt: 1, textAlign: 'center' }}
            >
              Creating test set...
            </Typography>
          </Box>
        )}
      </Stack>
    );
  };

  const canProceed = () => {
    switch (activeStep) {
      case 0:
        return (
          analyzeResult !== null &&
          Object.values(mapping).some(Boolean) &&
          !analyzing
        );
      case 1:
        return parseResult !== null && !loadingPage;
      case 2:
        return !importing && !importResult;
      default:
        return false;
    }
  };

  const handleNext = () => {
    if (activeStep === 0) {
      handleParse();
    } else if (activeStep === 1) {
      setActiveStep(2);
    } else if (activeStep === 2) {
      handleConfirm();
    }
  };

  const handleBack = () => {
    if (activeStep === 1) {
      setParseResult(null);
      setPreviewPage(null);
      setCurrentPage(1);
    }
    if (activeStep > 0) {
      setActiveStep(activeStep - 1);
    }
  };

  return (
    <Drawer
      anchor="right"
      open={open}
      onClose={handleClose}
      variant="temporary"
      ModalProps={{ keepMounted: true }}
      PaperProps={{
        'aria-labelledby': TITLE_ID,
        sx: {
          width: { xs: '100%', sm: 720 },
          display: 'flex',
          flexDirection: 'column',
          p: '30px',
          gap: 0,
          boxSizing: 'border-box',
        },
      }}
      sx={{
        '& .MuiBackdrop-root': {
          backgroundColor: BACKDROP_COLORS.create,
        },
      }}
    >
      {/* Header */}
      <Box sx={{ flexShrink: 0, mb: '24px' }}>
        <Stack
          direction="row"
          justifyContent="space-between"
          alignItems="center"
        >
          <Typography
            id={TITLE_ID}
            sx={{
              fontSize: rem(23),
              fontWeight: 700,
              lineHeight: rem(27.6),
              color: theme => theme.palette.greyscale.title,
            }}
          >
            Import Test Set from File
          </Typography>
          <IconButton
            onClick={handleClose}
            size="small"
            aria-label="Close import drawer"
          >
            <CloseIcon />
          </IconButton>
        </Stack>
      </Box>

      {/* Stepper */}
      <Box sx={{ flexShrink: 0, mb: '24px' }}>
        <Stepper activeStep={activeStep} alternativeLabel>
          {STEPS.map(label => (
            <Step key={label}>
              <StepLabel>{label}</StepLabel>
            </Step>
          ))}
        </Stepper>
      </Box>

      {/* Scrollable body */}
      <Box
        sx={{
          flex: 1,
          minHeight: 0,
          overflowY: 'auto',
          display: 'flex',
          flexDirection: 'column',
          pt: '10px',
          pb: '16px',
        }}
      >
        {error && (
          <Alert
            severity="error"
            onClose={() => setError(undefined)}
            sx={{ mb: 2 }}
          >
            {error}
          </Alert>
        )}

        {activeStep === 0 && renderStep0()}
        {activeStep === 1 && renderStep1()}
        {activeStep === 2 && renderStep2()}
      </Box>

      {/* Footer */}
      <Box sx={{ flexShrink: 0, pt: '16px' }}>
        <Box sx={{ display: 'flex', justifyContent: 'flex-end', gap: '10px' }}>
          {importResult ? (
            <Button
              variant="contained"
              onClick={handleClose}
              sx={{
                borderRadius: BORDER_RADIUS.sm,
                px: '16px',
                py: '8px',
                fontWeight: 700,
                fontSize: rem(14),
              }}
            >
              Done
            </Button>
          ) : (
            <>
              <Button
                variant="outlined"
                onClick={handleClose}
                disabled={importing}
                sx={{
                  borderWidth: 2,
                  borderColor: 'primary.main',
                  color: 'primary.main',
                  fontWeight: 700,
                  fontSize: rem(14),
                  borderRadius: BORDER_RADIUS.sm,
                  px: '16px',
                  py: '8px',
                  '&:hover': { borderWidth: 2 },
                }}
              >
                Cancel
              </Button>
              {activeStep > 0 && (
                <Button
                  variant="outlined"
                  onClick={handleBack}
                  disabled={importing || parsing}
                  sx={{
                    borderWidth: 2,
                    borderColor: 'primary.main',
                    color: 'primary.main',
                    fontWeight: 700,
                    fontSize: rem(14),
                    borderRadius: BORDER_RADIUS.sm,
                    px: '16px',
                    py: '8px',
                    '&:hover': { borderWidth: 2 },
                  }}
                >
                  Back
                </Button>
              )}
              <Button
                variant="contained"
                onClick={handleNext}
                disabled={!canProceed()}
                startIcon={
                  activeStep === 2 && importing ? (
                    <CircularProgress size={16} color="inherit" />
                  ) : undefined
                }
                sx={{
                  borderRadius: BORDER_RADIUS.sm,
                  px: '16px',
                  py: '8px',
                  fontWeight: 700,
                  fontSize: rem(14),
                  '&.Mui-disabled': {
                    bgcolor: theme => theme.palette.greyscale.border,
                    color: '#fff',
                  },
                }}
              >
                {activeStep === 0 && (parsing ? 'Parsing...' : 'Next')}
                {activeStep === 1 && 'Next'}
                {activeStep === 2 && (importing ? 'Importing...' : 'Import')}
              </Button>
            </>
          )}
        </Box>
      </Box>
    </Drawer>
  );
}
