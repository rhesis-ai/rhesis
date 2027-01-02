'use client';

import AnnotationIndicator from '@/components/annotations/AnnotationIndicator';
import {
  ANNOTATION_ENTITY_TYPES,
  ANNOTATION_TARGET_TYPES,
} from '@/utils/api-client/interfaces/annotation';
import React, {
  useState,
  useMemo,
  useRef,
  useCallback,
  useEffect,
} from 'react';
import {
  Box,
  Typography,
  IconButton,
  Tooltip,
  useTheme,
  alpha,
} from '@mui/material';
import {
  GridColDef,
  GridPaginationModel,
  GridRowParams,
} from '@mui/x-data-grid';
import CloseIcon from '@mui/icons-material/Close';
import RateReviewOutlinedIcon from '@mui/icons-material/RateReviewOutlined';
import CommentOutlinedIcon from '@mui/icons-material/CommentOutlined';
import TaskAltOutlinedIcon from '@mui/icons-material/TaskAltOutlined';
import ErrorOutlineIcon from '@mui/icons-material/ErrorOutline';
import CheckIcon from '@mui/icons-material/Check';
import RemoveIcon from '@mui/icons-material/Remove';
import SmartToyOutlinedIcon from '@mui/icons-material/SmartToyOutlined';
import PersonOutlineIcon from '@mui/icons-material/PersonOutline';
import BaseDataGrid from '@/components/common/BaseDataGrid';
import GridBadge from '@/components/common/GridBadge';
import TagLabel from '@/components/common/Tag';
import { TestResultDetail } from '@/utils/api-client/interfaces/test-results';
import type { Tag } from '@/utils/api-client/interfaces/tag';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import TestResultDrawer, { TEST_RESULT_DRAWER_TAB } from './TestResultDrawer';
import { useInvalidateAnnotations } from '@/hooks/useAnnotations';
import { useCan } from '@/components/common/Can';
import { Capability } from '@/constants/capabilities';
import AnnotationDrawer from '@/components/annotations/AnnotationDrawer';
import {
  automatedMetricsPassed,
  findStatusByCategory,
  getEffectiveTestResultStatus,
  getTestEvaluationDetails,
  getTestEvaluationSummary,
  getTestResultLabel,
  confirmComment,
  hasVerdict,
} from '@/utils/test-result-status';
import {
  annotationTitle,
  getEvaluationContent,
  getExecutionErrorTooltip,
  getFailedMetricNames,
  getGoalContent,
  getTestResultDisplayStatus,
  truncateText,
} from './test-run-results-grid-utils';
import { NOT_APPLICABLE_LABEL, STATUS_LABEL } from '@/constants/outcomes';
import { resultHasAnyHumanAnnotation } from './result-annotations';
import { countOf, countPassed, trialNumber } from './trials';
import TrialMark from './TrialMark';
import { EntityType } from '@/types/entity-type';
import { rem } from '@/styles/theme-constants';

interface TestsTableViewProps {
  tests: TestResultDetail[];
  prompts: Record<string, { content: string; name?: string }>;
  requirements: Array<{
    id: string;
    name: string;
    description?: string;
    metrics: Array<{ name: string; description?: string }>;
  }>;
  testRunId: string;
  loading?: boolean;
  onTestResultUpdate: (updatedTest: TestResultDetail) => void;
  currentUserId: string;
  currentUserName: string;
  currentUserPicture?: string;
  initialSelectedTestId?: string;
  /** Drawer tab key when opening via deep-link (e.g. "annotations"). */
  initialDetailTab?: string;
  testSetType?: string;
  project?: { icon?: string; useCase?: string; name?: string };
  /** The run's project; with it, a judged unit opens on its span in the trace drawer. */
  projectId?: string;
  projectName?: string;
  metricsSource?: string;
  /** The trials of tests the run played several times, by the id of each result. */
  trialsOf?: Map<string, TestResultDetail[]>;
  /** When true, grid renders inside a parent card without its own Paper shell */
  embedded?: boolean;
}

const NO_TRIALS = new Map<string, TestResultDetail[]>();

