'use client';

import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import {
  Box,
  Button,
  Typography,
  IconButton,
  Select,
  MenuItem,
  FormControl,
  InputLabel,
  Dialog,
  DialogContent,
  Collapse,
  LinearProgress,
  Chip,
  Grid,
  Paper,
  useTheme,
} from '@mui/material';
import CloseIcon from '@mui/icons-material/Close';
import CheckCircleIcon from '@mui/icons-material/CheckCircle';
import CancelIcon from '@mui/icons-material/Cancel';
import RemoveCircleOutlineIcon from '@mui/icons-material/RemoveCircleOutline';
import TrendingUpIcon from '@mui/icons-material/TrendingUp';
import TrendingDownIcon from '@mui/icons-material/TrendingDown';
import KeyboardArrowUpIcon from '@mui/icons-material/KeyboardArrowUp';
import OpenInNewIcon from '@mui/icons-material/OpenInNew';
import Link from 'next/link';
import {
  TestResultDetail,
  MetricResult,
} from '@/utils/api-client/interfaces/test-results';
import { experimentHref } from '@/utils/experiment-links';
import { useAnnounce } from '@/components/common/LiveAnnouncer';
import { testRunComparisonKeys } from '@/constants/query-keys';
import { can } from '@/components/common/Can';
import { Capability } from '@/constants/capabilities';
import type { WithPermittedActions } from '@/types/affordances';
import { MetricStatusChip } from '@/components/common/StatusChip';
import ConversationHistory from '@/components/common/ConversationHistory';
import { PageLayout } from '@/components/layout/PageLayout';
import { DetailTabNav } from '@/components/common/DetailTabNav';
import { BiotechIcon } from '@/components/icons';
import { shortVersion } from '@/utils/api-client/interfaces/parameters';
import { formatDate } from '@/utils/date';
import {
  BORDER_RADIUS,
  BACKDROP_COLORS,
  ELEVATION,
  rem,
} from '@/styles/theme-constants';
import { getEffectiveTestResultStatus } from '@/utils/test-result-status';
import { applicableMetrics, resultsPassRate } from '@/constants/outcomes';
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
import {
  buildComparisonTests,
  countChanges,
  exampleOf,
  type ComparisonTest,
} from './comparison-tests';
import { getPromptContent } from './test-run-results-grid-utils';
import { useTestRunUsage } from '../hooks/useTestRunUsage';
import { useRunComparison } from '../hooks/useRunComparison';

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

/** Passed and total metrics, leaving out the not applicable ones, as the result drawer does. */
export function metricCounts(metrics?: Record<string, MetricResult> | null): {
  passed: number;
  total: number;
} {
  const applicable = Object.values(applicableMetrics(metrics));
  return {
    passed: applicable.filter(m => m.is_successful).length,
    total: applicable.length,
  };
}

