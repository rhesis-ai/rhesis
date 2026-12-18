'use client';

import React, { useState, useEffect } from 'react';
import {
  Autocomplete,
  Badge,
  Box,
  Button,
  Dialog,
  DialogActions,
  DialogContent,
  DialogContentText,
  DialogTitle,
  IconButton,
  Paper,
  Switch,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  TextField,
  Tooltip,
  createFilterOptions,
} from '@mui/material';
import {
  AttachFile as AttachFileIcon,
  Delete as DeleteIcon,
  Download as DownloadIcon,
  EditNote as EditNoteIcon,
  Save as SaveIcon,
} from '@mui/icons-material';
import { visuallyHidden } from '@mui/utils';
import { useRouter } from 'next/navigation';
import { useSession } from 'next-auth/react';
import BaseDrawer from '@/components/common/BaseDrawer';
import { plural } from '@/components/common/run-drawer/run-drawer-format';
import { drawerOutlinedFieldSx } from '@/components/common/drawerFormFieldSx';
import { PageLayout } from '@/components/layout/PageLayout';
import { Fab, FabAddIcon, FabGroup } from '@/components/common/Fab';
import MultiFileUpload from '@/components/common/MultiFileUpload';
import { useNotifications } from '@/components/common/NotificationContext';
import { useSkeletonMode } from '@/components/loading/SkeletonMode';
import { SPEC_COPY } from '@/components/tests/spec-editor/strings';
import {
  MANUAL_TEST_WRITER_HEADER,
  PAGE_HEADERS,
  directoryCrumb,
} from '@/constants/page-headers';
import { isAuthenticated } from '@/hooks/useIsAuthenticated';
import { BORDER_RADIUS, ELEVATION } from '@/styles/theme-constants';
import { EntityType } from '@/types/entity-type';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import type { Requirement } from '@/utils/api-client/interfaces/requirement';
import { MAX_TURNS } from '@/utils/api-client/interfaces/test-spec';
import type { Topic } from '@/utils/api-client/interfaces/topic';
import { saveTestSpec } from '@/utils/api-client/test-spec-api';
import {
  type ManualRow,
  emptyRow,
  rowIsEmpty,
  rowProblems,
  rowRecord,
  rowSpec,
} from './manual-rows';

const filter = createFilterOptions<string>();

const MORE_TURNS = 'More turns in the editor';

type RowText = Exclude<keyof ManualRow, 'id' | 'simulate' | 'maxTurns'>;

/** Everything the first paint needs, fetched together on the server. */
export interface ManualTestWriterInitialData {
  requirements: Requirement[];
  topics: Topic[];
}

interface ManualTestWriterProps {
  /** Server-fetched data -- when present, skips the initial client fetch. */
  initialData?: ManualTestWriterInitialData;
}

const TEXT_COLUMNS: { field: RowText; label: string }[] = [
  { field: 'input', label: SPEC_COPY.USER_SAYS },
  { field: 'expected', label: SPEC_COPY.EXPECTED_RESPONSE },
  { field: 'goal', label: SPEC_COPY.GOAL },
  { field: 'restrictions', label: SPEC_COPY.RESTRICTIONS },
];

const LABEL_COLUMNS: { field: RowText; label: string }[] = [
  { field: 'topic', label: 'Topic *' },
  { field: 'requirement', label: 'Requirement *' },
];

function LabelCell({
  value,
  options,
  label,
  disabled,
  onChange,
}: {
  value: string;
  options: string[];
  label: string;
  disabled: boolean;
  onChange: (value: string) => void;
}) {
  return (
    <Autocomplete
      freeSolo
      options={options}
      value={value}
      onChange={(_, next) => onChange(next || '')}
      onInputChange={(_, next) => onChange(next)}
      filterOptions={(opts, params) => {
        const filtered = filter(opts, params);
        if (params.inputValue && !opts.includes(params.inputValue)) {
          filtered.push(params.inputValue);
        }
        return filtered;
      }}
      renderInput={params => (
        <TextField
          {...params}
          placeholder="Select or type new..."
          size="small"
          slotProps={{
            htmlInput: { ...params.inputProps, 'aria-label': label },
          }}
        />
      )}
      disabled={disabled}
    />
  );
}

