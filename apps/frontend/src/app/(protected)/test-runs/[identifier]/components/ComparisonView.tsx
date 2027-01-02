'use client';

import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import {
  Box,
  Button,
  Typography,
  Select,
  MenuItem,
  FormControl,
  InputLabel,
  Chip,
} from '@mui/material';
import OpenInNewIcon from '@mui/icons-material/OpenInNew';
import Link from 'next/link';
import type { TestResultDetail } from '@/utils/api-client/interfaces/test-results';
import { experimentHref } from '@/utils/experiment-links';
import { useAnnounce } from '@/components/common/LiveAnnouncer';
import { testRunComparisonKeys } from '@/constants/query-keys';
import { can } from '@/components/common/Can';
import { Capability } from '@/constants/capabilities';
import type { WithPermittedActions } from '@/types/affordances';
import { PageLayout } from '@/components/layout/PageLayout';
import { DetailTabNav } from '@/components/common/DetailTabNav';
import { BiotechIcon } from '@/components/icons';
import { shortVersion } from '@/utils/api-client/interfaces/parameters';
import { formatDate } from '@/utils/date';
import { resultsPassRate } from '@/constants/outcomes';
import ComparedRunsTable from './ComparedRunsTable';
import ComparisonVerdict, {
  mainMetric,
  noiseSentence,
  verdictLabel,
} from './ComparisonVerdict';
import ComparisonTests from './ComparisonTests';
import ComparisonTitle, { comparisonCrumbs, runName } from './ComparisonTitle';
import ComparisonPlaceholder from './ComparisonPlaceholder';
import { COMPARISON_TABS, TAB } from './comparison-tabs';
import ComparisonExplanation from './ComparisonExplanation';
import TrialsDrawer from './TrialsDrawer';
import {
  buildComparisonTests,
  countChanges,
  exampleOf,
  type ComparisonTest,
} from './comparison-tests';
import { getPromptContent } from './test-run-results-grid-utils';
import { useTestRunUsage } from '../hooks/useTestRunUsage';
import { useRunComparison } from '../hooks/useRunComparison';
import { groupTrials, shownTrial } from './trials';

// Each test once, as on the run page.
const testsPassRate = (results: TestResultDetail[]) =>
  resultsPassRate(groupTrials(results).map(shownTrial));

interface RunExperimentInfo {
  experiment_id?: string;
  parameter_version?: string;
  experiment_name?: string;
}

interface ComparisonViewProps {
  currentTestRun: {
    id: string;
    name?: string;
    created_at: string;
  } & RunExperimentInfo &
    WithPermittedActions;
  currentTestResults: TestResultDetail[];
  availableTestRuns: Array<
    {
      id: string;
      name?: string;
      created_at: string;
      pass_rate?: number;
    } & RunExperimentInfo
  >;
  onLoadBaseline: (testRunId: string) => Promise<TestResultDetail[]>;
  prompts: Record<string, { content: string; name?: string }>;
  testSetType?: string;
  project?: { icon?: string; useCase?: string; name?: string };
  projectName?: string;
  initialBaselineId?: string;
}

function ExperimentRunLink({
  experimentId,
  parameterVersion,
  experimentName,
}: {
  experimentId?: string;
  parameterVersion?: string;
  experimentName?: string;
}) {
  if (!experimentId || !parameterVersion) return null;

  return (
    <Link
      href={experimentHref(experimentId, parameterVersion)}
      target="_blank"
      rel="noopener noreferrer"
      style={{ textDecoration: 'none' }}
    >
      <Box
        sx={{
          display: 'flex',
          alignItems: 'center',
          gap: 0.75,
          '&:hover .experiment-label': {
            color: 'primary.main',
            textDecoration: 'underline',
          },
        }}
      >
        <BiotechIcon fontSize="small" sx={{ color: 'text.secondary' }} />
        <Typography
          variant="caption"
          className="experiment-label"
          color="text.secondary"
        >
          {experimentName || 'Experiment'}
        </Typography>
        <Chip
          label={shortVersion(parameterVersion)}
          size="small"
          variant="outlined"
        />
        <OpenInNewIcon fontSize="inherit" sx={{ color: 'text.disabled' }} />
      </Box>
    </Link>
  );
}

