import { BaseApiClient } from './base-client';
import { API_ENDPOINTS } from './config';
import {
  Test,
  TestCreate,
  TestUpdate,
  TestDetail,
  TestBulkCreateRequest,
  TestBulkCreateResponse,
  TestExecuteRequest,
  TestExecuteResponse,
  ConversationToTestRequest,
  ConversationTestExtractionResponse,
  TestFacets,
  TestEvaluationEntry,
} from './interfaces/tests';
import { TestSet } from './interfaces/test-set';
import { PaginatedResponse, PaginationParams } from './interfaces/pagination';
import type { EvaluationContractStatus } from './interfaces/evaluation-contract';

// Default pagination settings
const DEFAULT_PAGINATION: PaginationParams = {
  skip: 0,
  limit: 50,
  sort_by: 'created_at',
  sort_order: 'desc',
};

export interface TestsResponse {
  tests: TestDetail[];
  totalCount: number;
}

export class TestsClient extends BaseApiClient {
  async getTests(
    params?: PaginationParams & { filter?: string }
  ): Promise<PaginatedResponse<TestDetail>> {
    const { filter, ...paginationParams } = params || {};
    const finalParams = { ...DEFAULT_PAGINATION, ...paginationParams };

    return this.fetchPaginated<TestDetail>(
      API_ENDPOINTS.tests,
      {
        ...finalParams,
        ...(filter && { $filter: filter }),
      },
      {
        cache: 'no-store',
      }
    );
  }

  async getAllTests(
    params?: Omit<PaginationParams & { filter?: string }, 'skip' | 'limit'>
  ): Promise<TestDetail[]> {
    return this.fetchAllPages((skip, limit) =>
      this.getTests({ ...params, skip, limit })
    );
  }

  async getTestFacets(testSetId?: string): Promise<TestFacets> {
    const params = new URLSearchParams();
    if (testSetId) params.append('test_set_id', testSetId);
    const qs = params.toString();
    const url = `${API_ENDPOINTS.tests}/facets${qs ? `?${qs}` : ''}`;
    return this.fetch<TestFacets>(url, { cache: 'no-store' });
  }

  async getTest(id: string): Promise<TestDetail> {
    return this.fetch<TestDetail>(`${API_ENDPOINTS.tests}/${id}`);
  }

  async createTest(test: TestCreate): Promise<Test> {
    return this.fetch<Test>(`${API_ENDPOINTS.tests}/`, {
      method: 'POST',
      body: JSON.stringify(test),
    });
  }

  async updateTest(id: string, test: TestUpdate): Promise<Test> {
    return this.fetch<Test>(`${API_ENDPOINTS.tests}/${id}`, {
      method: 'PUT',
      body: JSON.stringify(test),
    });
  }

  async deleteTest(id: string): Promise<Test> {
    return this.fetch<Test>(`${API_ENDPOINTS.tests}/${id}`, {
      method: 'DELETE',
    });
  }

  async bulkDeleteTests(testIds: string[]): Promise<void> {
    await this.bulkDelete<void>(API_ENDPOINTS.tests, 'test_ids', testIds);
  }

  async createTestsBulk(
    request: TestBulkCreateRequest
  ): Promise<TestBulkCreateResponse> {
    return this.fetch<TestBulkCreateResponse>(`${API_ENDPOINTS.tests}/bulk`, {
      method: 'POST',
      body: JSON.stringify(request),
    });
  }

  async executeTest(request: TestExecuteRequest): Promise<TestExecuteResponse> {
    return this.fetch<TestExecuteResponse>(`${API_ENDPOINTS.tests}/execute`, {
      method: 'POST',
      body: JSON.stringify(request),
    });
  }

  async extractTestFromConversation(
    request: ConversationToTestRequest
  ): Promise<ConversationTestExtractionResponse> {
    return this.fetch<ConversationTestExtractionResponse>(
      `${API_ENDPOINTS.tests}/extract-from-conversation`,
      {
        method: 'POST',
        body: JSON.stringify(request),
      }
    );
  }

  /** Read how a test was interpreted for scoring. Never triggers an interpretation. */
  async getTestInterpretation(
    testId: string
  ): Promise<EvaluationContractStatus> {
    return this.fetch<EvaluationContractStatus>(
      `${API_ENDPOINTS.tests}/${testId}/interpretation`
    );
  }

  /**
   * Derive or refresh a test's interpretation. Costs an LLM call, so it is only invoked from an
   * explicit user action. Without `force` this is a no-op when the stored reading is current.
   */
  async interpretTest(
    testId: string,
    options: { force?: boolean } = {}
  ): Promise<EvaluationContractStatus> {
    const query = options.force ? '?force=true' : '';
    return this.fetch<EvaluationContractStatus>(
      `${API_ENDPOINTS.tests}/${testId}/interpretation${query}`,
      { method: 'POST' }
    );
  }

  /** Attach a project metric to one test, on top of its set's or requirement's. */
  async attachMetric(testId: string, metricId: string): Promise<void> {
    await this.fetch<unknown>(
      `${API_ENDPOINTS.tests}/${testId}/metrics/${metricId}`,
      { method: 'POST' }
    );
  }

  async detachMetric(testId: string, metricId: string): Promise<void> {
    await this.fetch<unknown>(
      `${API_ENDPOINTS.tests}/${testId}/metrics/${metricId}`,
      { method: 'DELETE' }
    );
  }

  /** The metrics that judge a test, each with where it comes from. */
  async getTestEvaluation(testId: string): Promise<TestEvaluationEntry[]> {
    return this.fetch<TestEvaluationEntry[]>(
      `${API_ENDPOINTS.tests}/${testId}/evaluation`,
      { cache: 'no-store' }
    );
  }

  async getLinkedTestSets(
    testId: string,
    params: PaginationParams = {
      skip: 0,
      limit: 50,
      sort_by: 'created_at',
      sort_order: 'desc',
    }
  ): Promise<PaginatedResponse<TestSet>> {
    return this.fetchPaginated<TestSet>(
      `${API_ENDPOINTS.tests}/${testId}/test_sets`,
      params as PaginationParams & Record<string, unknown>
    );
  }
}
