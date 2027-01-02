'use client';

import React, { useState, useMemo, useCallback, useEffect } from 'react';
import { Box, Typography, TextField } from '@mui/material';
import { useRouter, useSearchParams } from 'next/navigation';
import { useQueryClient } from '@tanstack/react-query';
import { testRunKeys, testRunNameKeys } from '@/constants/query-keys';
import DetailTabNav from '@/components/common/DetailTabNav';
import RunBatchBanner from './RunBatchBanner';
import { TabCountBadge } from '@/components/common/TabCountBadge';
import {
  TestRunTitle,
  TestRunMetadata,
  TestRunActions,
} from './TestRunDetailHeader';
import { PageLayout } from '@/components/layout/PageLayout';
import TestRunConfigurationTab from './TestRunConfigurationTab';
import RunSummary from './summary/RunSummary';
import TestRunTags from './TestRunTags';
import TestRunLinkedEntitiesTab from './TestRunLinkedEntitiesTab';
import TestRunTracesTab from './TestRunTracesTab';
import RerunTestRunDrawer from '@/components/common/RerunTestRunDrawer';
import BaseDrawer from '@/components/common/BaseDrawer';
import { FilterState } from './TestRunFilterBar';
import { TestResultDetail } from '@/utils/api-client/interfaces/test-results';
import {
  TestRunDetail,
  VerdictMatrix,
} from '@/utils/api-client/interfaces/test-run';
import { TraceSummary } from '@/utils/api-client/interfaces/telemetry';
import { useNotifications } from '@/components/common/NotificationContext';
import { useViewingEntity } from '@/contexts/NotificationsContext';
import { NotificationSection } from '@/constants/notifications';
import { can, useCan } from '@/components/common/Can';
import { Capability } from '@/constants/capabilities';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import {
  resolveSingleCreatedRun,
  batchHref,
  watchRunHref,
  type BatchRunOutcome,
} from '@/utils/test-run-batch';
import { useTestRunDetailData } from '../hooks/useTestRunDetailData';
import { useLiveTestRun } from '../hooks/useLiveTestRun';
import { useTestRunAnnotations } from '../hooks/useTestRunAnnotations';
import { isImeComposing } from '@/utils/keyboard';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { detailPageTitle } from '@/utils/document-title';
import {
  getTestEvaluationDetails,
  getTestEvaluationSummary,
  hasConflictingAnnotation,
  matchesStatusFilter,
} from '@/utils/test-result-status';
import { TAB_KEYS, TAB_LABELS, tabIndexFromKey } from '../utils/tab-key';
import TestRunAnnotationsTab from './TestRunAnnotationsTab';
import TestResultDrawer, { TEST_RESULT_DRAWER_TAB } from './TestResultDrawer';
import { PAGE_HEADERS, directoryCrumb } from '@/constants/page-headers';
import { getPromptContent } from './test-run-results-grid-utils';
import { countOf, groupTrials, isMixed, shownTrial } from './trials';
import { metricPassed } from './trials-facts';
import { runTestsTagged, runTestsTaggedMatch } from '@/utils/test-run-utils';

interface TabPanelProps {
  children?: React.ReactNode;
  index: number;
  value: number;
}

function TabPanel({ children, value, index }: TabPanelProps) {
  return (
    <div
      role="tabpanel"
      hidden={value !== index}
      id={`test-run-tabpanel-${index}`}
      aria-labelledby={`test-run-tab-${index}`}
    >
      {value === index && <Box sx={{ pt: 3 }}>{children}</Box>}
    </div>
  );
}

interface TestRunMainViewProps {
  testRunId: string;
  testRunData: {
    id: string;
    name?: string;
    created_at: string;
    test_configuration_id?: string;
  };
  testRun: TestRunDetail;
  currentUserId: string;
  currentUserName: string;
  currentUserPicture?: string;
  initialSelectedTestId?: string;
  /** Drawer tab to open when deep-linking via selectedresult (e.g. "annotations"). */
  initialDetailTab?: string;
  /** Server-prefetched results (small runs only, only when the Tests tab is opening); see
   * `useTestRunDetailData`. */
  initialTestResults?: TestResultDetail[];
  /** Server-prefetched verdict grid, always fetched -- it's what the default Summary tab
   * renders; see `useTestRunLive`. */
  initialVerdictMatrix?: VerdictMatrix;
  /** Server-prefetched first page of this run's traces, only when the Traces tab is opening;
   * see `TestRunTracesTab`. */
  initialTraces?: TraceSummary[];
  initialTracesTotalCount?: number;
  /** Whether the test set for this run still exists (server-prefetched). `undefined` means the
   * check was skipped (no capability or no test set ID). */
  initialTestSetExists?: boolean;
  /** Whether other runs exist on the same test set (server-prefetched). */
  initialHasComparisonRuns?: boolean;
}

