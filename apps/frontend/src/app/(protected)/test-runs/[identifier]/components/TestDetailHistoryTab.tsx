'use client';

import React, { useMemo } from 'react';
import {
  Box,
  Card,
  CardContent,
  Typography,
  CircularProgress,
  Alert,
} from '@mui/material';
import { TestResultDetail } from '@/utils/api-client/interfaces/test-results';
import TestExecutionHistoryTable from '@/components/tests/TestExecutionHistoryTable';
import { useTestExecutionHistory } from '@/components/tests/useTestExecutionHistory';
import { BORDER_RADIUS } from '@/styles/theme-constants';
import { passRate, getReviewBand } from '@/constants/outcomes';

interface TestDetailHistoryTabProps {
  test: TestResultDetail;
  testRunId: string;
}

type StatColor = 'primary' | 'success' | 'error';

export default function TestDetailHistoryTab({
  test,
  testRunId,
}: TestDetailHistoryTabProps) {
  const { rows, loading, error } = useTestExecutionHistory({
    testId: test.test_id,
  });

  const stats = useMemo(() => {
    const passedCount = rows.filter(h => h.status === 'Pass').length;
    const failedCount = rows.filter(h => h.status === 'Fail').length;
    // Rate is over executions that actually resolved -- an errored run is
    // excluded rather than silently counted as a failure.
    const rate = passRate(passedCount, failedCount);

    return [
      {
        label: 'Total Executions',
        value: rows.length,
        color: 'primary' as StatColor,
      },
      {
        label: 'Pass Rate',
        value: rate === null ? '—' : `${rate.toFixed(1)}%`,
        color: (rate === null
          ? 'primary'
          : getReviewBand(rate).colorKey) as StatColor,
      },
      {
        label: 'Passed',
        value: passedCount,
        color: 'success' as StatColor,
      },
      {
        label: 'Failed',
        value: rows.filter(h => !h.passed).length,
        color: 'error' as StatColor,
      },
    ];
  }, [rows]);

  if (loading) {
    return (
      <Box
        sx={{
          display: 'flex',
          justifyContent: 'center',
          alignItems: 'center',
          p: 4,
        }}
      >
        <CircularProgress />
      </Box>
    );
  }

  if (error) {
    return (
      <Box sx={{ p: 3 }}>
        <Alert severity="error">{error}</Alert>
      </Box>
    );
  }

  return (
    <Box sx={{ p: 3 }}>
      {rows.length > 0 && (
        <Box sx={{ display: 'flex', gap: 3, mb: 3 }}>
          {stats.map(stat => (
            <Card
              key={stat.label}
              elevation={0}
              sx={{
                flex: 1,
                borderRadius: BORDER_RADIUS.sm,
                boxShadow: 'none',
                border: theme => `1px solid ${theme.palette.greyscale.border}`,
                // `&&` beats the drawer theme rule that paints every Paper
                // inside a drawer the drawer's own colour.
                '&&': {
                  bgcolor: theme =>
                    theme.palette.mode === 'light'
                      ? theme.palette.grey[100]
                      : theme.palette.greyscale.surface2,
                },
              }}
            >
              <CardContent
                sx={{
                  p: 3,
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 1,
                  '&:last-child': { pb: 3 },
                }}
              >
                {/* Same label and value sizes as the run summary's KPI cards. */}
                <Typography
                  variant="body2"
                  color="text.secondary"
                  fontWeight={500}
                >
                  {stat.label}
                </Typography>
                <Typography
                  variant="h4"
                  sx={{
                    fontWeight: 600,
                    color:
                      stat.color === 'success'
                        ? 'success.main'
                        : stat.color === 'error'
                          ? 'error.main'
                          : 'text.primary',
                  }}
                >
                  {stat.value}
                </Typography>
              </CardContent>
            </Card>
          ))}
        </Box>
      )}

      {rows.length === 0 ? (
        <Box sx={{ py: 3, textAlign: 'center' }}>
          <Typography variant="body2" color="text.secondary">
            No historical data available for this test
          </Typography>
        </Box>
      ) : (
        <TestExecutionHistoryTable rows={rows} highlightTestRunId={testRunId} />
      )}
    </Box>
  );
}
