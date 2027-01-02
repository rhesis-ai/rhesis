import { BaseApiClient, readApiErrorBody } from './base-client';
import { API_ENDPOINTS } from './config';
import {
  TestRun,
  TestRunCreate,
  TestRunUpdate,
  TestRunDetail,
  TestRunBulkDeleteResponse,
  VerdictMatrix,
  RunComparison,
} from './interfaces/test-run';
import { Requirement } from './interfaces/requirement';
import type {
  TestRunBatch,
  TestRunBatchCreate,
  TestRunBatchDetail,
  TestRunBatchListParams,
  TestRunBatchSummary,
} from './interfaces/test-run-batch';
import { PaginatedResponse, PaginationParams } from './interfaces/pagination';
import { joinUrl } from '@/utils/url';
import type { ScheduleTrigger } from '@/constants/test-run-schedules';

type TestRunsQueryParams = Partial<PaginationParams> & {
  test_configuration_id?: string;
  filter?: string;
  has_experiment?: boolean;
  has_annotations?: boolean;
  /** Only runs a schedule started, or only runs a person started. */
  trigger?: ScheduleTrigger;
  /**
   * Top-level fields to return (`$select`); `id` always comes back. The backend
   * also skips computing `stats`, `usage` and `counts` when they aren't listed.
   */
  select?: string[];
  /** One row per batch of runs, carrying `batch`; see `TestRunDetail.batch`. */
  group_batches?: boolean;
  /** Only runs started as part of a batch (true), or on their own (false). */
  in_batch?: boolean;
};

const DEFAULT_PAGINATION: PaginationParams = {
  skip: 0,
  limit: 50,
  sort_by: 'created_at',
  sort_order: 'desc',
};

export class TestRunsClient extends BaseApiClient {
  async getTestRuns(
    params: TestRunsQueryParams = {}
  ): Promise<PaginatedResponse<TestRunDetail>> {
    const {
      test_configuration_id,
      filter,
      has_experiment,
      has_annotations,
      trigger,
      select,
      group_batches,
      in_batch,
      ...paginationParams
    } = params;

    // Build the OData filter
    let finalFilter = filter;
    if (test_configuration_id) {
      const configFilter = `test_configuration/id eq '${test_configuration_id}'`;
      finalFilter = filter ? `(${filter}) and (${configFilter})` : configFilter;
    }

    // Prepare parameters for fetchPaginated
    const fetchParams: PaginationParams & {
      $filter?: string;
      $select?: string;
      has_experiment?: boolean;
      has_annotations?: boolean;
      trigger?: ScheduleTrigger;
      group_batches?: boolean;
      in_batch?: boolean;
    } = {
      ...DEFAULT_PAGINATION,
      ...paginationParams,
    };

    if (finalFilter) {
      fetchParams.$filter = finalFilter;
    }

    if (has_experiment !== undefined) {
      fetchParams.has_experiment = has_experiment;
    }

    if (has_annotations !== undefined) {
      fetchParams.has_annotations = has_annotations;
    }

    if (trigger) {
      fetchParams.trigger = trigger;
    }

    if (group_batches) {
      fetchParams.group_batches = true;
    }

    if (in_batch !== undefined) {
      fetchParams.in_batch = in_batch;
    }

    if (select?.length) {
      fetchParams.$select = select.join(',');
    }

    return this.fetchPaginated<TestRunDetail>(
      API_ENDPOINTS.testRuns,
      fetchParams as PaginationParams & Record<string, unknown>,
      { cache: 'no-store' }
    );
  }

  // For backwards compatibility with components using the separate count endpoint
  /** Start one run per test set and experiment version, checked as a batch first. */
  async startBatch(body: TestRunBatchCreate): Promise<TestRunBatch> {
    return this.fetch<TestRunBatch>(`${API_ENDPOINTS.testRuns}/batches`, {
      method: 'POST',
      body: JSON.stringify(body),
    });
  }

  /** Run a batch again, as a new batch: its test sets, endpoint and settings. */
  async rerunBatch(batchId: string): Promise<TestRunBatch> {
    return this.fetch<TestRunBatch>(
      `${API_ENDPOINTS.testRuns}/batches/${encodeURIComponent(batchId)}/rerun`,
      { method: 'POST' }
    );
  }

  /** Rename a batch: every run of it carries the new name. */
  async renameBatch(
    batchId: string,
    name: string
  ): Promise<TestRunBatchDetail> {
    return this.fetch<TestRunBatchDetail>(
      `${API_ENDPOINTS.testRuns}/batches/${encodeURIComponent(batchId)}`,
      { method: 'PATCH', body: JSON.stringify({ name }) }
    );
  }

  /** A batch of runs with each run's results so far. */
  async getBatch(batchId: string): Promise<TestRunBatchDetail> {
    return this.fetch<TestRunBatchDetail>(
      `${API_ENDPOINTS.testRuns}/batches/${encodeURIComponent(batchId)}`
    );
  }

