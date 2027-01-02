'use client';

import React, { useCallback, useEffect, useState } from 'react';
import { useSearchParams } from 'next/navigation';
import { Typography } from '@mui/material';
import { PageLayout } from '@/components/layout/PageLayout';
import ComparisonView from '../components/ComparisonView';
import { comparisonCrumbs } from '../components/ComparisonTitle';
import { TestResultDetail } from '@/utils/api-client/interfaces/test-results';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import { useNotifications } from '@/components/common/NotificationContext';

interface ComparePageClientProps {
  currentTestRun: {
    permitted_actions?: string[];
    id: string;
    name?: string;
    created_at: string;
    experiment_id?: string;
    parameter_version?: string;
    experiment_name?: string;
  };
  currentTestResults: TestResultDetail[];
  availableTestRuns: Array<{
    id: string;
    name?: string;
    created_at: string;
    pass_rate?: number;
    experiment_id?: string;
    parameter_version?: string;
    experiment_name?: string;
  }>;
  prompts: Record<string, { content: string; name?: string }>;
  initialBaselineId?: string;
  /** The newest completed run of the test set before this one, one of `availableTestRuns`. */
  runBeforeId?: string;
  testSetType?: string;
  project?: { icon?: string; useCase?: string; name?: string };
  projectName?: string;
}

export default function ComparePageClient({
  currentTestRun,
  currentTestResults,
  availableTestRuns,
  prompts,
  initialBaselineId,
  runBeforeId,
  testSetType,
  project,
  projectName,
}: ComparePageClientProps) {
  const notifications = useNotifications();
  // The view has its own baseline picker, so a page without one opens with the run before.
  // The address knows better than the server's props after the browser's Back.
  const address = useSearchParams();
  const [linkedBaselineId] = useState(
    address.get('baseline') || initialBaselineId
  );
  const selectedBaselineId = availableTestRuns.some(
    r => r.id === linkedBaselineId
  )
    ? linkedBaselineId
    : (runBeforeId ?? availableTestRuns[0]?.id);

  const baselineMissing =
    linkedBaselineId !== undefined && linkedBaselineId !== selectedBaselineId;
  useEffect(() => {
    if (baselineMissing && selectedBaselineId) {
      notifications.show(
        'The linked baseline is not available. Comparing with another run.',
        { severity: 'warning' }
      );
    }
  }, [baselineMissing, selectedBaselineId, notifications]);

  const handleLoadBaseline = useCallback(
    async (baselineTestRunId: string): Promise<TestResultDetail[]> => {
      const testResultsClient = new ApiClientFactory().getTestResultsClient();
      let testResults: TestResultDetail[] = [];
      let skip = 0;
      const batchSize = 100;
      let hasMore = true;

      while (hasMore) {
        const testResultsResponse = await testResultsClient.getTestResults({
          filter: `test_run_id eq '${baselineTestRunId}'`,
          limit: batchSize,
          skip,
          sort_by: 'created_at',
          sort_order: 'desc',
        });
        testResults = [...testResults, ...testResultsResponse.data];
        const totalCount = testResultsResponse.pagination?.totalCount || 0;
        hasMore = testResults.length < totalCount;
        skip += batchSize;
        if (skip > 10000) break;
      }
      return testResults;
    },
    []
  );

  // The "Compare" action is disabled without another run, but a link can still lead here.
  if (!selectedBaselineId) {
    return (
      <PageLayout
        title="Comparison"
        breadcrumbs={comparisonCrumbs(currentTestRun)}
      >
        <Typography color="text.secondary">
          No other test runs are available for comparison on this test set.
        </Typography>
      </PageLayout>
    );
  }

  return (
    <ComparisonView
      currentTestRun={currentTestRun}
      currentTestResults={currentTestResults}
      availableTestRuns={availableTestRuns}
      initialBaselineId={selectedBaselineId}
      onLoadBaseline={handleLoadBaseline}
      prompts={prompts}
      testSetType={testSetType}
      project={project}
      projectName={projectName}
    />
  );
}
