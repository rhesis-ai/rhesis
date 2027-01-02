'use client';

import React, { useState } from 'react';
import { Box, Link, Tab, Tabs, Typography } from '@mui/material';
import CheckCircleOutlineIcon from '@mui/icons-material/CheckCircleOutline';
import HelpOutlineIcon from '@mui/icons-material/HelpOutline';
import HighlightOffIcon from '@mui/icons-material/HighlightOff';
import RemoveCircleOutlineIcon from '@mui/icons-material/RemoveCircleOutline';
import WarningAmberIcon from '@mui/icons-material/WarningAmber';
import { alpha } from '@mui/material/styles';
import { visuallyHidden } from '@mui/utils';
import BaseDrawer from '@/components/common/BaseDrawer';
import ConversationHistory from '@/components/common/ConversationHistory';
import {
  applicableMetrics,
  STATUS_LABEL,
  type TestResultStatus,
} from '@/constants/outcomes';
import type {
  MetricResult,
  TestResultDetail,
} from '@/utils/api-client/interfaces/test-results';
import { BORDER_RADIUS } from '@/styles/theme';
import { getEndpointFailure } from '@/utils/endpoint-failure';
import {
  getEffectiveTestResultStatus,
  getTestResultLabel,
} from '@/utils/test-result-status';
import type { ComparisonTest } from './comparison-tests';
import { countPassed } from './trials';
import { traceOfResult } from './result-trace';

interface ProjectInfo {
  project?: { icon?: string; useCase?: string; name?: string };
  projectName?: string;
}

const STATUS_ICON: Record<
  TestResultStatus,
  { Icon: typeof HelpOutlineIcon; color: string }
> = {
  Pass: { Icon: CheckCircleOutlineIcon, color: 'success.dark' },
  Fail: { Icon: HighlightOffIcon, color: 'error.main' },
  Error: { Icon: WarningAmberIcon, color: 'warning.dark' },
  Inconclusive: { Icon: HelpOutlineIcon, color: 'text.secondary' },
};

/** The result in its own run, on its trace when it has one. */
const resultHref = (result: TestResultDetail) =>
  `/test-runs/${result.test_run_id}?selectedresult=${result.id}` +
  (traceOfResult(result) ? '&detailTab=traces' : '');

/** "3 trials, 1 passed" */
function playedLine(trials: TestResultDetail[]): string {
  const passed = countPassed(trials);
  const share =
    passed === trials.length ? 'all' : passed === 0 ? 'none' : passed;
  return `${trials.length} trials, ${share} passed`;
}

const statusOfMetric = (metric: MetricResult): TestResultStatus => {
  if (metric.error) return 'Error';
  if (metric.is_successful == null) return 'Inconclusive';
  return metric.is_successful ? 'Pass' : 'Fail';
};

// Neutral about the direction: a metric can also ask for a score below its threshold.
const scoreOf = ({ score, threshold }: MetricResult) => {
  if (score == null) return null;
  if (typeof score !== 'number') return score;
  return threshold == null
    ? score.toFixed(2)
    : `${score.toFixed(2)}, threshold ${Number(threshold).toFixed(2)}`;
};

function MetricLine({ name, metric }: { name: string; metric: MetricResult }) {
  const status = statusOfMetric(metric);
  const { Icon, color } = metric.not_applicable
    ? { Icon: RemoveCircleOutlineIcon, color: 'text.secondary' }
    : STATUS_ICON[status];
  const score = metric.not_applicable ? 'Not applicable' : scoreOf(metric);
  const reason = metric.reason || metric.error;
  return (
    <Box component="li" sx={{ display: 'flex', gap: 1 }}>
      <Icon
        fontSize="small"
        titleAccess={metric.not_applicable ? undefined : STATUS_LABEL[status]}
        sx={{ color }}
      />
      <Box sx={{ minWidth: 0, overflowWrap: 'anywhere' }}>
        <Typography variant="body2">
          <Box component="span" sx={{ fontWeight: 600 }}>
            {name}
          </Box>
          {score != null && (
            <Box component="span" sx={{ color: 'text.secondary', ml: 1 }}>
              {score}
            </Box>
          )}
        </Typography>
        {reason && (
          <Typography variant="body2" color="text.secondary">
            {reason}
          </Typography>
        )}
      </Box>
    </Box>
  );
}

function MetricLines({ metrics }: { metrics: [string, MetricResult][] }) {
  if (metrics.length === 0) return null;
  return (
    <Box
      component="ul"
      sx={{
        listStyle: 'none',
        m: 0,
        mt: 2,
        p: 0,
        display: 'flex',
        flexDirection: 'column',
        gap: 1.5,
      }}
    >
      {metrics.map(([name, metric]) => (
        <MetricLine key={name} name={name} metric={metric} />
      ))}
    </Box>
  );
}