export default function TestRunMainView({
  testRunId,
  testRunData: _testRunData,
  testRun: initialTestRun,
  currentUserId,
  currentUserName,
  currentUserPicture,
  initialSelectedTestId,
  initialDetailTab,
  initialTestResults,
  initialVerdictMatrix,
  initialTraces,
  initialTracesTotalCount,
  initialTestSetExists,
  initialHasComparisonRuns = false,
}: TestRunMainViewProps) {
  const testRun = useLiveTestRun(testRunId, initialTestRun);
  useDocumentTitle(detailPageTitle(testRun.name, 'Test Runs'));
  // Already watching this run live on screen -- a completion notification
  // for it would be redundant noise, so mark it read on arrival instead of
  // badging/highlighting it (see useViewingEntity).
  useViewingEntity(NotificationSection.TEST_RUNS, testRunId);
  const notifications = useNotifications();
  const router = useRouter();
  const searchParams = useSearchParams();
  const queryClient = useQueryClient();

  const { count: annotationCount } = useTestRunAnnotations(testRunId);

  const preferLinkedEntities = Boolean(initialSelectedTestId);
  // Resolved once from the URL on load (so deep links like ?selectedresult=
  // or a legacy ?tab= alias land on the right tab). Later switches are local
  // state -- see handleTabChange -- so they don't force a server round trip.
  const [activeTab, setActiveTab] = useState(() =>
    tabIndexFromKey(
      searchParams.get('tab'),
      preferLinkedEntities && !searchParams.get('tab')
    )
  );

  // Only the Tests tab needs the results. Annotations queries by run id.
  const tabsNeedingResults = [TAB_KEYS.indexOf('linked_entities')];
  const needsTestResults = React.useRef(tabsNeedingResults.includes(activeTab));
  if (tabsNeedingResults.includes(activeTab)) {
    needsTestResults.current = true;
  }

  const {
    testResults: loadedTestResults,
    prompts,
    requirements,
    availableMetrics,
    loading,
    error: loadError,
    refetch: refetchTestResults,
  } = useTestRunDetailData({
    testRunId,
    enabled: needsTestResults.current,
    initialTestResults,
  });

  const handleTabChange = useCallback((newValue: number) => {
    setActiveTab(newValue);
  }, []);

  const [isDownloading, setIsDownloading] = useState(false);
  const [isRerunDrawerOpen, setIsRerunDrawerOpen] = useState(false);
  const [renameDialogOpen, setRenameDialogOpen] = useState(false);
  const [renameValue, setRenameValue] = useState('');
  const hasComparisonRuns = initialHasComparisonRuns;
  const testSetExists = initialTestSetExists ?? null;

  const [testResultUpdates, setTestResultUpdates] = useState<
    Map<string, TestResultDetail>
  >(new Map());

  const [filter, setFilter] = useState<FilterState>({
    searchQuery: '',
    statusFilter: 'all',
    selectedRequirements: [],
    overruleFilter: 'all',
    metricFilters: {},
    commentFilter: 'all',
    commentCountRange: { min: 0, max: 20 },
    taskFilter: 'all',
    taskCountRange: { min: 0, max: 10 },
    trialsFilter: 'all',
  });

  const testResults = useMemo(() => {
    if (testResultUpdates.size === 0) return loadedTestResults;
    return loadedTestResults.map(
      test => testResultUpdates.get(test.id) || test
    );
  }, [loadedTestResults, testResultUpdates]);

  // One entry per test. Without trials each holds a single result.
  const groups = useMemo(() => groupTrials(testResults), [testResults]);
  const trialsOf = useMemo(
    () =>
      new Map(
        groups
          .filter(trials => trials.length > 1)
          .flatMap(trials =>
            trials.map(one => [String(one.id), trials] as const)
          )
      ),
    [groups]
  );

  const filteredTests = useMemo(() => {
    let filtered = groups;

    if (filter.searchQuery) {
      const query = filter.searchQuery.toLowerCase();
      const mentions = (test: TestResultDetail) => {
        const promptContent = (
          getPromptContent(test, prompts) || ''
        ).toLowerCase();
        const goalContent =
          test.test_output?.test_configuration?.goal?.toLowerCase() || '';
        const evaluationContent = [
          getTestEvaluationSummary(test),
          ...getTestEvaluationDetails(test),
        ]
          .join(' ')
          .toLowerCase();
        return (
          promptContent.includes(query) ||
          goalContent.includes(query) ||
          evaluationContent.includes(query)
        );
      };
      filtered = filtered.filter(trials => trials.some(mentions));
    }

    if (filter.statusFilter !== 'all') {
      // Must use the same trusted outcome the row's own status chip renders.
      // Re-deriving it from raw metrics here made the filter disagree with
      // what the user could see: a test annotated Pass showed a "Passed"
      // chip but was excluded from the "passed" filter.
      const statusFilter = filter.statusFilter;
      filtered = filtered.filter(trials =>
        matchesStatusFilter(shownTrial(trials), statusFilter)
      );
    }

    if (filter.trialsFilter === 'mixed') {
      filtered = filtered.filter(isMixed);
    }

    if (filter.selectedRequirements.length > 0) {
      const covers = (test: TestResultDetail) => {
        const metrics = test.test_metrics?.metrics || {};
        return filter.selectedRequirements.some(requirementId => {
          const requirement = requirements.find(b => b.id === requirementId);
          if (!requirement) return false;
          return requirement.metrics.some(metric => metrics[metric.name]);
        });
      };
      filtered = filtered.filter(trials => trials.some(covers));
    }

    const activeMetricFilters = Object.entries(filter.metricFilters);
    if (activeMetricFilters.length > 0) {
      filtered = filtered.filter(trials =>
        activeMetricFilters.some(([metricName, outcome]) => {
          if (outcome === 'evaluated') {
            return trials.some(
              test => !!test.test_metrics?.metrics?.[metricName]
            );
          }
          return metricPassed(trials, metricName) === (outcome === 'passed');
        })
      );
    }

    if (filter.overruleFilter !== 'all') {
      filtered = filtered.filter(trials => {
        const hasAnnotation = trials.some(test => !!test.last_annotation);
        if (filter.overruleFilter === 'overruled') return hasAnnotation;
        if (filter.overruleFilter === 'original') return !hasAnnotation;
        if (filter.overruleFilter === 'conflicting')
          return trials.some(hasConflictingAnnotation);
        return true;
      });
    }

    if (filter.commentFilter !== 'all') {
      filtered = filtered.filter(trials => {
        const commentCount = countOf(trials, 'comments');
        if (filter.commentFilter === 'with_comments') return commentCount > 0;
        if (filter.commentFilter === 'without_comments')
          return commentCount === 0;
        if (filter.commentFilter === 'range') {
          return (
            commentCount >= filter.commentCountRange.min &&
            commentCount <= filter.commentCountRange.max
          );
        }
        return true;
      });
    }

    if (filter.taskFilter !== 'all') {
      filtered = filtered.filter(trials => {
        const taskCount = countOf(trials, 'tasks');
        if (filter.taskFilter === 'with_tasks') return taskCount > 0;
        if (filter.taskFilter === 'without_tasks') return taskCount === 0;
        if (filter.taskFilter === 'range') {
          return (
            taskCount >= filter.taskCountRange.min &&
            taskCount <= filter.taskCountRange.max
          );
        }
        return true;
      });
    }

    return filtered.map(shownTrial);
  }, [groups, filter, prompts, requirements]);

  const handleFilterChange = useCallback((newFilter: FilterState) => {
    setFilter(newFilter);
  }, []);

  const handleDrilldownToRequirement = useCallback(
    (requirementId: string) => {
      setFilter(prev => ({
        ...prev,
        selectedRequirements: [requirementId],
        statusFilter: 'failed',
        trialsFilter: 'all',
      }));
      handleTabChange(TAB_KEYS.indexOf('linked_entities'));
    },
    [handleTabChange]
  );

  const handleDrilldownToMetric = useCallback(
    (metricName: string) => {
      setFilter(prev => ({
        ...prev,
        metricFilters: { [metricName]: 'failed' },
        statusFilter: 'all',
        trialsFilter: 'all',
      }));
      handleTabChange(TAB_KEYS.indexOf('linked_entities'));
    },
    [handleTabChange]
  );

  const handleDrilldownToFailures = useCallback(() => {
    setFilter(prev => ({
      ...prev,
      selectedRequirements: [],
      metricFilters: {},
      statusFilter: 'failed',
      trialsFilter: 'all',
    }));
    handleTabChange(TAB_KEYS.indexOf('linked_entities'));
  }, [handleTabChange]);

  const handleDrilldownToMixed = useCallback(() => {
    setFilter(prev => ({
      ...prev,
      selectedRequirements: [],
      metricFilters: {},
      statusFilter: 'all',
      trialsFilter: 'mixed',
    }));
    handleTabChange(TAB_KEYS.indexOf('linked_entities'));
  }, [handleTabChange]);

  /** The Annotations tab opens a result in place rather than sending you to the Tests
   *  tab, the same way the playground opens a trace from a conversation. */
  const [openedResultId, setOpenedResultId] = useState<string | null>(null);
  const openedResult = useMemo(
    () =>
      testResults.find(result => String(result.id) === openedResultId) ?? null,
    [testResults, openedResultId]
  );

  // Results are only fetched for the Tests tab, so the first click here asks for
  // them too. The drawer opens once they arrive.
  const handleViewAnnotatedResult = useCallback((testResultId: string) => {
    needsTestResults.current = true;
    setOpenedResultId(testResultId);
  }, []);

  const handleTestResultUpdate = useCallback(
    (updatedTest: TestResultDetail) => {
      setTestResultUpdates(prev => {
        const newMap = new Map(prev);
        newMap.set(updatedTest.id, updatedTest);
        return newMap;
      });
      void refetchTestResults();
      void queryClient.invalidateQueries({
        queryKey: [...testRunKeys.all(), 'list'],
      });
    },
    [refetchTestResults, queryClient]
  );

  const handleDownload = useCallback(async () => {
    setIsDownloading(true);
    try {
      const testRunsClient = new ApiClientFactory().getTestRunsClient();
      const blob = await testRunsClient.downloadTestRun(testRunId);
      const url = window.URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = `test_run_${testRunId}_results.csv`;
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
      window.URL.revokeObjectURL(url);
      notifications.show('Test run results downloaded successfully', {
        severity: 'success',
      });
    } catch {
      notifications.show('Failed to download test run results', {
        severity: 'error',
      });
    } finally {
      setIsDownloading(false);
    }
  }, [testRunId, notifications]);

  const handleRerun = useCallback(() => {
    if (testSetExists === false) {
      return;
    }
    if (!testRun.test_configuration_id) {
      notifications.show('Cannot re-run: No test configuration found', {
        severity: 'error',
      });
      return;
    }
    const testSet = testRun.test_configuration?.test_set;
    const endpoint = testRun.test_configuration?.endpoint;
    if (!testSet?.id || !endpoint?.id) {
      notifications.show('Cannot re-run: Missing test set or endpoint data', {
        severity: 'error',
      });
      return;
    }
    setIsRerunDrawerOpen(true);
  }, [testRun, notifications, testSetExists]);

  const handleCompare = useCallback(() => {
    queryClient.setQueryData(testRunNameKeys.detail(testRunId), testRun.name);
    router.push(`/test-runs/${testRunId}/compare`);
  }, [queryClient, router, testRunId, testRun.name]);

  const handleRenameOpen = useCallback(() => {
    setRenameValue(testRun.name || '');
    setRenameDialogOpen(true);
  }, [testRun.name]);

  const handleRenameClose = useCallback(() => {
    setRenameDialogOpen(false);
  }, []);

  const handleRenameSubmit = useCallback(async () => {
    const trimmed = renameValue.trim();
    if (!trimmed || trimmed === testRun.name) {
      setRenameDialogOpen(false);
      return;
    }
    try {
      const testRunsClient = new ApiClientFactory().getTestRunsClient();
      await testRunsClient.updateTestRun(testRunId, { name: trimmed });
      notifications.show('Test run renamed successfully', {
        severity: 'success',
      });
      setRenameDialogOpen(false);
      router.refresh();
    } catch {
      notifications.show('Failed to rename test run', {
        severity: 'error',
      });
    }
  }, [renameValue, testRun.name, testRunId, notifications, router]);

  const handleRerunSuccess = useCallback(() => {
    // A re-run creates a new test run, so drop the cached test-runs list pages
    // (kept fresh for 5 min otherwise) so it shows up immediately wherever
    // handleRerunExecuted lands us -- its own detail page normally, the list
    // as a fallback.
    void queryClient.invalidateQueries({ queryKey: testRunKeys.all() });
  }, [queryClient]);

  // Jump straight to the new run in Detail view so execution is visible as
  // it happens, or to the batch page when several runs started. Falls back to
  // the runs list if the run can't be loaded.
  const handleRerunExecuted = useCallback(
    (outcome: BatchRunOutcome) => {
      if (outcome.batch_id) {
        router.push(batchHref(outcome.batch_id));
        return;
      }
      void (async () => {
        const factory = new ApiClientFactory();
        const newRun = await resolveSingleCreatedRun(
          outcome,
          factory.getTestRunsClient()
        );
        router.push(newRun ? watchRunHref(newRun.id) : '/test-runs');
      })();
    },
    [router]
  );

  useEffect(() => {
    const tab = searchParams.get('tab');
    if (initialSelectedTestId && (!tab || tab === 'results')) {
      const params = new URLSearchParams(searchParams.toString());
      params.set('tab', 'linked_entities');
      router.replace(`?${params.toString()}`, { scroll: false });
    }
  }, [initialSelectedTestId, router, searchParams]);

  const navTabs = TAB_KEYS.map((key, index) => ({
    key,
    label: TAB_LABELS[key],
    // Counted here rather than inside the tab so the badge is there before the
    // tab is opened. Same query key, so opening it costs nothing extra.
    ...(key === 'annotations' && {
      badge: <TabCountBadge count={annotationCount} />,
    }),
    id: `test-run-tab-${index}`,
    'aria-controls': `test-run-tabpanel-${index}`,
  }));

  const canExecute = useCan(Capability.TestSet.EXECUTE);
  const canRerun =
    Boolean(testRun.test_configuration_id) &&
    canExecute &&
    testSetExists !== false;

  const rerunTooltip =
    testSetExists === false
      ? 'The test set for this run no longer exists'
      : !canExecute
        ? 'You do not have permission to re-run tests'
        : !testRun.test_configuration_id
          ? 'Cannot re-run: No test configuration found'
          : 'Re-run test';

  const title = testRun.name?.trim() || `Test Run ${testRunId}`;

  return (
    <PageLayout
      breadcrumbs={[
        directoryCrumb(PAGE_HEADERS.testRuns),
        { label: title, href: `/test-runs/${testRunId}` },
      ]}
      title={
        <TestRunTitle
          testRun={testRun}
          onRename={handleRenameOpen}
          canRename={can(testRun, Capability.TestRun.UPDATE)}
        />
      }
      metadata={<TestRunMetadata testRun={testRun} />}
      actions={
        <TestRunActions
          testRun={testRun}
          onCompare={handleCompare}
          onDownload={handleDownload}
          onRerun={handleRerun}
          isDownloading={isDownloading}
          canRerun={canRerun}
          rerunTooltip={rerunTooltip}
          canCompare={hasComparisonRuns}
        />
      }
    >
      {loadError && (
        <Typography color="error" sx={{ mb: 2 }}>
          {loadError}
        </Typography>
      )}

      <BaseDrawer
        open={renameDialogOpen}
        onClose={handleRenameClose}
        title="Rename Test Run"
        onSave={() => void handleRenameSubmit()}
        saveDisabled={
          !renameValue.trim() || renameValue.trim() === testRun.name
        }
        saveButtonText="Save"
      >
        <TextField
          // eslint-disable-next-line jsx-a11y/no-autofocus -- the user just opened this form
          autoFocus
          fullWidth
          label="Name"
          value={renameValue}
          onChange={e => setRenameValue(e.target.value)}
          onKeyDown={e => {
            if (e.key === 'Enter' && !isImeComposing(e)) {
              e.preventDefault();
              void handleRenameSubmit();
            }
          }}
          sx={{ flexShrink: 0 }}
        />
      </BaseDrawer>

      <RunBatchBanner testRun={testRun} />

      <DetailTabNav
        tabs={navTabs}
        activeIndex={activeTab}
        onChange={handleTabChange}
        aria-label="Test run detail tabs"
      />

      <TabPanel value={activeTab} index={0}>
        <RunSummary
          testRunId={testRunId}
          testRun={testRun}
          initialMatrix={initialVerdictMatrix}
          onViewRequirement={handleDrilldownToRequirement}
          onViewMetric={handleDrilldownToMetric}
          onViewFailures={handleDrilldownToFailures}
          onViewMixed={handleDrilldownToMixed}
        />
        <Box sx={{ mt: 3 }}>
          <TestRunTags testRun={testRun} />
        </Box>
      </TabPanel>

      <TabPanel value={activeTab} index={1}>
        <TestRunLinkedEntitiesTab
          filteredTests={filteredTests}
          filter={filter}
          onFilterChange={handleFilterChange}
          availableRequirements={requirements}
          availableMetrics={availableMetrics}
          isDownloading={isDownloading}
          onDownload={handleDownload}
          onCompare={handleCompare}
          canCompare={hasComparisonRuns}
          onRerun={handleRerun}
          isRerunning={isRerunDrawerOpen}
          canRerun={canRerun}
          totalTests={groups.length}
          trialsOf={trialsOf}
          testRunId={testRunId}
          loading={loading}
          prompts={prompts}
          requirements={requirements}
          onTestResultUpdate={handleTestResultUpdate}
          currentUserId={currentUserId}
          currentUserName={currentUserName}
          currentUserPicture={currentUserPicture}
          initialSelectedTestId={initialSelectedTestId}
          initialDetailTab={initialDetailTab}
          testSetType={
            testRun.test_configuration?.test_set?.test_set_type?.type_value
          }
          project={testRun.test_configuration?.endpoint?.project}
          projectId={testRun.project_id ?? undefined}
          projectName={testRun.test_configuration?.endpoint?.project?.name}
          metricsSource={testRun.test_configuration?.attributes?.metrics_source}
        />
      </TabPanel>

      <TabPanel value={activeTab} index={2}>
        <TestRunConfigurationTab testRun={testRun} />
      </TabPanel>

      <TabPanel value={activeTab} index={3}>
        <TestRunTracesTab
          testRunId={testRunId}
          currentUserId={currentUserId}
          currentUserName={currentUserName}
          currentUserPicture={currentUserPicture}
          initialTraces={initialTraces}
          initialTracesTotalCount={initialTracesTotalCount}
        />
      </TabPanel>

      <TabPanel value={activeTab} index={4}>
        <TestRunAnnotationsTab
          testRunId={testRun.id}
          onViewTestResult={handleViewAnnotatedResult}
        />
        <TestResultDrawer
          open={openedResult !== null}
          onClose={() => setOpenedResultId(null)}
          test={openedResult}
          trials={openedResultId ? trialsOf.get(openedResultId) : undefined}
          onShowTrial={result => setOpenedResultId(String(result.id))}
          testRunId={testRunId}
          onTestResultUpdate={handleTestResultUpdate}
          currentUserId={currentUserId}
          currentUserName={currentUserName}
          currentUserPicture={currentUserPicture}
          initialTab={TEST_RESULT_DRAWER_TAB.annotations}
          testSetType={
            testRun.test_configuration?.test_set?.test_set_type?.type_value
          }
          project={testRun.test_configuration?.endpoint?.project}
          projectId={testRun.project_id ?? undefined}
          projectName={testRun.test_configuration?.endpoint?.project?.name}
          metricsSource={testRun.test_configuration?.attributes?.metrics_source}
        />
      </TabPanel>

      <RerunTestRunDrawer
        open={isRerunDrawerOpen}
        onClose={() => setIsRerunDrawerOpen(false)}
        data={{
          testSetId: testRun.test_configuration?.test_set?.id || '',
          testSetName: testRun.test_configuration?.test_set?.name || 'Unknown',
          testSetType:
            testRun.test_configuration?.test_set?.test_set_type?.type_value,
          endpointId: testRun.test_configuration?.endpoint?.id || '',
          endpointName: testRun.test_configuration?.endpoint?.name || 'Unknown',
          projectId: testRun.test_configuration?.endpoint?.project?.id,
          projectName:
            testRun.test_configuration?.endpoint?.project?.name || 'Unknown',
          testRunId: testRun.id,
          originalAttributes: {
            ...testRun.test_configuration?.attributes,
            // The run's own record: a schedule's configuration may have changed since.
            tests_tagged: runTestsTagged(testRun),
            tests_tagged_match: runTestsTaggedMatch(testRun),
            trials: testRun.attributes?.trials,
          },
        }}
        onSuccess={handleRerunSuccess}
        onExecuted={handleRerunExecuted}
      />
    </PageLayout>
  );
}
