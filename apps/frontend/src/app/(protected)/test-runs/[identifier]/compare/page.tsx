import { RUN_STATUS_LABEL } from '@/constants/test-runs';
import { askedPrompt } from '@/utils/asked-prompt';
import { entityErrorView } from '@/utils/entity-error-view';
import { createServerApiFactory } from '@/utils/api-client/server-factory';
import { requireSession } from '@/utils/require-session';
import { TestResultDetail } from '@/utils/api-client/interfaces/test-results';
import ComparePageClient from './ComparePageClient';
import DocumentTitle from '@/components/common/DocumentTitle';
import { detailPageTitle } from '@/utils/document-title';

export default async function TestRunComparePage({
  params,
  searchParams,
}: {
  params: Promise<{ identifier: string }>;
  searchParams: Promise<{ [key: string]: string | string[] | undefined }>;
}) {
  const { identifier } = await params;
  const resolvedSearchParams = await searchParams;
  const baselineParam = resolvedSearchParams?.baseline;
  const initialBaselineId =
    typeof baselineParam === 'string' ? baselineParam : undefined;

  await requireSession();

  const apiFactory = await createServerApiFactory();
  const testRunsClient = apiFactory.getTestRunsClient();
  const testResultsClient = apiFactory.getTestResultsClient();

  let testRun;
  try {
    testRun = await testRunsClient.getTestRun(identifier);
  } catch (error) {
    const errorView = entityErrorView(error);
    if (errorView) return errorView;
    throw error;
  }

  let testResults: TestResultDetail[] = [];
  let skip = 0;
  const batchSize = 100;
  let hasMore = true;

  while (hasMore) {
    const testResultsResponse = await testResultsClient.getTestResults({
      filter: `test_run_id eq '${identifier}'`,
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

  const promptsMap = testResults.reduce(
    (acc, testResult) => {
      const prompt = askedPrompt(testResult);
      if (prompt) {
        acc[prompt.id] = {
          id: prompt.id,
          content: prompt.content,
          expected_response: prompt.expected_response,
        };
      }
      return acc;
    },
    {} as Record<
      string,
      {
        id: string;
        content: string;
        expected_response?: string;
      }
    >
  );

  const testSetId = testRun.test_configuration?.test_set?.id;
  let runBeforeId: string | undefined;
  let availableTestRuns: Array<{
    id: string;
    name?: string;
    created_at: string;
    pass_rate?: number;
    experiment_id?: string;
    parameter_version?: string;
    experiment_name?: string;
  }> = [];

  if (testSetId) {
    try {
      const runsWhere = (limit: number, filter: string) =>
        testRunsClient.getTestRuns({
          limit,
          skip: 0,
          sort_by: 'created_at',
          sort_order: 'desc',
          filter: `test_configuration/test_set/id eq '${testSetId}'${filter}`,
        });
      const [response, before] = await Promise.all([
        runsWhere(50, ''),
        runsWhere(
          1,
          ` and status/name eq '${RUN_STATUS_LABEL.completed}' and created_at lt ${testRun.created_at}`
        ).catch(() => null),
      ]);
      const runs = response.data.filter(run => run.id !== identifier);
      const runBefore = before?.data[0];
      runBeforeId = runBefore?.id;
      if (runBefore && !runs.some(run => run.id === runBefore.id)) {
        runs.push(runBefore);
      }
      // A link can name a baseline older than the listed runs.
      if (
        initialBaselineId &&
        initialBaselineId !== identifier &&
        !runs.some(run => run.id === initialBaselineId)
      ) {
        const linked = await testRunsClient
          .getTestRun(initialBaselineId)
          .catch(() => null);
        if (linked) runs.push(linked);
      }
      availableTestRuns = runs.map(run => ({
        id: run.id,
        name: run.name,
        created_at:
          (typeof run.attributes?.started_at === 'string'
            ? run.attributes.started_at
            : null) ||
          (typeof run.created_at === 'string' ? run.created_at : '') ||
          '',
        experiment_id: run.experiment_id ?? undefined,
        parameter_version:
          typeof run.attributes?.parameter_version === 'string'
            ? (run.attributes.parameter_version as string)
            : undefined,
        experiment_name:
          typeof run.attributes?.parameter_experiment_name === 'string'
            ? (run.attributes.parameter_experiment_name as string)
            : undefined,
      }));
    } catch {
      availableTestRuns = [];
    }
  }

  return (
    <>
      <DocumentTitle
        title={
          testRun.name?.trim()
            ? detailPageTitle(`Compare ${testRun.name.trim()}`, 'Test Runs')
            : 'Compare Test Runs'
        }
      />
      <ComparePageClient
        currentTestRun={{
          id: testRun.id,
          name: testRun.name,
          permitted_actions: testRun.permitted_actions,
          created_at:
            (typeof testRun.attributes?.started_at === 'string'
              ? testRun.attributes.started_at
              : null) ||
            testRun.created_at ||
            '',
          experiment_id: testRun.experiment_id ?? undefined,
          parameter_version:
            typeof testRun.attributes?.parameter_version === 'string'
              ? (testRun.attributes.parameter_version as string)
              : undefined,
          experiment_name:
            typeof testRun.attributes?.parameter_experiment_name === 'string'
              ? (testRun.attributes.parameter_experiment_name as string)
              : undefined,
        }}
        currentTestResults={testResults}
        availableTestRuns={availableTestRuns}
        prompts={promptsMap}
        initialBaselineId={initialBaselineId}
        runBeforeId={runBeforeId}
        testSetType={
          testRun.test_configuration?.test_set?.test_set_type?.type_value
        }
        project={testRun.test_configuration?.endpoint?.project}
        projectName={testRun.test_configuration?.endpoint?.project?.name}
      />
    </>
  );
}