// Individual metric result row matching Figma "Testrun Comparison" component
export function MetricRow({
  metricName,
  result,
}: {
  metricName: string;
  result?: MetricResult;
}) {
  const isPassed = result?.is_successful ?? false;
  const notApplicable = result?.not_applicable === true;
  return (
    <Paper
      variant="outlined"
      sx={{ borderRadius: '4px', pt: '30px', pb: '20px', px: '30px' }}
    >
      <Box sx={{ display: 'flex', alignItems: 'flex-start', gap: '10px' }}>
        {notApplicable ? (
          <RemoveCircleOutlineIcon
            aria-label="Not applicable"
            sx={{
              color: 'text.disabled',
              fontSize: rem(24),
              flexShrink: 0,
              mt: '2px',
            }}
          />
        ) : isPassed ? (
          <CheckCircleIcon
            sx={{
              color: 'success.main',
              fontSize: rem(24),
              flexShrink: 0,
              mt: '2px',
            }}
          />
        ) : (
          <CancelIcon
            sx={{
              color: 'error.main',
              fontSize: rem(24),
              flexShrink: 0,
              mt: '2px',
            }}
          />
        )}
        <Box sx={{ flex: 1 }}>
          <Typography
            sx={{ fontWeight: 700, fontSize: rem(16), lineHeight: rem(24) }}
          >
            {metricName}
          </Typography>
          {notApplicable && (
            <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>
              Not applicable{result?.reason ? `: ${result.reason}` : ''}
            </Typography>
          )}
          {result != null && result.score != null && (
            <Box sx={{ mt: 1 }}>
              <Box
                sx={{
                  display: 'flex',
                  justifyContent: 'space-between',
                  mb: 0.5,
                }}
              >
                <Typography sx={{ fontSize: rem(14), lineHeight: rem(22) }}>
                  Score: {Number(result.score).toFixed(2)}
                </Typography>
                {result.threshold != null && (
                  <Typography
                    sx={{
                      fontSize: rem(14),
                      lineHeight: rem(22),
                      color: 'text.secondary',
                    }}
                  >
                    Threshold: ≥{Number(result.threshold).toFixed(2)}
                  </Typography>
                )}
              </Box>
              <LinearProgress
                aria-label={`${metricName} score`}
                variant="determinate"
                value={Math.min(Number(result.score) * 100, 100)}
                color={isPassed ? 'success' : 'error'}
                sx={{
                  height: 8,
                  borderRadius: BORDER_RADIUS.pill,
                  bgcolor: theme => theme.palette.background.light2,
                }}
              />
              {result.reason && (
                <Typography
                  sx={{
                    mt: 1,
                    fontSize: rem(14),
                    lineHeight: rem(22),
                    color: theme => theme.palette.greyscale.body,
                  }}
                >
                  {result.reason}
                </Typography>
              )}
            </Box>
          )}
        </Box>
      </Box>
    </Paper>
  );
}

// Collapsible requirement section card matching Figma "section 1" component
function RequirementSection({
  requirementName,
  passedCount,
  totalCount,
  children,
}: {
  requirementName: string;
  passedCount: number;
  totalCount: number;
  children: React.ReactNode;
}) {
  const [expanded, setExpanded] = useState(true);
  return (
    <Box
      sx={{
        border: theme => `1px solid ${theme.palette.greyscale.border}`,
        borderRadius: BORDER_RADIUS.md,
        boxShadow: ELEVATION.xs,
        bgcolor: 'background.paper',
        overflow: 'hidden',
      }}
    >
      <Box
        sx={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          px: '30px',
          pt: '30px',
          pb: '30px',
        }}
      >
        <Box sx={{ display: 'flex', alignItems: 'center', gap: '20px' }}>
          <Typography
            sx={{
              fontSize: rem(20),
              fontWeight: 600,
              lineHeight: rem(24),
              color: theme => theme.palette.greyscale.title,
            }}
          >
            {requirementName}
          </Typography>
          <Chip
            label={`${passedCount}/${totalCount}`}
            size="small"
            color={
              totalCount === 0
                ? 'default'
                : passedCount === totalCount
                  ? 'success'
                  : 'error'
            }
          />
        </Box>
        <IconButton
          aria-label={
            expanded
              ? `Collapse ${requirementName}`
              : `Expand ${requirementName}`
          }
          onClick={() => setExpanded(prev => !prev)}
          size="small"
          sx={{
            transform: expanded ? 'rotate(0deg)' : 'rotate(180deg)',
            transition: 'transform 0.2s',
          }}
        >
          <KeyboardArrowUpIcon />
        </IconButton>
      </Box>
      <Collapse in={expanded}>
        <Box
          sx={{
            px: '30px',
            pb: '30px',
            display: 'flex',
            flexDirection: 'column',
            gap: '20px',
          }}
        >
          {children}
        </Box>
      </Collapse>
    </Box>
  );
}

