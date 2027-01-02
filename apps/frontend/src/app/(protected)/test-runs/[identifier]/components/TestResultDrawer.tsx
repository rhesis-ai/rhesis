'use client';

import { askedPrompt } from '@/utils/asked-prompt';
import { useTestResultAnnotationTargets } from '@/components/annotations/useAnnotationTargets';
import React, { useState, useRef, useCallback } from 'react';
import { toMentionId } from '@/components/common/MentionTextInput';
import {
  ANNOTATION_ENTITY_TYPES,
  ANNOTATION_TARGET_TYPES,
  type Annotation,
} from '@/utils/api-client/interfaces/annotation';
import { useInvalidateAnnotations } from '@/hooks/useAnnotations';
import { can, useCan } from '@/components/common/Can';
import { Capability } from '@/constants/capabilities';
import {
  Box,
  Typography,
  Skeleton,
  useTheme,
  Button,
  Stack,
} from '@mui/material';
import InfoOutlinedIcon from '@mui/icons-material/InfoOutlined';
import OpenInNewIcon from '@mui/icons-material/OpenInNew';
import { TestResultDetail } from '@/utils/api-client/interfaces/test-results';
import BaseDrawer from '@/components/common/BaseDrawer';
import DetailTabNav from '@/components/common/DetailTabNav';
import TestResultHeader from './TestResultHeader';
import TrialsHeader from './TrialsHeader';
import TestResultTags from './TestResultTags';
import TestDetailConversationTab from './TestDetailConversationTab';
import TestDetailEvaluationTab from './TestDetailEvaluationTab';
import TestDetailHistoryTab from './TestDetailHistoryTab';
import TestDetailAnnotationsTab from './TestDetailAnnotationsTab';
import TestDetailTracesTab from './TestDetailTracesTab';
import { TasksAndCommentsWrapper } from '@/components/tasks/TasksAndCommentsWrapper';
import CopyToolCallsButton from '@/components/tests/CopyToolCallsButton';
import { traceOfResult } from './result-trace';
import { trialNumber } from './trials';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import {
  findStatusByCategory,
  getEffectiveTestResultStatus,
  confirmComment,
  hasVerdict,
} from '@/utils/test-result-status';
import { EntityType } from '@/types/entity-type';
import { rem } from '@/styles/theme-constants';

export const TEST_RESULT_DRAWER_TAB = {
  conversation: 0,
  evaluation: 1,
  traces: 2,
  annotations: 3,
  history: 4,
  tasks: 5,
  /** Aliases, so links shared before the Overview tab went still open a tab. */
  overview: 0,
  metrics: 1,
  reviews: 3,
} as const;

// In display order; ids and panels come from TEST_RESULT_DRAWER_TAB, so a reorder is one edit.
const TAB_LABELS = [
  ['conversation', 'Conversation'],
  ['evaluation', 'Evaluation'],
  ['traces', 'Traces'],
  ['annotations', 'Annotations'],
  ['history', 'History'],
  ['tasks', 'Tasks & Comments'],
] as const;

interface TestResultDrawerProps {
  open: boolean;
  onClose: () => void;
  test: TestResultDetail | null;
  loading?: boolean;
  testRunId: string;
  onTestResultUpdate: (updatedTest: TestResultDetail) => void;
  currentUserId: string;
  currentUserName: string;
  currentUserPicture?: string;
  initialTab?: number;
  testSetType?: string; // e.g., "Multi-turn" or "Single-turn"
  project?: { icon?: string; useCase?: string; name?: string };
  /** The run's project; with it, a judged unit opens on its span in the trace drawer. */
  projectId?: string;
  projectName?: string;
  /** Source of metrics used in this test run */
  metricsSource?: string;
  /** Every trial of the test, in order, when the run played it several times. */
  trials?: TestResultDetail[];
  onShowTrial?: (result: TestResultDetail) => void;
}

interface TabPanelProps {
  children?: React.ReactNode;
  index: number;
  value: number;
}

function TabPanel({ children, value, index }: TabPanelProps) {
  const isActive = value === index;
  return (
    <div
      role="tabpanel"
      id={`test-detail-tabpanel-${index}`}
      aria-labelledby={`test-detail-tab-${index}`}
      style={{
        height: isActive ? '100%' : 0,
        overflow: isActive ? undefined : 'hidden',
        visibility: isActive ? undefined : 'hidden',
      }}
    >
      <Box sx={{ height: '100%' }}>{children}</Box>
    </div>
  );
}