/** People's verdicts on a test's trials, when they don't all say the same: "1 passed, 1 failed". */
function disagreement(
  trials: TestResultDetail[],
  isMultiTurn: boolean
): string | null {
  const verdicts = trials.map(
    one =>
      getTestResultDisplayStatus(one, isMultiTurn).annotationData?.newStatus
  );
  const passed = verdicts.filter(verdict => verdict === 'passed').length;
  const failed = verdicts.filter(verdict => verdict === 'failed').length;
  return passed > 0 && failed > 0 ? `${passed} passed, ${failed} failed` : null;
}

export default function TestsTableView({
  tests,
  prompts,
  requirements,
  testRunId,
  loading = false,
  onTestResultUpdate,
  currentUserId,
  currentUserName,
  currentUserPicture,
  initialSelectedTestId,
  initialDetailTab,
  testSetType,
  project,
  projectId,
  projectName,
  metricsSource,
  trialsOf = NO_TRIALS,
  embedded = false,
}: TestsTableViewProps) {
  const hasTrials = trialsOf.size > 0;
  const trialsOfRow = useCallback(
    (row: TestResultDetail) => trialsOf.get(String(row.id)) ?? [row],
    [trialsOf]
  );
  const isMultiTurn =
    testSetType?.toLowerCase().includes('multi-turn') || false;
  const theme = useTheme();
  const [paginationModel, setPaginationModel] = useState<GridPaginationModel>({
    page: 0,
    pageSize: 25,
  });
  const [selectedTest, setSelectedTest] = useState<TestResultDetail | null>(
    null
  );
  const [drawerOpen, setDrawerOpen] = useState(false);
  const resolvedInitialTab =
    initialDetailTab && initialDetailTab in TEST_RESULT_DRAWER_TAB
      ? TEST_RESULT_DRAWER_TAB[
          initialDetailTab as keyof typeof TEST_RESULT_DRAWER_TAB
        ]
      : 0;
  const [initialTab, setInitialTab] = useState<number>(resolvedInitialTab);
  const [overruleDrawerOpen, setOverruleDrawerOpen] = useState(false);
  const [testToOverrule, setTestToOverrule] = useState<TestResultDetail | null>(
    null
  );
  const [hasInitialSelection, setHasInitialSelection] = useState(false);
  const [isConfirmingAnnotation, setIsConfirmingAnnotation] = useState(false);
  const isConfirmingRef = useRef(false);
  const canAnnotate = useCan(Capability.Annotation.CREATE);
  const invalidateAnnotations = useInvalidateAnnotations();
  const [localTestUpdates, setLocalTestUpdates] = useState<
    Record<string, TestResultDetail>
  >({});

  const mergedTests = useMemo(() => {
    if (Object.keys(localTestUpdates).length === 0) {
      return tests;
    }
    return tests.map(test => localTestUpdates[test.id] || test);
  }, [tests, localTestUpdates]);

  useEffect(() => {
    if (Object.keys(localTestUpdates).length === 0) return;

    const allUpdatesIncluded = Object.keys(localTestUpdates).every(testId => {
      const propTest = (trialsOf.get(testId) ?? tests).find(
        t => t.id === testId
      );
      const localTest = localTestUpdates[testId];
      return (
        propTest?.last_annotation?.annotation_id ===
        localTest?.last_annotation?.annotation_id
      );
    });

    if (allUpdatesIncluded) {
      setLocalTestUpdates({});
    }
  }, [tests, trialsOf, localTestUpdates]);

  useEffect(() => {
    if (
      !initialSelectedTestId ||
      mergedTests.length === 0 ||
      hasInitialSelection
    ) {
      return;
    }

    const isSelected = (one: TestResultDetail) =>
      one.id === initialSelectedTestId;
    const testIndex = mergedTests.findIndex(
      t => isSelected(t) || trialsOfRow(t).some(isSelected)
    );
    if (testIndex === -1) return;

    const page = Math.floor(testIndex / paginationModel.pageSize);
    setPaginationModel(prev => ({ ...prev, page }));
    setSelectedTest(
      trialsOfRow(mergedTests[testIndex]).find(isSelected) ??
        mergedTests[testIndex]
    );
    setInitialTab(resolvedInitialTab);
    setDrawerOpen(true);
    setHasInitialSelection(true);
  }, [
    initialSelectedTestId,
    mergedTests,
    paginationModel.pageSize,
    hasInitialSelection,
    resolvedInitialTab,
    trialsOfRow,
  ]);

  useEffect(() => {
    setSelectedTest(prev => {
      if (!prev) return prev;
      const updated = (trialsOf.get(String(prev.id)) ?? mergedTests).find(
        t => t.id === prev.id
      );
      return updated && updated !== prev ? updated : prev;
    });
  }, [mergedTests, trialsOf]);

  useEffect(() => {
    const maxPage = Math.max(
      0,
      Math.ceil(mergedTests.length / paginationModel.pageSize) - 1
    );
    if (paginationModel.page > maxPage) {
      setPaginationModel(prev => ({ ...prev, page: 0 }));
    }
  }, [mergedTests.length, paginationModel.page, paginationModel.pageSize]);

  const handleCloseDrawer = () => {
    setDrawerOpen(false);
  };

  const handleTestResultUpdateInDrawer = (updatedTest: TestResultDetail) => {
    // The reader may have moved to another trial while this was saved.
    setSelectedTest(prev => (prev?.id === updatedTest.id ? updatedTest : prev));
    onTestResultUpdate(updatedTest);
  };

  const handleOverruleJudgement = (
    event: React.MouseEvent,
    test: TestResultDetail
  ) => {
    event.stopPropagation();
    setTestToOverrule(test);
    setOverruleDrawerOpen(true);
  };

  const handleOverruleSave = async (testId: string) => {
    try {
      const clientFactory = new ApiClientFactory();
      const testResultsClient = clientFactory.getTestResultsClient();
      const updatedTest = await testResultsClient.getTestResult(testId);
      onTestResultUpdate(updatedTest);
    } catch (error) {
      console.error('Failed to save overrule judgement:', error);
    }
  };

  // useCallback so the columns memo below can depend on this handler without
  // being rebuilt on every render.
  const handleConfirmAnnotation = useCallback(
    async (event: React.MouseEvent, test: TestResultDetail) => {
      event.stopPropagation();
      if (isConfirmingRef.current) return;
      isConfirmingRef.current = true;

      try {
        setIsConfirmingAnnotation(true);

        const clientFactory = new ApiClientFactory();
        const testResultsClient = clientFactory.getTestResultsClient();
        const statusClient = clientFactory.getStatusClient();
        const statuses = await statusClient.getStatuses({
          entity_type: EntityType.TEST_RESULT,
        });

        // Confirm the outcome the annotator is actually looking at. Deriving it
        // from raw metrics here risked submitting a verdict that contradicted
        // the chip on screen.
        const automatedPassed = getEffectiveTestResultStatus(test) === 'Pass';

        const targetStatus = findStatusByCategory(
          statuses,
          automatedPassed ? 'passed' : 'failed'
        );
        if (!targetStatus) return;

        await new ApiClientFactory().getAnnotationsClient().createAnnotation({
          entity_type: ANNOTATION_ENTITY_TYPES.TEST_RESULT,
          entity_id: test.id,
          status_id: targetStatus.id,
          comments: confirmComment(automatedPassed),
          // Agreeing with the automation leaves nothing open to act on.
          resolved: true,
          target: {
            type: ANNOTATION_TARGET_TYPES.TEST_RESULT,
            reference: null,
          },
        });
        invalidateAnnotations();

        let updatedTest: TestResultDetail | null = null;
        const delays = [100, 200, 400, 800];

        for (const delay of delays) {
          await new Promise(resolve => setTimeout(resolve, delay));
          const fetchedTest = await testResultsClient.getTestResult(test.id);
          if (fetchedTest.last_annotation) {
            updatedTest = fetchedTest;
            break;
          }
        }

        updatedTest = await testResultsClient.getTestResult(test.id);

        setLocalTestUpdates(prev => ({
          ...prev,
          [updatedTest.id]: updatedTest,
        }));

        // Updater form rather than reading `selectedTest` from the closure:
        // the awaits above can span well over a second, by which point a
        // captured `selectedTest` may name a test the user has already
        // navigated away from.
        setSelectedTest(prev =>
          prev && prev.id === test.id ? updatedTest : prev
        );

        onTestResultUpdate(updatedTest);
      } catch (error) {
        console.error('Failed to confirm the automated result:', error);
      } finally {
        setIsConfirmingAnnotation(false);
        isConfirmingRef.current = false;
      }
    },
    [onTestResultUpdate, invalidateAnnotations]
  );

  const openTestDrawer = useCallback((test: TestResultDetail, tabIndex = 0) => {
    setSelectedTest(test);
    setInitialTab(tabIndex);
    setDrawerOpen(true);
  }, []);

  const columns = useMemo<GridColDef<TestResultDetail>[]>(() => {
    const cellTextSx = {
      overflow: 'hidden',
      textOverflow: 'ellipsis',
      display: '-webkit-box',
      WebkitLineClamp: 2,
      WebkitBoxOrient: 'vertical' as const,
    };

    const mostTrials = Math.max(
      0,
      ...[...trialsOf.values()].map(t => t.length)
    );
    const trialsColumn: GridColDef<TestResultDetail> = {
      field: 'trials',
      headerName: 'Trials',
      // Just wide enough for its marks on one line.
      width: Math.max(90, 24 + mostTrials * 20),
      flex: 0,
      sortable: false,
      disableColumnMenu: true,
      renderCell: params => {
        const trials = trialsOfRow(params.row);
        const passed = `${countPassed(trials)} of ${trials.length} ${trials.length === 1 ? 'trial' : 'trials'} passed`;
        return (
          <Tooltip title={passed}>
            <Box
              role="img"
              aria-label={`${passed}: ${trials.map(getTestResultLabel).join(', ')}`}
              sx={{ display: 'inline-flex', gap: 0.5 }}
            >
              {trials.map(one => (
                <TrialMark key={one.id} result={one} />
              ))}
            </Box>
          </Tooltip>
        );
      },
    };

    return [
      {
        field: 'goal',
        headerName: isMultiTurn ? 'Goal' : 'Prompt',
        flex: 1,
        minWidth: 240,
        sortable: false,
        disableColumnMenu: true,
        valueGetter: (_, row) => getGoalContent(row, prompts, isMultiTurn),
        renderCell: params => (
          <Tooltip title={String(params.value ?? '')} enterDelay={500}>
            <Typography variant="body2" sx={cellTextSx}>
              {truncateText(String(params.value ?? ''), 150)}
            </Typography>
          </Tooltip>
        ),
      },
      {
        field: 'result',
        headerName: 'Result',
        width: 110,
        flex: 0,
        sortable: false,
        disableColumnMenu: true,
        align: 'center',
        headerAlign: 'center',
        valueGetter: (_, row) =>
          getTestResultDisplayStatus(row, isMultiTurn).label,
        renderCell: params => {
          const status = getTestResultDisplayStatus(params.row, isMultiTurn);
          const undecided =
            getEffectiveTestResultStatus(params.row) === 'Inconclusive';
          const badge = (
            <GridBadge
              label={status.label}
              sx={{
                // Not applicable and inconclusive keep the plain grey badge: nothing failed.
                ...(!undecided && {
                  bgcolor: status.hasExecutionError
                    ? alpha(theme.palette.warning.main, 0.12)
                    : status.passed
                      ? alpha(theme.palette.success.main, 0.12)
                      : alpha(theme.palette.error.main, 0.12),
                  color: status.hasExecutionError
                    ? 'warning.dark'
                    : status.passed
                      ? 'success.dark'
                      : 'error.dark',
                }),
                // Orange only when a person overturned the verdict; confirming
                // it leaves the chip as scored.
                ...(status.hasConflict && {
                  border: `${theme.spacing(0.125)} solid ${theme.palette.warning.main}`,
                }),
              }}
            />
          );
          if (undecided) {
            return (
              <Tooltip
                title={
                  getExecutionErrorTooltip(params.row, status, requirements) ||
                  getTestEvaluationSummary(params.row)
                }
                enterDelay={500}
                describeChild
              >
                <Box
                  component="span"
                  tabIndex={0}
                  sx={{ display: 'inline-flex' }}
                >
                  {badge}
                </Box>
              </Tooltip>
            );
          }
          if (status.hasExecutionError) {
            const tooltip = getExecutionErrorTooltip(
              params.row,
              status,
              requirements
            );
            return (
              <Tooltip title={tooltip} enterDelay={500}>
                <Box component="span" sx={{ display: 'inline-flex' }}>
                  {badge}
                </Box>
              </Tooltip>
            );
          }
          if (status.isOverruled && status.annotationData) {
            const title = annotationTitle(status, status.annotationData);
            return (
              <Tooltip title={title} enterDelay={500}>
                <Box component="span" sx={{ display: 'inline-flex' }}>
                  {badge}
                </Box>
              </Tooltip>
            );
          }
          return badge;
        },
      },
      ...(hasTrials ? [trialsColumn] : []),
      {
        field: 'evaluation',
        headerName: 'Evaluation',
        flex: 1,
        minWidth: 260,
        sortable: false,
        disableColumnMenu: true,
        valueGetter: (_, row) => getEvaluationContent(row),
        renderCell: params => {
          const summary = String(params.value ?? '');
          const details = getTestEvaluationDetails(params.row);
          return (
            <Tooltip
              title={
                details.length > 0 ? (
                  <Box sx={{ whiteSpace: 'pre-line' }}>
                    {details.join('\n\n')}
                  </Box>
                ) : (
                  summary
                )
              }
              enterDelay={500}
            >
              <Typography variant="body2" sx={cellTextSx}>
                {truncateText(summary, 150)}
              </Typography>
            </Tooltip>
          );
        },
      },
      {
        field: 'tags',
        headerName: 'Tags',
        flex: 1,
        minWidth: 140,
        sortable: false,
        disableColumnMenu: true,
        renderCell: params => {
          const validTags = trialsOfRow(params.row)
            .flatMap(one => one.tags ?? [])
            .filter(
              (tag: Tag, index, all) =>
                tag &&
                tag.id &&
                tag.name &&
                all.findIndex(other => other?.id === tag.id) === index
            );
          if (validTags.length === 0) return null;

          return (
            <Box
              sx={{
                display: 'flex',
                gap: 0.5,
                flexWrap: 'nowrap',
                overflow: 'hidden',
              }}
            >
              {validTags.slice(0, 2).map((tag: Tag) => (
                <TagLabel key={tag.id} label={tag.name} />
              ))}
              {validTags.length > 2 && (
                <TagLabel label={`+${validTags.length - 2}`} />
              )}
            </Box>
          );
        },
      },
      {
        field: 'annotation',
        headerName: 'Annotation',
        width: 150,
        flex: 0,
        sortable: false,
        disableColumnMenu: true,
        align: 'center',
        headerAlign: 'center',
        renderHeader: () => (
          <Box
            sx={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              gap: 0.5,
              width: '100%',
            }}
          >
            Annotation
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.25 }}>
              <SmartToyOutlinedIcon sx={{ fontSize: rem(16) }} />
              <Typography variant="caption" color="text.secondary">
                /
              </Typography>
              <PersonOutlineIcon sx={{ fontSize: rem(16) }} />
            </Box>
          </Box>
        ),
        renderCell: params => {
          const test = params.row;
          const status = getTestResultDisplayStatus(test, isMultiTurn);
          const trials = trialsOfRow(test);
          // The row's own trial first, then any other that a person judged.
          const judged = [test, ...trials].find(
            one => getTestResultDisplayStatus(one, isMultiTurn).isOverruled
          );
          const person = judged
            ? getTestResultDisplayStatus(judged, isMultiTurn)
            : status;
          const annotator = person.annotationData?.annotator;
          const disagree = disagreement(trials, isMultiTurn);
          const failedMetrics = getFailedMetricNames(test);
          const hasMetrics =
            Object.keys(test.test_metrics?.metrics ?? {}).length > 0;
          const notExecuted =
            status.hasExecutionError &&
            getEffectiveTestResultStatus(test) !== 'Inconclusive';

          return (
            <Box
              sx={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                gap: 1.5,
                width: '100%',
              }}
            >
              <Tooltip
                title={
                  notExecuted
                    ? 'Execution Error: Test could not be executed'
                    : !status.automatedStatus
                      ? `Automated: ${hasMetrics ? NOT_APPLICABLE_LABEL : STATUS_LABEL.Inconclusive}`
                      : `Automated: ${
                          STATUS_LABEL[status.automatedStatus]
                        } (${status.count})${
                          failedMetrics.length > 0
                            ? ` - Failed: ${failedMetrics.join(', ')}`
                            : ''
                        }`
                }
              >
                <Box role="img" sx={{ display: 'flex', alignItems: 'center' }}>
                  {notExecuted || status.automatedStatus === 'Error' ? (
                    <ErrorOutlineIcon
                      sx={{ fontSize: rem(20), color: 'warning.main' }}
                    />
                  ) : !status.automatedStatus ||
                    status.automatedStatus === 'Inconclusive' ? (
                    <RemoveIcon
                      sx={{ fontSize: rem(20), color: 'text.secondary' }}
                    />
                  ) : status.automatedStatus === 'Pass' ? (
                    <CheckIcon
                      sx={{
                        fontSize: rem(20),
                        color: status.hasConflict
                          ? 'warning.main'
                          : 'success.main',
                      }}
                    />
                  ) : (
                    <CloseIcon
                      sx={{
                        fontSize: rem(20),
                        color: status.hasConflict
                          ? 'warning.main'
                          : 'error.main',
                      }}
                    />
                  )}
                </Box>
              </Tooltip>

              {disagree ? (
                <Typography variant="caption">{disagree}</Typography>
              ) : (
                <AnnotationIndicator
                  verdict={
                    person.isOverruled
                      ? (person.annotationData?.newStatus ?? 'failed')
                      : null
                  }
                  hasConflict={person.hasConflict}
                  annotator={
                    annotator && judged && trials.length > 1
                      ? `${annotator} (trial ${trialNumber(trials, judged)})`
                      : annotator
                  }
                  comment={person.annotationData?.comments}
                  emptyOpacity={0.3}
                />
              )}
            </Box>
          );
        },
      },
      {
        field: 'activity',
        headerName: 'Activity',
        width: 100,
        flex: 0,
        sortable: false,
        disableColumnMenu: true,
        align: 'center',
        headerAlign: 'center',
        renderCell: params => {
          const trials = trialsOfRow(params.row);
          const comments = countOf(trials, 'comments');
          const tasks = countOf(trials, 'tasks');
          const openFirstWith = (of: 'comments' | 'tasks') =>
            openTestDrawer(
              trials.find(one => countOf([one], of) > 0) ?? params.row,
              TEST_RESULT_DRAWER_TAB.tasks
            );

          return (
            <Box
              sx={{
                display: 'flex',
                gap: 1,
                justifyContent: 'center',
                alignItems: 'center',
                width: '100%',
              }}
            >
              {comments > 0 && (
                <Tooltip title={`${comments} comment(s) - Click to view`}>
                  <Box
                    onClick={e => {
                      e.stopPropagation();
                      openFirstWith('comments');
                    }}
                    sx={{
                      display: 'flex',
                      alignItems: 'center',
                      gap: 0.5,
                      cursor: 'pointer',
                      px: 0.5,
                      borderRadius: 1,
                      '&:hover': { bgcolor: 'action.hover' },
                    }}
                  >
                    <CommentOutlinedIcon
                      sx={{ fontSize: rem(18), color: 'action.active' }}
                    />
                    <Typography variant="caption" color="text.secondary">
                      {comments}
                    </Typography>
                  </Box>
                </Tooltip>
              )}

              {tasks > 0 && (
                <Tooltip title={`${tasks} task(s) - Click to view`}>
                  <Box
                    onClick={e => {
                      e.stopPropagation();
                      openFirstWith('tasks');
                    }}
                    sx={{
                      display: 'flex',
                      alignItems: 'center',
                      gap: 0.5,
                      cursor: 'pointer',
                      px: 0.5,
                      borderRadius: 1,
                      '&:hover': { bgcolor: 'action.hover' },
                    }}
                  >
                    <TaskAltOutlinedIcon
                      sx={{ fontSize: rem(18), color: 'action.active' }}
                    />
                    <Typography variant="caption" color="text.secondary">
                      {tasks}
                    </Typography>
                  </Box>
                </Tooltip>
              )}

              {comments === 0 && tasks === 0 && (
                <Typography variant="caption" color="text.disabled">
                  —
                </Typography>
              )}
            </Box>
          );
        },
      },
      {
        field: 'actions',
        headerName: '',
        width: 96,
        sortable: false,
        disableColumnMenu: true,
        align: 'center',
        headerAlign: 'center',
        renderCell: params => {
          const test = params.row;
          if (!canAnnotate) return null;
          const trials = trialsOfRow(test);
          // With several trials, name the one that the buttons act on.
          const which =
            trials.length > 1
              ? `trial ${trialNumber(trials, test)}`
              : 'Annotation';
          const confirmLabel = `Confirm ${which}`;
          const annotateLabel =
            trials.length > 1 ? `Annotate ${which}` : 'Annotate';

          return (
            <Box
              className="test-row-actions"
              sx={{
                display: 'flex',
                gap: '10px',
                justifyContent: 'center',
                alignItems: 'center',
                width: '100%',
              }}
            >
              {!resultHasAnyHumanAnnotation(test) && hasVerdict(test) && (
                <Tooltip title={confirmLabel}>
                  <span>
                    <IconButton
                      aria-label={confirmLabel}
                      size="small"
                      onClick={e => handleConfirmAnnotation(e, test)}
                      disabled={isConfirmingAnnotation}
                      sx={{
                        p: 0.5,
                        color: 'primary.main',
                        '&:hover': {
                          bgcolor: alpha(theme.palette.primary.main, 0.08),
                        },
                      }}
                    >
                      <CheckIcon sx={{ fontSize: rem(20) }} />
                    </IconButton>
                  </span>
                </Tooltip>
              )}

              <Tooltip title={annotateLabel}>
                <IconButton
                  size="small"
                  onClick={e => handleOverruleJudgement(e, test)}
                  sx={{
                    p: 0.5,
                    color: 'primary.main',
                    '&:hover': {
                      bgcolor: alpha(theme.palette.primary.main, 0.08),
                    },
                  }}
                >
                  <RateReviewOutlinedIcon sx={{ fontSize: rem(20) }} />
                </IconButton>
              </Tooltip>
            </Box>
          );
        },
      },
    ];
  }, [
    isMultiTurn,
    prompts,
    theme,
    isConfirmingAnnotation,
    canAnnotate,
    openTestDrawer,
    requirements,
    handleConfirmAnnotation,
    hasTrials,
    trialsOf,
    trialsOfRow,
  ]);

  return (
    <Box sx={{ width: '100%', minWidth: 0 }}>
      <BaseDataGrid
        rows={mergedTests}
        columns={columns}
        loading={loading}
        getRowId={row => row.id}
        paginationModel={paginationModel}
        onPaginationModelChange={setPaginationModel}
        pageSizeOptions={[10, 25, 50, 100]}
        onRowClick={(params: GridRowParams<TestResultDetail>) => {
          openTestDrawer(params.row);
        }}
        disablePaperWrapper={embedded}
        // The Tests tab card already pads 30px.
        contentInset={!embedded}
        sx={{
          '& .test-row-actions': {
            opacity: 0,
            pointerEvents: 'none',
            transition: 'opacity 0.15s ease',
          },
          '& .MuiDataGrid-row:hover .test-row-actions': {
            opacity: 1,
            pointerEvents: 'auto',
          },
        }}
      />

      <TestResultDrawer
        open={drawerOpen}
        onClose={handleCloseDrawer}
        test={selectedTest}
        trials={
          selectedTest ? trialsOf.get(String(selectedTest.id)) : undefined
        }
        onShowTrial={setSelectedTest}
        loading={false}
        testRunId={testRunId}
        onTestResultUpdate={handleTestResultUpdateInDrawer}
        currentUserId={currentUserId}
        currentUserName={currentUserName}
        currentUserPicture={currentUserPicture}
        initialTab={initialTab}
        testSetType={testSetType}
        project={project}
        projectId={projectId}
        projectName={projectName}
        metricsSource={metricsSource}
      />

      <AnnotationDrawer
        open={overruleDrawerOpen}
        onClose={() => setOverruleDrawerOpen(false)}
        entityType={ANNOTATION_ENTITY_TYPES.TEST_RESULT}
        entityId={testToOverrule?.id}
        onSaved={() => handleOverruleSave(testToOverrule?.id ?? '')}
        initialRequirement={testToOverrule?.test?.requirement ?? null}
        automatedPassed={
          testToOverrule ? automatedMetricsPassed(testToOverrule) : undefined
        }
      />
    </Box>
  );
}