/** Everything that judged one side's test, under the requirement it had in that run. */
export function ResultMetrics({ result }: { result?: TestResultDetail }) {
  const metrics = result?.test_metrics?.metrics ?? {};
  const names = Object.keys(metrics);
  if (names.length === 0) return null;
  const { passed, total } = metricCounts(metrics);
  return (
    <RequirementSection
      requirementName={result?.test?.requirement?.name ?? 'Metrics'}
      passedCount={passed}
      totalCount={total}
    >
      {names.map(name => (
        <MetricRow key={name} metricName={name} result={metrics[name]} />
      ))}
    </RequirementSection>
  );
}

// Response text box for a single run
function RunResponseBox({ response }: { response: string }) {
  return (
    <Paper
      variant="outlined"
      sx={{
        bgcolor: theme => theme.palette.background.light1,
        borderRadius: '4px',
        p: { xs: 2, md: '30px' },
        overflowWrap: 'anywhere',
        borderColor: theme => theme.palette.greyscale.border,
      }}
    >
      <Typography
        sx={{
          fontSize: rem(14),
          lineHeight: rem(22),
          color: theme => theme.palette.greyscale.body,
        }}
      >
        {response}
      </Typography>
    </Paper>
  );
}

/** One run's side of a single-turn test. Three grid items, so both sides' rows line up. */
function SingleTurnSide({
  title,
  result,
}: {
  title: string;
  result?: TestResultDetail;
}) {
  const { passed, total } = metricCounts(result?.test_metrics?.metrics);
  return (
    <>
      <Box sx={{ display: 'flex', gap: '10px', alignItems: 'center' }}>
        <Typography
          component="h3"
          sx={{
            fontSize: rem(23),
            fontWeight: 700,
            lineHeight: rem(27.6),
            color: theme => theme.palette.greyscale.title,
          }}
        >
          {title}
        </Typography>
        {result ? (
          <MetricStatusChip
            status={getEffectiveTestResultStatus(result)}
            passedCount={passed}
            totalCount={total}
            size="small"
            variant="filled"
          />
        ) : (
          <Chip label="No data" size="small" />
        )}
      </Box>
      <Box sx={{ display: 'flex', flexDirection: 'column', gap: '20px' }}>
        <Typography
          component="h4"
          sx={{
            fontWeight: 700,
            fontSize: rem(16),
            lineHeight: rem(24),
            color: theme => theme.palette.greyscale.title,
          }}
        >
          Response
        </Typography>
        <RunResponseBox
          response={result?.test_output?.output || 'No response available'}
        />
      </Box>
      <Box>
        <ResultMetrics result={result} />
      </Box>
    </>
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
  const theme = useTheme();
  const [selectedBaselineId, setSelectedBaselineId] = useState<string>(
    initialBaselineId || availableTestRuns[0]?.id || ''
  );
  const [selectedTest, setSelectedTest] = useState<ComparisonTest | null>(null);
  const [chosenTab, setChosenTab] = useState<string>();
  const tabsId = React.useId();
  const detailsTitleId = React.useId();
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
    return resultsPassRate(baselineTestResults ?? []);
  }, [baselineTestResults]);

  // One entry per test, its repeats on each side counted together.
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
    return resultsPassRate(currentTestResults);
  }, [currentTestResults]);

  const showExample = (resultId: string) =>
    setSelectedTest(
      exampleOf(
        resultId,
        allComparisonTests,
        currentTestResults,
        baselineTestResults ?? []
      ) ?? null
    );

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
                    onOpenDetails={setSelectedTest}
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

      {/* Detailed Comparison Dialog */}
      <Dialog
        open={selectedTest !== null}
        onClose={() => setSelectedTest(null)}
        aria-labelledby={detailsTitleId}
        maxWidth="xl"
        fullWidth
        PaperProps={{
          sx: {
            borderRadius: BORDER_RADIUS.lg,
            maxHeight: '90vh',
            overflow: 'hidden',
            display: 'flex',
            flexDirection: 'column',
          },
        }}
        slotProps={{
          backdrop: {
            sx: { backgroundColor: BACKDROP_COLORS.create },
          },
        }}
      >
        {/* Custom header: close icon + test title */}
        <Box
          sx={{
            position: 'relative',
            px: { xs: 2, md: '37px' },
            pt: '30px',
            pb: 0,
            flexShrink: 0,
          }}
        >
          <IconButton
            aria-label="Close"
            onClick={() => setSelectedTest(null)}
            size="small"
            sx={{ position: 'absolute', top: 16, right: 16 }}
          >
            <CloseIcon />
          </IconButton>
          <Typography
            id={detailsTitleId}
            component="h2"
            sx={{
              fontSize: rem(20),
              lineHeight: rem(24),
              pr: '48px',
              color: theme.palette.greyscale.title,
            }}
          >
            {selectedTest && promptOf(selectedTest.current)}
          </Typography>
        </Box>

        <DialogContent
          sx={{
            px: { xs: 2, md: '37px' },
            pt: { xs: 3, md: '40px' },
            pb: '30px',
            overflow: 'auto',
            flex: 1,
          }}
        >
          {selectedTest && (
            <Box>
              {isMultiTurn ? (
                /* Multi-turn: side-by-side ConversationHistory */
                <Grid
                  container
                  spacing={0}
                  sx={{ height: 'calc(90vh - 200px)' }}
                >
                  {/* Baseline Conversation Column */}
                  <Grid
                    sx={{
                      borderRight: { md: 1 },
                      borderColor: 'divider',
                    }}
                    size={{ xs: 12, md: 6 }}
                  >
                    <Box
                      sx={{
                        height: '100%',
                        overflow: 'auto',
                        display: 'flex',
                        flexDirection: 'column',
                      }}
                    >
                      <Box
                        sx={{
                          p: 2,
                          borderBottom: 1,
                          borderColor: 'divider',
                          bgcolor: theme.palette.background.default,
                          display: 'flex',
                          alignItems: 'center',
                          gap: 1,
                          flexWrap: 'wrap',
                        }}
                      >
                        <Typography
                          variant="overline"
                          color="text.secondary"
                          sx={{ fontWeight: 600 }}
                        >
                          Baseline Run
                        </Typography>
                        {selectedTest.baseline ? (
                          <MetricStatusChip
                            status={getEffectiveTestResultStatus(
                              selectedTest.baseline
                            )}
                            passedCount={
                              metricCounts(
                                selectedTest.baseline.test_metrics?.metrics
                              ).passed
                            }
                            totalCount={
                              metricCounts(
                                selectedTest.baseline.test_metrics?.metrics
                              ).total
                            }
                            size="small"
                            variant="filled"
                          />
                        ) : (
                          <Chip label="No data" size="small" color="default" />
                        )}
                        <ExperimentRunLink
                          experimentId={baselineRun?.experiment_id}
                          parameterVersion={baselineRun?.parameter_version}
                          experimentName={baselineRun?.experiment_name}
                        />
                      </Box>
                      {selectedTest.baseline?.test_output
                        ?.conversation_summary ? (
                        <Box sx={{ flex: 1, overflow: 'auto', p: 2 }}>
                          <ConversationHistory
                            conversationSummary={
                              selectedTest.baseline.test_output
                                .conversation_summary
                            }
                            goalEvaluation={
                              selectedTest.baseline.test_output.goal_evaluation
                            }
                            metrics={
                              selectedTest.baseline.test_metrics?.metrics
                            }
                            project={project}
                            projectName={projectName}
                            hasExistingAnnotation={
                              !!selectedTest.baseline.last_annotation
                            }
                            annotationMatchesAutomated={
                              selectedTest.baseline.matches_annotation === true
                            }
                            maxHeight="100%"
                          />
                        </Box>
                      ) : (
                        <Box
                          sx={{
                            flex: 1,
                            display: 'flex',
                            alignItems: 'center',
                            justifyContent: 'center',
                            p: 3,
                          }}
                        >
                          <Typography variant="body2" color="text.secondary">
                            No conversation data available
                          </Typography>
                        </Box>
                      )}
                    </Box>
                  </Grid>
                  {/* Current Conversation Column */}
                  <Grid size={{ xs: 12, md: 6 }}>
                    <Box
                      sx={{
                        height: '100%',
                        overflow: 'auto',
                        display: 'flex',
                        flexDirection: 'column',
                      }}
                    >
                      <Box
                        sx={{
                          p: 2,
                          borderBottom: 1,
                          borderColor: 'divider',
                          bgcolor: theme.palette.background.default,
                          display: 'flex',
                          alignItems: 'center',
                          gap: 1,
                          flexWrap: 'wrap',
                        }}
                      >
                        <Typography
                          variant="overline"
                          color="text.secondary"
                          sx={{ fontWeight: 600 }}
                        >
                          Current Run
                        </Typography>
                        <MetricStatusChip
                          status={getEffectiveTestResultStatus(
                            selectedTest.current
                          )}
                          passedCount={
                            metricCounts(
                              selectedTest.current.test_metrics?.metrics
                            ).passed
                          }
                          totalCount={
                            metricCounts(
                              selectedTest.current.test_metrics?.metrics
                            ).total
                          }
                          size="small"
                          variant="filled"
                        />
                        {selectedTest.change === 'improved' && (
                          <TrendingUpIcon
                            fontSize="small"
                            sx={{ color: theme.palette.success.main }}
                          />
                        )}
                        {selectedTest.change === 'regressed' && (
                          <TrendingDownIcon
                            fontSize="small"
                            sx={{ color: theme.palette.error.main }}
                          />
                        )}
                        <ExperimentRunLink
                          experimentId={currentTestRun.experiment_id}
                          parameterVersion={currentTestRun.parameter_version}
                          experimentName={currentTestRun.experiment_name}
                        />
                      </Box>
                      {selectedTest.current.test_output
                        ?.conversation_summary ? (
                        <Box sx={{ flex: 1, overflow: 'auto', p: 2 }}>
                          <ConversationHistory
                            conversationSummary={
                              selectedTest.current.test_output
                                .conversation_summary
                            }
                            goalEvaluation={
                              selectedTest.current.test_output.goal_evaluation
                            }
                            metrics={selectedTest.current.test_metrics?.metrics}
                            project={project}
                            projectName={projectName}
                            hasExistingAnnotation={
                              !!selectedTest.current.last_annotation
                            }
                            annotationMatchesAutomated={
                              selectedTest.current.matches_annotation === true
                            }
                            maxHeight="100%"
                          />
                        </Box>
                      ) : (
                        <Box
                          sx={{
                            flex: 1,
                            display: 'flex',
                            alignItems: 'center',
                            justifyContent: 'center',
                            p: 3,
                          }}
                        >
                          <Typography variant="body2" color="text.secondary">
                            No conversation data available
                          </Typography>
                        </Box>
                      )}
                    </Box>
                  </Grid>
                </Grid>
              ) : (
                /* Single-turn: two columns with aligned rows, stacked on a narrow screen */
                <Box
                  sx={{
                    display: 'grid',
                    gridTemplateColumns: {
                      xs: 'minmax(0, 1fr)',
                      md: 'repeat(2, minmax(0, 1fr))',
                    },
                    gridTemplateRows: { md: 'repeat(3, auto)' },
                    gridAutoFlow: { xs: 'row', md: 'column' },
                    columnGap: '40px',
                    rowGap: { xs: 2, md: '40px' },
                  }}
                >
                  <SingleTurnSide
                    title="Baseline Run"
                    result={selectedTest.baseline}
                  />
                  <SingleTurnSide
                    title="Current Run"
                    result={selectedTest.current}
                  />
                </Box>
              )}
            </Box>
          )}
        </DialogContent>
      </Dialog>
    </PageLayout>
  );
}