  /** Batches, newest first. */
  async listBatches(
    params: TestRunBatchListParams = {}
  ): Promise<TestRunBatchSummary[]> {
    const query = new URLSearchParams();
    Object.entries(params).forEach(([key, value]) => {
      if (value === undefined || value === null) return;
      // One entry per id: FastAPI reads a repeated name as a list, and a single
      // comma-joined value as one malformed UUID.
      if (Array.isArray(value)) {
        value.forEach(item => query.append(key, String(item)));
        return;
      }
      query.set(key, String(value));
    });
    const suffix = query.toString() ? `?${query}` : '';
    return this.fetch<TestRunBatchSummary[]>(
      `${API_ENDPOINTS.testRuns}/batches${suffix}`
    );
  }

  async getTestRunsCount(): Promise<number> {
    const response = await this.getTestRuns({
      skip: 0,
      limit: 1,
    });
    return response.pagination.totalCount;
  }

  async getTestRun(id: string): Promise<TestRunDetail> {
    return this.fetch<TestRunDetail>(`${API_ENDPOINTS.testRuns}/${id}`);
  }

  async getTestRunRequirements(testRunId: string): Promise<Requirement[]> {
    return this.fetch<Requirement[]>(
      `${API_ENDPOINTS.testRuns}/${testRunId}${API_ENDPOINTS.requirements}`
    );
  }

  async getTestRunMetrics(testRunId: string): Promise<string[]> {
    return this.fetch<string[]>(
      `${API_ENDPOINTS.testRuns}/${testRunId}/metrics`
    );
  }

  async createTestRun(testRun: TestRunCreate): Promise<TestRun> {
    return this.fetch<TestRun>(`${API_ENDPOINTS.testRuns}/`, {
      method: 'POST',
      body: JSON.stringify(testRun),
    });
  }

  async updateTestRun(id: string, data: TestRunUpdate): Promise<TestRun> {
    return this.fetch<TestRun>(`${API_ENDPOINTS.testRuns}/${id}`, {
      method: 'PUT',
      body: JSON.stringify(data),
    });
  }

  async deleteTestRun(id: string): Promise<void> {
    return this.fetch(`${API_ENDPOINTS.testRuns}/${id}`, {
      method: 'DELETE',
    });
  }

  async bulkDeleteTestRuns(
    testRunIds: string[]
  ): Promise<TestRunBulkDeleteResponse> {
    return this.bulkDelete<TestRunBulkDeleteResponse>(
      API_ENDPOINTS.testRuns,
      'test_run_ids',
      testRunIds
    );
  }

  async getTestRunsByTestConfiguration(
    testConfigurationId: string,
    params: Partial<PaginationParams> = {}
  ): Promise<PaginatedResponse<TestRunDetail>> {
    return this.getTestRuns({
      ...DEFAULT_PAGINATION,
      ...params,
      test_configuration_id: testConfigurationId,
    });
  }

  async getVerdictMatrix(
    testRunId: string,
    columns?: string
  ): Promise<VerdictMatrix> {
    const params = columns ? `?columns=${columns}` : '';
    return this.fetch<VerdictMatrix>(
      `${API_ENDPOINTS.testRuns}/${testRunId}/verdict-matrix${params}`
    );
  }

  /** Rhesis's verdict on this run against the baseline: stored, else computed and not kept. */
  async getComparison(
    testRunId: string,
    baselineId: string
  ): Promise<RunComparison> {
    return this.fetch<RunComparison>(
      `${API_ENDPOINTS.testRuns}/${testRunId}/comparisons?baseline=${encodeURIComponent(baselineId)}`
    );
  }

  /** Compares and stores the result, with what a model finds in the tests that now fail. */
  async createComparison(
    testRunId: string,
    baselineId: string
  ): Promise<RunComparison> {
    return this.fetch<RunComparison>(
      `${API_ENDPOINTS.testRuns}/${testRunId}/comparisons`,
      { method: 'POST', body: JSON.stringify({ baseline: baselineId }) }
    );
  }

  /** Whether another test run exists on the same test set -- gates the Compare FAB.
   * A single indexed EXISTS query server-side, in place of the paginated list
   * endpoint's full per-run stats aggregation. */
  async hasComparisonRuns(
    testRunId: string,
    testSetId: string
  ): Promise<boolean> {
    const response = await this.fetch<{ has_comparison_runs: boolean }>(
      `${API_ENDPOINTS.testRuns}/${testRunId}/has-comparison-runs?test_set_id=${testSetId}`
    );
    return response.has_comparison_runs;
  }

  async cancelTestRun(id: string): Promise<TestRun> {
    return this.fetch<TestRun>(`${API_ENDPOINTS.testRuns}/${id}/cancel`, {
      method: 'POST',
    });
  }

  async downloadTestRun(testRunId: string): Promise<Blob> {
    return this.fetchBlob(`${API_ENDPOINTS.testRuns}/${testRunId}/download`);
  }

  protected async fetchBlob(
    endpoint: keyof typeof API_ENDPOINTS | string,
    options: RequestInit = {}
  ): Promise<Blob> {
    const path =
      API_ENDPOINTS[endpoint as keyof typeof API_ENDPOINTS] || endpoint;
    const url = joinUrl(this.baseUrl, path);
    const headers = this.getHeaders();

    const response = await fetch(url, {
      ...options,
      headers: {
        ...headers,
        ...options.headers,
      },
    });

    if (!response.ok) {
      const { message } = await readApiErrorBody(response);
      throw new Error(`API error: ${response.status} - ${message}`);
    }

    return response.blob();
  }
}
