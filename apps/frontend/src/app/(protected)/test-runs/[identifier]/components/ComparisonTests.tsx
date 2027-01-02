'use client';

import React, { useMemo, useState } from 'react';
import {
  Box,
  Button,
  Collapse,
  List,
  ListItem,
  ListItemButton,
  Paper,
  Typography,
  useMediaQuery,
  useTheme,
} from '@mui/material';
import ExpandLessIcon from '@mui/icons-material/ExpandLess';
import ExpandMoreIcon from '@mui/icons-material/ExpandMore';
import { SearchPill } from '@/components/common/SearchPill';
import StatusChip from '@/components/common/StatusChip';
import { applicableMetrics } from '@/constants/outcomes';
import { trialsLabel } from '@/constants/test-runs';
import { BORDER_RADIUS } from '@/styles/theme';
import type { TestResultDetail } from '@/utils/api-client/interfaces/test-results';
import {
  getEffectiveTestResultStatus,
  getTestResultLabel,
} from '@/utils/test-result-status';
import {
  unequalTrials,
  type ComparisonTest,
  type RunsOfTest,
  type TestChange,
} from './comparison-tests';

const count = (n: number, rest: string) =>
  `${n} ${n === 1 ? 'test' : 'tests'} ${rest}`;

const GROUPS: {
  change: TestChange | undefined;
  title: (n: number) => string;
  /** Folded at first, unless there is nothing else to show. */
  folded: boolean;
}[] = [
  {
    change: 'regressed',
    title: n => count(n, n === 1 ? 'now fails' : 'now fail'),
    folded: false,
  },
  {
    change: 'improved',
    title: n => count(n, n === 1 ? 'now passes' : 'now pass'),
    folded: false,
  },
  {
    change: 'unclear',
    title: n => count(n, 'without a result to compare'),
    folded: false,
  },
  {
    change: 'unchanged',
    title: n => count(n, 'without a change'),
    folded: true,
  },
  {
    change: undefined,
    title: n => count(n, 'not in the baseline'),
    folded: true,
  },
];

/** "2 of 3", or "Error" when nothing passed or failed. */
const outcomeOf = (runs?: RunsOfTest, result?: TestResultDetail) => {
  if (!runs || !result) return '—';
  return runs.total
    ? `${runs.passed} of ${runs.total}`
    : getTestResultLabel(result);
};

const countsOf = ({ passed, total, other }: RunsOfTest) =>
  [
    total > 0 && `${passed} of ${total} passed`,
    other > 0 && `${other} without pass or fail`,
  ]
    .filter(Boolean)
    .join(', ');

const CHANGE_COLOR: Record<TestChange, string> = {
  regressed: 'error.main',
  improved: 'success.main',
  unchanged: 'text.primary',
  unclear: 'text.primary',
};

function Side({
  name,
  result,
  runs,
  replyOf,
}: {
  name: string;
  result?: TestResultDetail;
  runs?: RunsOfTest;
  replyOf: (result: TestResultDetail) => string;
}) {
  const reasons = Object.entries(
    applicableMetrics(result?.test_metrics?.metrics)
  ).filter(([, metric]) => !metric.is_successful && metric.reason);
  return (
    <Box>
      <Box
        sx={{
          display: 'flex',
          flexWrap: 'wrap',
          alignItems: 'center',
          columnGap: 1,
          mb: 0.5,
        }}
      >
        <Typography variant="subtitle2" component="h3">
          {name}
        </Typography>
        {result && (
          <StatusChip
            status={getEffectiveTestResultStatus(result)}
            label={getTestResultLabel(result)}
            size="small"
            variant="filled"
          />
        )}
        <Typography variant="body2" color="text.secondary">
          {runs ? countsOf(runs) : 'Not played'}
        </Typography>
      </Box>
      {result && <Typography variant="body1">{replyOf(result)}</Typography>}
      {reasons.map(([metric, { reason }]) => (
        <Typography
          key={metric}
          variant="body2"
          color="text.secondary"
          sx={{ mt: 0.5 }}
        >
          {metric} failed: {reason}
        </Typography>
      ))}
    </Box>
  );
}

interface ComparisonTestsProps {
  /** What got worse first. */
  tests: ComparisonTest[];
  promptOf: (result: TestResultDetail) => string;
  replyOf: (result: TestResultDetail) => string;
  onOpenDetails: (test: ComparisonTest) => void;
}