const experimentLink = (run?: RunExperimentInfo) =>
  run?.experiment_id && run.parameter_version ? (
    <ExperimentRunLink
      experimentId={run.experiment_id}
      parameterVersion={run.parameter_version}
      experimentName={run.experiment_name}
    />
  ) : undefined;

function BaselineSelect({
  runs,
  value,
  onChange,
}: {
  runs: ComparisonViewProps['availableTestRuns'];
  value: string;
  onChange: (runId: string) => void;
}) {
  const labelId = React.useId();
  return (
    <FormControl size="small">
      <InputLabel id={labelId}>Baseline</InputLabel>
      <Select
        labelId={labelId}
        label="Baseline"
        value={value}
        onChange={e => onChange(e.target.value)}
        // Without the date: the server would write it in its own time zone.
        renderValue={id => {
          const run = runs.find(r => r.id === id);
          return run ? runName(run) : '';
        }}
      >
        {runs.map(run => (
          <MenuItem key={run.id} value={run.id}>
            {runName(run)}
            <Typography
              component="span"
              variant="caption"
              color="text.secondary"
              sx={{ ml: 1 }}
            >
              {formatDate(run.created_at)}
            </Typography>
          </MenuItem>
        ))}
      </Select>
    </FormControl>
  );
}

export default function ComparisonView({
  currentTestRun,
  currentTestResults,
  availableTestRuns,
  onLoadBaseline,
  prompts,
  testSetType,
  project,
  projectName,
  initialBaselineId,
}: ComparisonViewProps) {
  const [selectedBaselineId, setSelectedBaselineId] = useState<string>(
    initialBaselineId || availableTestRuns[0]?.id || ''
  );
  const [selectedTest, setSelectedTest] = useState<ComparisonTest | null>(null);
  const [detailsOpen, setDetailsOpen] = useState(false);
  const [chosenTab, setChosenTab] = useState<string>();
  const tabsId = React.useId();
  const announce = useAnnounce();

  // Determine if this is a multi-turn test
  const isMultiTurn =
    testSetType?.toLowerCase().includes('multi-turn') || false;

  const baselineQuery = useQuery({
    queryKey: testRunComparisonKeys.baselineResults(selectedBaselineId),
    queryFn: () => onLoadBaseline(selectedBaselineId),
    enabled: selectedBaselineId !== '',
    retry: false,
    refetchOnWindowFocus: false,
  });
  const baselineTestResults = baselineQuery.data;

  const baselineRun = availableTestRuns.find(r => r.id === selectedBaselineId);
  // The hook no-ops on an empty id.
  const currentUsage = useTestRunUsage(currentTestRun.id);
  const baselineUsage = useTestRunUsage(baselineRun?.id ?? '');
  const { comparison, explain, explaining } = useRunComparison(
    currentTestRun.id,
    selectedBaselineId
  );

  // Calculate baseline pass rate from test results
  const baselinePassRate = useMemo(() => {
    return testsPassRate(baselineTestResults ?? []);
  }, [baselineTestResults]);

  // One entry per test, its trials on each side counted together.
  const allComparisonTests: ComparisonTest[] = useMemo(
    () =>
      baselineTestResults
        ? buildComparisonTests(currentTestResults, baselineTestResults)
        : [],
    [currentTestResults, baselineTestResults]
  );

  // Calculate current run pass rate
  const currentPassRate = useMemo(() => {
    // Kept exact. Rounding here and not on the baseline made the delta subtract
    // a rounded figure from an unrounded one, so it could disagree with the two
    // percentages printed either side of it. Rounding happens where it is shown.
    return testsPassRate(currentTestResults);
  }, [currentTestResults]);

  const openDetails = (test: ComparisonTest) => {
    setSelectedTest(test);
    setDetailsOpen(true);
  };
  const showExample = (resultId: string) => {
    const example = exampleOf(resultId, allComparisonTests);
    if (example) openDetails(example);
  };

  const promptOf = React.useCallback(
    (result: TestResultDetail) =>
      isMultiTurn
        ? result.test_output?.test_configuration?.goal || 'No goal available'
        : getPromptContent(result, prompts) || 'No prompt available',
    [isMultiTurn, prompts]
  );
  const replyOf = React.useCallback(
    (result: TestResultDetail) =>
      isMultiTurn
        ? result.test_output?.goal_evaluation?.reason ||
          'No evaluation available'
        : result.test_output?.output || 'No response available',
    [isMultiTurn]
  );

  const explanation = comparison?.explanation;
  const worse = countChanges(allComparisonTests).regressed;
  const metric = comparison && mainMetric(comparison);
  const tabs = COMPARISON_TABS.filter(
    ({ key }) => key !== TAB.WHY || explanation
  ).map(tab => ({
    ...tab,
    label:
      tab.key === TAB.TESTS && worse ? `Tests (${worse} worse)` : tab.label,
    id: `${tabsId}-${tab.key}`,
    'aria-controls': `${tabsId}-panel`,
  }));
  const tab = tabs.find(({ key }) => key === chosenTab) ?? tabs[0];

  const waiting = baselineQuery.isPending || comparison === undefined;

  // Kept in the address, so a shared link opens the same comparison.
  useEffect(() => {
    const address = `?baseline=${selectedBaselineId}`;
    if (selectedBaselineId && window.location.search !== address)
      window.history.replaceState(null, '', address);
  }, [selectedBaselineId]);

  const switched = useRef(false);
  const showBaseline = (runId: string) => {
    switched.current = true;
    setSelectedBaselineId(runId);
  };
  useEffect(() => {
    if (waiting || !switched.current) return;
    switched.current = false;
    announce(comparison ? verdictLabel(comparison) : 'No verdict');
  }, [waiting, comparison, selectedBaselineId, announce]);

  return (
    <PageLayout
      breadcrumbs={comparisonCrumbs(currentTestRun)}
      title={
        <ComparisonTitle name={runName(currentTestRun)}>
          <BaselineSelect
            runs={availableTestRuns}
            value={selectedBaselineId}
            onChange={showBaseline}
          />
        </ComparisonTitle>
      }
    >
      {waiting && <ComparisonPlaceholder />}
      {!waiting && (
        <Box sx={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
          <ComparisonVerdict comparison={comparison ?? null} />
          {baselineQuery.isError && (
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 2 }}>
              <Typography variant="body2">
                The baseline&apos;s results did not load.
              </Typography>
              <Button
                size="small"
                variant="outlined"
                onClick={() => void baselineQuery.refetch()}
              >
                Try again
              </Button>
            </Box>
          )}
          {baselineTestResults && (
            <>
              <DetailTabNav
                tabs={tabs}
                activeIndex={tabs.indexOf(tab)}
                onChange={index => setChosenTab(tabs[index].key)}
                aria-label="Comparison"
              />
              <Box
                role="tabpanel"
                id={`${tabsId}-panel`}
                aria-labelledby={tab.id}
              >
                {tab.key === TAB.WHY && explanation && (
                  <ComparisonExplanation
                    explanation={explanation}
                    onShowExample={showExample}
                    onExplain={
                      can(currentTestRun, Capability.TestRun.UPDATE)
                        ? explain
                        : undefined
                    }
                    explaining={explaining}
                  />
                )}
                {tab.key === TAB.TESTS && (
                  <ComparisonTests
                    tests={allComparisonTests}
                    promptOf={promptOf}
                    replyOf={replyOf}
                    onOpenDetails={openDetails}
                  />
                )}
                {tab.key === TAB.RUNS && (
                  <ComparedRunsTable
                    baseline={{
                      created_at: baselineRun?.created_at,
                      passRate: baselinePassRate,
                      usage: baselineUsage,
                      experiment: experimentLink(baselineRun),
                    }}
                    current={{
                      created_at: currentTestRun.created_at,
                      passRate: currentPassRate,
                      usage: currentUsage,
                      experiment: experimentLink(currentTestRun),
                    }}
                    note={
                      metric
                        ? `${metric.name}: ${noiseSentence(metric)}`
                        : undefined
                    }
                  />
                )}
              </Box>
            </>
          )}
        </Box>
      )}

      <TrialsDrawer
        open={detailsOpen}
        test={selectedTest}
        prompt={selectedTest ? promptOf(selectedTest.current) : ''}
        isMultiTurn={isMultiTurn}
        project={project}
        projectName={projectName}
        onClose={() => setDetailsOpen(false)}
      />
    </PageLayout>
  );
}