/** What the agent said in one trial, and how each metric judged it. */
function Trial({
  result,
  isMultiTurn,
  project,
  projectName,
}: { result: TestResultDetail; isMultiTurn: boolean } & ProjectInfo) {
  const output = result.test_output;
  const metrics = result.test_metrics?.metrics ?? {};
  const turns = isMultiTurn ? (output?.conversation_summary ?? []) : [];
  if (turns.some(turn => turn.penelope_message || turn.target_response)) {
    return (
      <>
        <ConversationHistory
          density="compact"
          maxHeight="none"
          conversationSummary={turns}
          goalEvaluation={output?.goal_evaluation}
          metrics={metrics}
          requirementName={result.test?.requirement?.name}
          resultStatus={getEffectiveTestResultStatus(result)}
          resultLabel={getTestResultLabel(result)}
          project={project}
          projectName={projectName}
          hasExistingAnnotation={!!result.last_annotation}
          annotationMatchesAutomated={result.matches_annotation === true}
        />
        {/* The conversation ends with the checks, but not with why one failed. */}
        <MetricLines
          metrics={Object.entries(applicableMetrics(metrics)).filter(
            ([, metric]) => !metric.is_successful
          )}
        />
      </>
    );
  }
  return (
    <>
      <Typography
        variant="body1"
        sx={{ overflowWrap: 'anywhere', whiteSpace: 'pre-wrap' }}
      >
        {getEndpointFailure(output)?.summary ||
          (isMultiTurn
            ? 'No conversation data available'
            : output?.output || 'No response available')}
      </Typography>
      <MetricLines metrics={Object.entries(metrics)} />
    </>
  );
}

function Side({
  name,
  trials,
  shown,
  highlighted = false,
  ...rest
}: {
  name: string;
  /** The run that the page is about. */
  highlighted?: boolean;
  trials: TestResultDetail[];
  /** The trial to open with. */
  shown?: TestResultDetail;
  isMultiTurn: boolean;
} & ProjectInfo) {
  const [chosenId, setChosenId] = useState(shown?.id);
  const headingId = React.useId();
  const panelId = `${headingId}-panel`;
  const hasTabs = trials.length > 1;
  const result = trials.find(({ id }) => id === chosenId) ?? shown;
  return (
    <Box
      sx={theme => ({
        minWidth: 0,
        p: 2.5,
        border: 1,
        borderColor: highlighted ? 'transparent' : 'divider',
        borderRadius: BORDER_RADIUS.sm,
        bgcolor: highlighted
          ? alpha(theme.palette.primary.main, 0.08)
          : undefined,
      })}
    >
      <Box sx={{ display: 'flex', alignItems: 'baseline', gap: 1.5 }}>
        <Typography id={headingId} variant="subtitle1" component="h3">
          {name}
        </Typography>
        <Typography variant="body2" color="text.secondary">
          {!result
            ? 'Not played'
            : hasTabs
              ? playedLine(trials)
              : getTestResultLabel(result)}
        </Typography>
        {result && (
          <Link
            href={resultHref(result)}
            target="_blank"
            rel="noopener"
            variant="body2"
            sx={{ ml: 'auto', flexShrink: 0 }}
          >
            {traceOfResult(result) ? 'Open trace' : 'Open result'}
            <Box component="span" sx={visuallyHidden}>
              {' '}
              of the {name.toLowerCase()} run, in a new tab
            </Box>
          </Link>
        )}
      </Box>
      {result && hasTabs && (
        <Tabs
          value={result.id}
          onChange={(_event, next: TestResultDetail['id']) => setChosenId(next)}
          aria-labelledby={headingId}
          variant="scrollable"
          // "auto" adds the arrows late, which pushes the chosen tab out of view.
          scrollButtons={trials.length > 4}
          allowScrollButtonsMobile
          sx={{ borderBottom: 1, borderColor: 'divider' }}
        >
          {trials.map((one, index) => {
            const { Icon, color } =
              STATUS_ICON[getEffectiveTestResultStatus(one)];
            return (
              <Tab
                key={one.id}
                value={one.id}
                id={`${headingId}-${one.id}`}
                aria-controls={panelId}
                label={`Trial ${index + 1}`}
                icon={
                  <Icon
                    fontSize="small"
                    titleAccess={getTestResultLabel(one)}
                    sx={{ color }}
                  />
                }
                iconPosition="start"
                sx={{
                  minHeight: 48,
                  minWidth: 0,
                  px: 1.5,
                  textTransform: 'none',
                }}
              />
            );
          })}
        </Tabs>
      )}
      {result && (
        <Box
          sx={{ mt: 2 }}
          {...(hasTabs && {
            role: 'tabpanel',
            id: panelId,
            'aria-labelledby': `${headingId}-${result.id}`,
          })}
        >
          <Trial result={result} {...rest} />
        </Box>
      )}
    </Box>
  );
}

/** Every trial of one compared test, the current run beside the baseline. */
export default function TrialsDrawer({
  open,
  test,
  prompt,
  onClose,
  ...rest
}: {
  open: boolean;
  /** Stays set while the drawer closes, so that it doesn't slide out empty. */
  test: ComparisonTest | null;
  prompt: string;
  isMultiTurn: boolean;
  onClose: () => void;
} & ProjectInfo) {
  return (
    <BaseDrawer
      open={open}
      onClose={onClose}
      title="Test details"
      width="75%"
      resizable
      closeButtonText="Close"
      keepMounted={false}
    >
      {test && (
        <Box key={`${test.current.id}-${test.baseline?.id}`}>
          <Typography
            variant="body1"
            sx={{ overflowWrap: 'anywhere', whiteSpace: 'pre-wrap', mb: 3 }}
          >
            {prompt}
          </Typography>
          <Box
            sx={{
              display: 'grid',
              gridTemplateColumns: {
                xs: 'minmax(0, 1fr)',
                md: 'repeat(2, minmax(0, 1fr))',
              },
              gap: 2,
              pt: 3,
              borderTop: 1,
              borderColor: 'divider',
            }}
          >
            <Side
              name="Current"
              highlighted
              trials={test.currentResults}
              shown={test.current}
              {...rest}
            />
            <Side
              name="Baseline"
              trials={test.baselineResults}
              shown={test.baseline}
              {...rest}
            />
          </Box>
        </Box>
      )}
    </BaseDrawer>
  );
}