function SimulationCell({
  row,
  index,
  disabled,
  onChange,
}: {
  row: ManualRow;
  index: number;
  disabled: boolean;
  onChange: (changes: Partial<ManualRow>) => void;
}) {
  const rowLabel = `row ${index + 1}`;
  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1 }}>
      <Switch
        checked={row.simulate}
        disabled={disabled}
        onChange={e => onChange({ simulate: e.target.checked })}
        slotProps={{
          input: { 'aria-label': `${SPEC_COPY.SIMULATION}, ${rowLabel}` },
        }}
      />
      {row.simulate && (
        <>
          <TextField
            size="small"
            multiline
            minRows={2}
            value={row.instructions}
            placeholder={SPEC_COPY.INSTRUCTIONS}
            onChange={e => onChange({ instructions: e.target.value })}
            slotProps={{
              htmlInput: {
                'aria-label': `${SPEC_COPY.INSTRUCTIONS}, ${rowLabel}`,
              },
            }}
            disabled={disabled}
          />
          <TextField
            size="small"
            multiline
            minRows={2}
            value={row.scenario}
            placeholder={SPEC_COPY.SCENARIO}
            onChange={e => onChange({ scenario: e.target.value })}
            slotProps={{
              htmlInput: { 'aria-label': `${SPEC_COPY.SCENARIO}, ${rowLabel}` },
            }}
            disabled={disabled}
          />
          <TextField
            size="small"
            type="number"
            label={SPEC_COPY.MAX_TURNS}
            value={row.maxTurns}
            onChange={e =>
              onChange({
                maxTurns: Math.min(
                  MAX_TURNS,
                  Math.max(1, Number(e.target.value) || 1)
                ),
              })
            }
            slotProps={{ htmlInput: { min: 1, max: MAX_TURNS } }}
            disabled={disabled}
          />
        </>
      )}
    </Box>
  );
}

/**
 * Writes tests in bulk, one per row. A row is a question with its expected answer, a goal
 * for a simulated user, or a written opening that a simulated user carries on.
 */