function LoadingSkeleton() {
  return (
    <Box>
      <Skeleton variant="rectangular" height={40} sx={{ mb: 2 }} />
      <Skeleton variant="text" width="60%" height={24} sx={{ mb: 1 }} />
      <Skeleton variant="text" width="80%" height={20} sx={{ mb: 3 }} />
      <Skeleton variant="rectangular" height={200} sx={{ mb: 2 }} />
      <Skeleton variant="rectangular" height={150} />
    </Box>
  );
}

function EmptyState() {
  const theme = useTheme();

  return (
    <Box
      sx={{
        height: '100%',
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'center',
        justifyContent: 'center',
        textAlign: 'center',
      }}
    >
      <InfoOutlinedIcon
        sx={{
          fontSize: rem(64),
          color: theme.palette.text.disabled,
          mb: 2,
        }}
      />
      <Typography variant="h6" color="text.secondary" gutterBottom>
        No Test Selected
      </Typography>
      <Typography variant="body2" color="text.secondary">
        Select a test from the list to view its details
      </Typography>
    </Box>
  );
}

export default function TestResultDrawer({
  open,
  onClose,
  test,
  loading = false,
  testRunId,
  onTestResultUpdate,
  currentUserId,
  currentUserName,
  currentUserPicture,
  initialTab = 0,
  testSetType,
  project,
  projectId,
  projectName,
  metricsSource,
  trials,
  onShowTrial,
}: TestResultDrawerProps) {
  const canAnnotate = useCan(Capability.Annotation.CREATE);
  const invalidateAnnotations = useInvalidateAnnotations();
  const [activeTab, setActiveTab] = useState(initialTab);
  const [annotationInitialComment, setAnnotationInitialComment] =
    useState<string>('');
  const [annotationInitialStatus, setAnnotationInitialStatus] = useState<
    'passed' | 'failed' | undefined
  >(undefined);
  const [isConfirmingAnnotation, setIsConfirmingAnnotation] = useState(false);
  const isConfirmingRef = useRef(false);
  const theme = useTheme();

  const isMultiTurn =
    testSetType?.toLowerCase().includes('multi-turn') || false;

  const TAB = TEST_RESULT_DRAWER_TAB;

  // Update active tab when initialTab changes (when drawer opens with specific tab)
  React.useEffect(() => {
    if (open) {
      setActiveTab(initialTab);
    }
  }, [open, initialTab]);

  // Annotating a turn or a metric pre-selects no verdict: a reviewer opens it to confirm
  // as often as to dispute. "Override" is the action that starts from the opposite.
  const handleAnnotateTurn = (turnNumber: number) => {
    setAnnotationInitialComment(`@[Turn ${turnNumber}](turn:${turnNumber}) `);
    setAnnotationInitialStatus(undefined);
    // Opens the annotation drawer as an overlay via TestDetailAnnotationsTab's own
    // effect — the Conversation tab stays active so context isn't lost.
  };

  const handleAnnotateMetric = useCallback(
    (metricName: string) => {
      const slug = toMentionId(metricName);
      setAnnotationInitialComment(`@[${metricName}](metric:${slug}) `);
      setAnnotationInitialStatus(undefined);
      setActiveTab(TAB.annotations);
    },
    [TAB.annotations]
  );

  // Opens the annotation form set to the opposite of what automation decided.
  const handleOverrideVerdict = useCallback(() => {
    if (!test) return;
    const automatedPassed = getEffectiveTestResultStatus(test) === 'Pass';
    setAnnotationInitialComment('');
    setAnnotationInitialStatus(automatedPassed ? 'failed' : 'passed');
    setActiveTab(TAB.annotations);
  }, [test, TAB.annotations]);

  // `test` comes from a results-grid fetch, which strips
  // test_output.conversation_summary (the full multi-turn transcript --
  // dead weight on a grid that never renders it). Fetch the one result this
  // drawer is actually showing when it needs that transcript. Skipped when
  // `test` already carries it (a caller that fetched the single result
  // directly, e.g. after an annotation write already re-fetches via
  // getTestResult), so this never re-fetches data already in hand.
  const [fetchedTest, setFetchedTest] = useState<TestResultDetail | null>(null);
  // The evaluation tab needs the turn count to tell whole-conversation findings apart.
  const needsTranscript =
    activeTab === TAB.conversation ||
    activeTab === TAB.evaluation ||
    activeTab === TAB.annotations;

  // Dropped only when the drawer closes or swaps to a different result -- not on
  // every run of the fetch effect below, which also reruns on tab changes and
  // would then refetch the transcript each time the user came back to it.
  React.useEffect(() => {
    setFetchedTest(null);
  }, [open, test?.id]);

  React.useEffect(() => {
    const testId = test?.id;
    if (!open || !testId || !isMultiTurn || !needsTranscript) return;
    if (test?.test_output?.conversation_summary) return;
    // Compared by id, not truthiness: on a swap to another result the reset above
    // has not landed yet, and a bare null-check would read the outgoing result's
    // transcript as this one's and skip the fetch.
    if (fetchedTest?.id === testId) return;
    let cancelled = false;
    (async () => {
      try {
        const full = await new ApiClientFactory()
          .getTestResultsClient()
          .getTestResult(testId);
        if (!cancelled) setFetchedTest(full);
      } catch {
        // Conversation tab and turn mentions fall back to an empty
        // transcript; not worth surfacing an error for.
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [
    open,
    test?.id,
    test?.test_output?.conversation_summary,
    isMultiTurn,
    needsTranscript,
    fetchedTest,
  ]);

  // Same id check as the fetch guard, so the outgoing result's transcript is never
  // rendered against an incoming one during the render before the reset lands.
  // Everything else comes from `test`, which callers refresh after each write (a confirm, an
  // annotation), so the fetched copy only lends its transcript and never goes stale.
  const fetchedSummary =
    fetchedTest?.id === test?.id
      ? fetchedTest?.test_output?.conversation_summary
      : undefined;
  const conversationTest =
    test && fetchedSummary && !test.test_output?.conversation_summary
      ? {
          ...test,
          test_output: {
            ...fetchedTest?.test_output,
            ...test.test_output,
            conversation_summary: fetchedSummary,
          } as TestResultDetail['test_output'],
        }
      : test;

  // The full row behind `last_annotation`, which carries the delete affordance its summary lacks.
  const lastAnnotationId = test?.last_annotation?.annotation_id;
  const [reviewAnnotation, setReviewAnnotation] = useState<Annotation | null>(
    null
  );
  const [isUndoingReview, setIsUndoingReview] = useState(false);

  React.useEffect(() => {
    setReviewAnnotation(null);
    const testId = test?.id;
    if (!open || !testId || !lastAnnotationId) return;
    let cancelled = false;
    (async () => {
      try {
        const rows = await new ApiClientFactory()
          .getAnnotationsClient()
          .getByEntity(ANNOTATION_ENTITY_TYPES.TEST_RESULT, testId);
        if (!cancelled) {
          setReviewAnnotation(
            rows.find(a => a.id === lastAnnotationId) ?? null
          );
        }
      } catch {
        // Without the row there is just no Undo button.
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [open, test?.id, lastAnnotationId]);

  const handleUndoReview = async () => {
    if (!test || !reviewAnnotation) return;
    setIsUndoingReview(true);
    try {
      const factory = new ApiClientFactory();
      await factory
        .getAnnotationsClient()
        .deleteAnnotation(reviewAnnotation.id);
      invalidateAnnotations();
      onTestResultUpdate(
        await factory.getTestResultsClient().getTestResult(test.id)
      );
    } catch (error) {
      console.error('Failed to undo the review:', error);
    } finally {
      setIsUndoingReview(false);
    }
  };

  const canUndoReview =
    !!reviewAnnotation && can(reviewAnnotation, Capability.Annotation.DELETE);

  const { metrics: mentionableMetrics, turns: mentionableTurns } =
    useTestResultAnnotationTargets(test, conversationTest);

  const handleConfirmAutomatedAnnotation = async () => {
    if (!test) return;

    // Atomic check-and-set to prevent duplicate submissions
    if (isConfirmingRef.current) return;
    isConfirmingRef.current = true;

    try {
      setIsConfirmingAnnotation(true);

      const clientFactory = new ApiClientFactory();
      const testResultsClient = clientFactory.getTestResultsClient();
      const statusClient = clientFactory.getStatusClient();

      // Get available statuses for TestResult
      const statuses = await statusClient.getStatuses({
        entity_type: EntityType.TEST_RESULT,
      });

      // Confirm the outcome the annotator is looking at, not a re-derivation
      // from goal_evaluation that could contradict it.
      const automatedPassed = getEffectiveTestResultStatus(test) === 'Pass';

      // Find appropriate status ID using centralized utility
      const targetStatus = findStatusByCategory(
        statuses,
        automatedPassed ? 'passed' : 'failed'
      );

      if (!targetStatus) {
        return;
      }

      await new ApiClientFactory().getAnnotationsClient().createAnnotation({
        entity_type: ANNOTATION_ENTITY_TYPES.TEST_RESULT,
        entity_id: test.id,
        status_id: targetStatus.id,
        comments: confirmComment(automatedPassed),
        // Agreeing with the automation leaves nothing open to act on.
        resolved: true,
        target: { type: ANNOTATION_TARGET_TYPES.TEST_RESULT, reference: null },
      });
      invalidateAnnotations();

      // Refresh the test result
      const updatedTest = await testResultsClient.getTestResult(test.id);
      onTestResultUpdate(updatedTest);
    } catch (error) {
      console.error('Failed to confirm the automated result:', error);
    } finally {
      setIsConfirmingAnnotation(false);
      isConfirmingRef.current = false;
    }
  };

  // Handle counts change (when comments/tasks are added or deleted)
  const handleCountsChange = React.useCallback(async () => {
    if (!test) return;

    // Refetch the test result to get updated counts
    try {
      const { ApiClientFactory } =
        await import('@/utils/api-client/client-factory');
      const apiFactory = new ApiClientFactory();
      const testResultsClient = apiFactory.getTestResultsClient();
      const updatedTest = await testResultsClient.getTestResult(test.id);

      // Notify parent to update its state
      onTestResultUpdate(updatedTest);
    } catch (error) {
      console.error('Failed to update test result counts:', error);
    }
  }, [test, onTestResultUpdate]);

  // Undefined for a test played once, whose drawer then says nothing about trials.
  const shownTrialNumber =
    test && trials && trials.length > 1
      ? trialNumber(trials, test) || undefined
      : undefined;

  const resultTrace = test ? traceOfResult(test, projectId) : null;

  const drawerContent = () => {
    if (loading) {
      return <LoadingSkeleton />;
    }

    if (!test) {
      return <EmptyState />;
    }

    const testId = test.test?.id ?? test.test_id;

    return (
      <Box
        sx={{
          height: '100%',
          display: 'flex',
          flexDirection: 'column',
          overflow: 'hidden',
        }}
      >
        {trials && shownTrialNumber && onShowTrial && (
          <TrialsHeader
            trials={trials}
            shown={test}
            onShowTrial={onShowTrial}
            question={
              isMultiTurn
                ? test.test_output?.test_configuration?.goal
                : askedPrompt(test)?.content
            }
            projectId={projectId}
            active={open}
          />
        )}
        <TestResultHeader test={test} />

        <DetailTabNav
          tabs={TAB_LABELS.map(([key, label]) => ({
            key,
            label,
            id: `test-detail-tab-${TAB[key]}`,
            'aria-controls': `test-detail-tabpanel-${TAB[key]}`,
          }))}
          activeIndex={activeTab}
          onChange={setActiveTab}
          aria-label="test detail tabs"
          scrollable
        />

        {/* Tab Content - with scrolling */}
        <Box
          sx={{
            flex: 1,
            overflow: 'auto',
            // Custom scrollbar styling
            '&::-webkit-scrollbar': {
              width: '8px',
            },
            '&::-webkit-scrollbar-track': {
              background: theme.palette.background.default,
              borderRadius: '4px',
            },
            '&::-webkit-scrollbar-thumb': {
              background: theme.palette.divider,
              borderRadius: '4px',
              '&:hover': {
                background: theme.palette.action.hover,
              },
            },
          }}
        >
          <TabPanel value={activeTab} index={TAB.conversation}>
            <TestDetailConversationTab
              test={conversationTest ?? test}
              testSetType={testSetType}
              project={project}
              projectName={projectName}
              onAnnotateTurn={
                isMultiTurn && canAnnotate ? handleAnnotateTurn : undefined
              }
              onConfirmAutomatedAnnotation={
                hasVerdict(test) && canAnnotate
                  ? handleConfirmAutomatedAnnotation
                  : undefined
              }
              isConfirmingAnnotation={isConfirmingAnnotation}
              metricsSource={metricsSource}
              onShowEvaluation={() => setActiveTab(TAB.evaluation)}
              onOverrideVerdict={
                canAnnotate ? handleOverrideVerdict : undefined
              }
              trialNumber={shownTrialNumber}
              onUndoReview={canUndoReview ? handleUndoReview : undefined}
              isUndoingReview={isUndoingReview}
            />
          </TabPanel>

          <TabPanel value={activeTab} index={TAB.evaluation}>
            <TestDetailEvaluationTab
              test={conversationTest ?? test}
              metricsSource={metricsSource}
              expectedResponse={
                askedPrompt(conversationTest ?? test)?.expected_response
              }
              onAnnotateMetric={canAnnotate ? handleAnnotateMetric : undefined}
              projectId={test.project_id ?? projectId}
              testSetType={testSetType}
              trials={shownTrialNumber ? trials : undefined}
            />
          </TabPanel>

          <TabPanel value={activeTab} index={TAB.traces}>
            <TestDetailTracesTab
              key={test.id}
              test={test}
              active={activeTab === TAB.traces}
              currentUserId={currentUserId}
              currentUserName={currentUserName}
              currentUserPicture={currentUserPicture}
            />
          </TabPanel>

          <TabPanel value={activeTab} index={TAB.annotations}>
            <TestDetailAnnotationsTab
              test={test}
              onTestResultUpdate={onTestResultUpdate}
              currentUserId={currentUserId}
              initialComment={annotationInitialComment}
              initialStatus={annotationInitialStatus}
              onCommentUsed={() => {
                setAnnotationInitialComment('');
                setAnnotationInitialStatus(undefined);
              }}
              mentionableMetrics={mentionableMetrics}
              mentionableTurns={mentionableTurns}
              trials={shownTrialNumber ? trials : undefined}
              onShowTrial={onShowTrial}
            />
          </TabPanel>

          <TabPanel value={activeTab} index={TAB.history}>
            <TestDetailHistoryTab test={test} testRunId={testRunId} />
          </TabPanel>

          <TabPanel value={activeTab} index={TAB.tasks}>
            {/* Same top gap as the History tab; drawer-sized headings. */}
            <Box sx={{ pt: 3 }}>
              <TasksAndCommentsWrapper
                key={test.id}
                compact
                entityType="TestResult"
                entityId={test.id}
                currentUserId={currentUserId}
                currentUserName={currentUserName}
                currentUserPicture={currentUserPicture}
                onCountsChange={handleCountsChange}
                additionalMetadata={{ test_run_id: testRunId }}
              />
              <Box sx={{ mt: '30px' }}>
                <TestResultTags
                  testResult={test}
                  onUpdate={onTestResultUpdate}
                />
              </Box>
            </Box>
          </TabPanel>
        </Box>

        <Box
          sx={{
            flexShrink: 0,
            px: 2,
            py: 2,
            bgcolor: 'background.paper',
          }}
        >
          <Stack direction="row" spacing={2} justifyContent="flex-end">
            {resultTrace && test.test_id && (
              <CopyToolCallsButton
                traceId={resultTrace.traceId}
                projectId={resultTrace.projectId}
                testId={String(test.test_id)}
              />
            )}
            {testId && (
              <Button
                variant="outlined"
                href={`/tests/${testId}`}
                target="_blank"
                rel="noopener noreferrer"
                endIcon={<OpenInNewIcon />}
              >
                Open test
              </Button>
            )}
            <Button variant="contained" onClick={onClose}>
              Close
            </Button>
          </Stack>
        </Box>
      </Box>
    );
  };

  return (
    <BaseDrawer
      open={open}
      onClose={onClose}
      width="75%"
      resizable
      title="Test result"
      showHeader={false}
      closeButtonText=""
    >
      {drawerContent()}
    </BaseDrawer>
  );
}