/** The compared tests by what changed, with both replies of the chosen one beside them. */
export default function ComparisonTests({
  tests,
  promptOf,
  replyOf,
  onOpenDetails,
}: ComparisonTestsProps) {
  const theme = useTheme();
  const narrow = useMediaQuery(theme.breakpoints.down('md'));
  const listId = React.useId();
  const [search, setSearch] = useState('');
  const [chosenId, setChosenId] = useState<string>();
  const [toggled, setToggled] = useState<Record<string, boolean>>({});

  const found = useMemo(() => {
    const query = search.trim().toLowerCase();
    if (!query) return tests;
    return tests.filter(({ current }) =>
      [promptOf(current), replyOf(current)].some(text =>
        text.toLowerCase().includes(query)
      )
    );
  }, [tests, search, promptOf, replyOf]);

  const groups = GROUPS.map(group => ({
    ...group,
    tests: found.filter(test => test.change === group.change),
  })).filter(group => group.tests.length > 0);
  const nothingChanged = groups.every(group => group.folded);
  const trials = unequalTrials(tests);
  const chosen = found.find(test => test.id === chosenId) ?? found[0];

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
      <SearchPill
        value={search}
        onChange={text => {
          setSearch(text);
          setToggled({});
        }}
        placeholder="Search tests..."
        width={288}
      />
      {trials && (
        <Typography variant="body2" color="text.secondary">
          {`The baseline had ${trialsLabel(trials.baseline)} per test, this run ${trials.current}. More trials find more failures.`}
        </Typography>
      )}
      {groups.length === 0 && (
        <Typography variant="body2" color="text.secondary">
          No tests found.
        </Typography>
      )}
      <Box
        sx={{
          display: 'grid',
          gridTemplateColumns: {
            xs: 'minmax(0, 1fr)',
            md: 'minmax(0, 2fr) minmax(0, 3fr)',
          },
          gap: 3,
          alignItems: 'start',
        }}
      >
        <Box
          sx={{ display: 'flex', flexDirection: 'column', gap: 2, minWidth: 0 }}
        >
          {groups.map(({ change, title, folded, tests: inGroup }) => {
            const key = change ?? 'new';
            const open =
              toggled[key] ??
              (search.trim() !== '' || !folded || nothingChanged);
            return (
              <Paper
                key={key}
                variant="outlined"
                sx={{ borderRadius: BORDER_RADIUS.md, overflow: 'hidden' }}
              >
                <Button
                  fullWidth
                  color="inherit"
                  aria-expanded={open}
                  aria-controls={`${listId}-${key}`}
                  onClick={() => setToggled(now => ({ ...now, [key]: !open }))}
                  endIcon={open ? <ExpandLessIcon /> : <ExpandMoreIcon />}
                  sx={{ justifyContent: 'space-between', px: 2, py: 1.5 }}
                >
                  {title(inGroup.length)}
                </Button>
                <Collapse in={open} id={`${listId}-${key}`} unmountOnExit>
                  <List disablePadding>
                    {inGroup.map(test => {
                      const isChosen = !narrow && test.id === chosen?.id;
                      return (
                        <ListItem key={test.id} disablePadding>
                          <ListItemButton
                            selected={isChosen}
                            aria-current={isChosen || undefined}
                            onClick={() =>
                              narrow
                                ? onOpenDetails(test)
                                : setChosenId(test.id)
                            }
                            sx={{
                              gap: 2,
                              borderTop: 1,
                              borderColor: 'divider',
                            }}
                          >
                            <Typography
                              variant="body2"
                              noWrap
                              title={promptOf(test.current)}
                              sx={{ flex: 1, minWidth: 0 }}
                            >
                              {promptOf(test.current)}
                            </Typography>
                            <Typography
                              variant="body2"
                              color="text.secondary"
                              noWrap
                              sx={{ flexShrink: 0 }}
                            >
                              {outcomeOf(test.baselineRuns, test.baseline)} →{' '}
                              <Box
                                component="span"
                                sx={{
                                  color: change && CHANGE_COLOR[change],
                                }}
                              >
                                {outcomeOf(test.currentRuns, test.current)}
                              </Box>
                            </Typography>
                          </ListItemButton>
                        </ListItem>
                      );
                    })}
                  </List>
                </Collapse>
              </Paper>
            );
          })}
        </Box>
        {chosen && !narrow && (
          <Paper
            component="section"
            aria-label="Chosen test"
            // It scrolls by itself, so the keyboard has to reach it.
            tabIndex={0}
            variant="outlined"
            sx={{
              p: 2.5,
              borderRadius: BORDER_RADIUS.md,
              display: 'flex',
              flexDirection: 'column',
              gap: 2,
              position: 'sticky',
              top: theme.spacing(2),
              maxHeight: `calc(100vh - ${theme.spacing(4)})`,
              overflow: 'auto',
              overflowWrap: 'anywhere',
            }}
          >
            <Typography variant="subtitle1" component="h2">
              {promptOf(chosen.current)}
            </Typography>
            <Side
              name="Baseline"
              result={chosen.baseline}
              runs={chosen.baselineRuns}
              replyOf={replyOf}
            />
            <Side
              name="Current"
              result={chosen.current}
              runs={chosen.currentRuns}
              replyOf={replyOf}
            />
            <Button
              size="small"
              variant="outlined"
              onClick={() => onOpenDetails(chosen)}
              sx={{ alignSelf: 'flex-start' }}
            >
              Open details
            </Button>
          </Paper>
        )}
      </Box>
    </Box>
  );
}