export default function ManualTestWriter({
  initialData,
}: ManualTestWriterProps) {
  const router = useRouter();
  const { status } = useSession();
  const notifications = useNotifications();
  // As the route's loading view: nothing fetched, the table drawn inert.
  const skeleton = useSkeletonMode();

  const [rows, setRows] = useState<ManualRow[]>(() => [emptyRow('1')]);
  const [requirements, setRequirements] = useState<Requirement[]>(
    initialData?.requirements ?? []
  );
  const [topics, setTopics] = useState<Topic[]>(initialData?.topics ?? []);
  const [loading, setLoading] = useState(initialData === undefined);
  const [pendingFiles, setPendingFiles] = useState<Record<string, File[]>>({});
  const [attachRowId, setAttachRowId] = useState<string | null>(null);
  const [showSaveDrawer, setShowSaveDrawer] = useState(false);
  const [testSetName, setTestSetName] = useState('');
  const [saving, setSaving] = useState(false);
  const [editorRowId, setEditorRowId] = useState<string | null>(null);

  useEffect(() => {
    if (initialData !== undefined || !isAuthenticated(status)) return;
    const factory = new ApiClientFactory();
    const byName = { sort_by: 'name', sort_order: 'asc' as const };
    Promise.all([
      factory.getRequirementClient().getRequirements(byName),
      factory
        .getTopicClient()
        .getTopics({ ...byName, entity_type: EntityType.TEST }),
    ])
      .then(([reqs, tops]) => {
        setRequirements(reqs.filter(r => r.id && r.name?.trim()));
        setTopics(tops);
      })
      .catch(() =>
        notifications.show('Failed to load test dimensions', {
          severity: 'error',
        })
      )
      .finally(() => setLoading(false));
  }, [notifications, status, initialData]);

  const updateRow = (id: string, changes: Partial<ManualRow>) =>
    setRows(prev => prev.map(r => (r.id === id ? { ...r, ...changes } : r)));

  const deleteRow = (id: string) => {
    setRows(prev => (prev.length > 1 ? prev.filter(r => r.id !== id) : prev));
    setPendingFiles(prev => {
      const { [id]: _removed, ...rest } = prev;
      return rest;
    });
  };

  const filledRows = rows.filter(row => !rowIsEmpty(row));

  const handleSave = () => {
    if (!filledRows.length) {
      notifications.show('Please add at least one test case', {
        severity: 'error',
      });
      return;
    }
    const firstProblem = filledRows
      .map((row, i) => ({ i, problems: rowProblems(row) }))
      .find(({ problems }) => problems.length);
    if (firstProblem) {
      notifications.show(
        `Row ${firstProblem.i + 1}: ${firstProblem.problems.join('; ')}`,
        { severity: 'error' }
      );
      return;
    }
    setShowSaveDrawer(true);
  };

  /** Uploads a row's files and puts them on its first turn. */
  const attachFiles = async (
    factory: ApiClientFactory,
    row: ManualRow,
    testId: string
  ) => {
    const uploaded = await factory
      .getFilesClient()
      .uploadFiles(pendingFiles[row.id], testId, EntityType.TEST);
    const spec = rowSpec(row);
    // Files on no turn are the simulated user's to attach.
    if (!spec.turns.length) return;
    spec.turns[0].files = uploaded.map(file => file.id);
    await saveTestSpec(testId, spec);
  };

  /**
   * Creates tests one by one, so each row's files can go on its first turn. A row that
   * fails doesn't stop the rest, so the tests already made still join the set.
   */
  const createWithFiles = async (factory: ApiClientFactory) => {
    const ids: string[] = [];
    let failedTests = 0;
    let failedUploads = 0;
    for (const row of filledRows) {
      let testId: string;
      try {
        testId = (await factory.getTestsClient().createTest(rowRecord(row))).id;
      } catch {
        failedTests++;
        continue;
      }
      ids.push(testId);
      if (!pendingFiles[row.id]?.length) continue;
      try {
        await attachFiles(factory, row, testId);
      } catch {
        failedUploads++;
      }
    }
    return { ids, failedTests, failedUploads };
  };

  const handleConfirmSave = async () => {
    setSaving(true);
    try {
      const factory = new ApiClientFactory();
      const name = testSetName.trim();
      const testSetId = name
        ? (await factory.getTestSetsClient().createTestSet({ name })).id
        : undefined;
      const hasFiles = filledRows.some(r => pendingFiles[r.id]?.length);
      let created = filledRows.length;
      const failed: string[] = [];
      if (hasFiles) {
        const result = await createWithFiles(factory);
        created = result.ids.length;
        if (result.failedTests) failed.push(plural(result.failedTests, 'test'));
        if (result.failedUploads)
          failed.push(plural(result.failedUploads, 'file upload'));
        if (testSetId && result.ids.length) {
          await factory
            .getTestSetsClient()
            .associateTestsWithTestSet(testSetId, result.ids);
        }
      } else {
        await factory.getTestsClient().createTestsBulk({
          tests: filledRows.map(rowRecord),
          ...(testSetId ? { test_set_id: testSetId } : {}),
        });
      }
      notifications.show(
        `Created ${plural(created, 'test')}${name ? ' and a test set' : ''}` +
          (failed.length ? `. Failed: ${failed.join(', ')}` : ''),
        { severity: failed.length ? 'warning' : 'success' }
      );
      setShowSaveDrawer(false);
      router.push(testSetId ? `/test-sets/${testSetId}` : '/tests');
    } catch (error) {
      notifications.show(
        error instanceof Error ? error.message : 'Failed to save test cases',
        { severity: 'error' }
      );
    } finally {
      setSaving(false);
    }
  };

  /** Saves one row on its own and opens its test page, where turns are edited. */
  const saveAndOpen = async (row: ManualRow) => {
    setEditorRowId(null);
    setSaving(true);
    try {
      const factory = new ApiClientFactory();
      const testId = (await factory.getTestsClient().createTest(rowRecord(row)))
        .id;
      if (pendingFiles[row.id]?.length) {
        try {
          await attachFiles(factory, row, testId);
        } catch {
          notifications.show('Saved the test, but its files failed to upload', {
            severity: 'warning',
          });
        }
      }
      router.push(`/tests/${testId}`);
    } catch (error) {
      notifications.show(
        error instanceof Error ? error.message : 'Failed to save the test',
        { severity: 'error' }
      );
      setSaving(false);
    }
  };

  const handleOpenInEditor = (row: ManualRow, index: number) => {
    const problems = rowProblems(row);
    if (rowIsEmpty(row) || problems.length) {
      notifications.show(
        `Row ${index + 1}: ${problems.join('; ') || 'nothing to save'}`,
        { severity: 'error' }
      );
      return;
    }
    if (filledRows.some(r => r.id !== row.id)) {
      setEditorRowId(row.id);
      return;
    }
    void saveAndOpen(row);
  };

  const handleExport = () => {
    const link = document.createElement('a');
    link.href =
      'data:application/json;charset=utf-8,' +
      encodeURIComponent(JSON.stringify(filledRows.map(rowRecord), null, 2));
    link.download = `test-cases-${Date.now()}.json`;
    link.click();
  };

  const labelOptions: Record<string, string[]> = {
    topic: topics.map(t => t.name),
    requirement: requirements.map(r => r.name),
  };
  const attachIndex = rows.findIndex(r => r.id === attachRowId);
  const editorIndex = rows.findIndex(r => r.id === editorRowId);
  const otherFilled = filledRows.filter(r => r.id !== editorRowId).length;

  return (
    <>
      <PageLayout
        title={MANUAL_TEST_WRITER_HEADER.title}
        description={MANUAL_TEST_WRITER_HEADER.description}
        breadcrumbs={[
          directoryCrumb(PAGE_HEADERS.tests),
          { label: MANUAL_TEST_WRITER_HEADER.title },
        ]}
        actions={
          <FabGroup>
            <Fab
              icon={<DownloadIcon />}
              tooltip="Export test cases"
              onClick={handleExport}
              disabled={loading || !filledRows.length}
            />
            <Fab
              icon={<FabAddIcon />}
              tooltip="Add test case"
              onClick={() =>
                setRows(prev => [...prev, emptyRow(String(Date.now()))])
              }
              disabled={loading}
            />
            <Fab
              icon={<SaveIcon />}
              tooltip="Save"
              onClick={handleSave}
              disabled={loading}
            />
          </FabGroup>
        }
      >
        <Box sx={{ my: 2 }}>
          <Paper
            inert={skeleton || undefined}
            sx={{
              width: '100%',
              borderRadius: BORDER_RADIUS.md,
              boxShadow: ELEVATION.xs,
              overflow: 'hidden',
            }}
          >
            <TableContainer sx={{ overflowX: 'auto' }}>
              <Table size="small">
                <TableHead>
                  <TableRow>
                    {TEXT_COLUMNS.map(col => (
                      <TableCell key={col.field} sx={{ minWidth: 260 }}>
                        {col.label}
                      </TableCell>
                    ))}
                    <TableCell sx={{ minWidth: 220 }}>
                      {SPEC_COPY.SIMULATION}
                    </TableCell>
                    {LABEL_COLUMNS.map(col => (
                      <TableCell key={col.field} sx={{ minWidth: 200 }}>
                        {col.label}
                      </TableCell>
                    ))}
                    <TableCell>Files</TableCell>
                    <TableCell>
                      <Box component="span" sx={visuallyHidden}>
                        Actions
                      </Box>
                    </TableCell>
                  </TableRow>
                </TableHead>
                <TableBody>
                  {rows.map((row, index) => (
                    <TableRow key={row.id}>
                      {TEXT_COLUMNS.map(col => (
                        <TableCell key={col.field} sx={{ p: 1 }}>
                          <TextField
                            fullWidth
                            multiline
                            minRows={2}
                            size="small"
                            value={row[col.field]}
                            onChange={e =>
                              updateRow(row.id, { [col.field]: e.target.value })
                            }
                            slotProps={{
                              htmlInput: {
                                'aria-label': `${col.label}, row ${index + 1}`,
                              },
                            }}
                            disabled={loading}
                          />
                        </TableCell>
                      ))}
                      <TableCell sx={{ p: 1 }}>
                        <SimulationCell
                          row={row}
                          index={index}
                          disabled={loading}
                          onChange={changes => updateRow(row.id, changes)}
                        />
                      </TableCell>
                      {LABEL_COLUMNS.map(col => (
                        <TableCell key={col.field} sx={{ p: 1 }}>
                          <LabelCell
                            value={row[col.field]}
                            options={labelOptions[col.field]}
                            label={`${col.label}, row ${index + 1}`}
                            disabled={loading}
                            onChange={value =>
                              updateRow(row.id, { [col.field]: value })
                            }
                          />
                        </TableCell>
                      ))}
                      <TableCell sx={{ textAlign: 'center' }}>
                        <Tooltip title="Attach files">
                          <IconButton
                            size="small"
                            aria-label={`Attach files, row ${index + 1}`}
                            onClick={() => setAttachRowId(row.id)}
                            disabled={loading}
                          >
                            <Badge
                              badgeContent={pendingFiles[row.id]?.length ?? 0}
                              color="primary"
                              max={9}
                            >
                              <AttachFileIcon fontSize="small" />
                            </Badge>
                          </IconButton>
                        </Tooltip>
                      </TableCell>
                      <TableCell sx={{ px: 1, whiteSpace: 'nowrap' }}>
                        <Tooltip title={MORE_TURNS}>
                          <span>
                            <IconButton
                              aria-label={`${MORE_TURNS}, row ${index + 1}`}
                              onClick={() => handleOpenInEditor(row, index)}
                              disabled={loading || saving}
                              size="small"
                            >
                              <EditNoteIcon fontSize="small" />
                            </IconButton>
                          </span>
                        </Tooltip>
                        <IconButton
                          aria-label={`Delete test case, row ${index + 1}`}
                          onClick={() => deleteRow(row.id)}
                          disabled={rows.length === 1 || loading}
                          size="small"
                        >
                          <DeleteIcon fontSize="small" />
                        </IconButton>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </TableContainer>
          </Paper>
        </Box>
      </PageLayout>

      <BaseDrawer
        open={showSaveDrawer}
        onClose={() => setShowSaveDrawer(false)}
        title="Save Test Cases"
        onSave={handleConfirmSave}
        saveButtonText={saving ? 'Saving...' : 'Save'}
        saveDisabled={saving}
        loading={saving}
      >
        <TextField
          fullWidth
          label="Test Set Name (Optional)"
          placeholder="Leave empty to save tests without a set"
          value={testSetName}
          onChange={e => setTestSetName(e.target.value)}
          helperText="If provided, tests will be grouped into a reusable test set"
          disabled={saving}
          sx={drawerOutlinedFieldSx}
        />
      </BaseDrawer>

      <Dialog
        open={editorRowId !== null}
        onClose={() => setEditorRowId(null)}
        maxWidth="xs"
        fullWidth
        aria-labelledby="manual-editor-title"
        aria-describedby="manual-editor-text"
      >
        <DialogTitle id="manual-editor-title">
          Open row {editorIndex + 1} in the editor?
        </DialogTitle>
        <DialogContent>
          <DialogContentText id="manual-editor-text">
            This saves row {editorIndex + 1} as a test and opens its page.{' '}
            {plural(otherFilled, 'other row')} won&apos;t be saved.
          </DialogContentText>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setEditorRowId(null)}>Cancel</Button>
          <Button
            variant="contained"
            onClick={() => {
              const row = rows.find(r => r.id === editorRowId);
              if (row) void saveAndOpen(row);
            }}
          >
            Save row and open
          </Button>
        </DialogActions>
      </Dialog>

      <Dialog
        open={attachRowId !== null}
        onClose={() => setAttachRowId(null)}
        maxWidth="sm"
        fullWidth
        aria-labelledby="manual-attach-title"
      >
        <DialogTitle id="manual-attach-title">
          Attach files to row {attachIndex + 1}
        </DialogTitle>
        <DialogContent>
          {attachRowId && (
            <MultiFileUpload
              selectedFiles={pendingFiles[attachRowId] ?? []}
              onFilesSelect={files =>
                setPendingFiles(prev => ({
                  ...prev,
                  [attachRowId]: [...(prev[attachRowId] ?? []), ...files],
                }))
              }
              onFileRemove={idx =>
                setPendingFiles(prev => ({
                  ...prev,
                  [attachRowId]: (prev[attachRowId] ?? []).filter(
                    (_, i) => i !== idx
                  ),
                }))
              }
            />
          )}
        </DialogContent>
        <DialogActions>
          <Button variant="contained" onClick={() => setAttachRowId(null)}>
            Done
          </Button>
        </DialogActions>
      </Dialog>
    </>
  );
}
