import { BaseApiClient } from './base-client';
import { API_ENDPOINTS } from './config';
import {
  CodeGenerated,
  CodeGenerateRequest,
  CodeTryRequest,
  CodeTryResult,
  MetricCreate,
  MetricUpdate,
  MetricDetail,
  MetricQueryParams,
  MetricSaved,
  MetricTarget,
  MetricTargetDescribeRequest,
  MetricTargetDescription,
  MetricTargetOptions,
  MetricTargetPreview,
  MetricTargetPreviewRequest,
  MetricTargetWords,
  TargetAvailabilityReport,
} from './interfaces/metric';
import { PaginatedResponse, PaginationParams } from './interfaces/pagination';
import { UUID } from 'crypto';

// Default pagination settings
const DEFAULT_PAGINATION: PaginationParams = {
  skip: 0,
  limit: 10,
  sort_by: 'created_at',
  sort_order: 'desc',
};

export class MetricsClient extends BaseApiClient {
  async getMetrics(
    params?: MetricQueryParams
  ): Promise<PaginatedResponse<MetricDetail>> {
    const paginationParams = { ...DEFAULT_PAGINATION, ...params };

    // The metrics endpoint now includes all relationships (requirements, metric_type, backend_type)
    // using get_items_detail with joinedloads
    return this.fetchPaginated<MetricDetail>(
      API_ENDPOINTS.metrics,
      paginationParams,
      {
        cache: 'no-store',
      }
    );
  }

  async getAllMetrics(
    params?: Omit<MetricQueryParams, 'skip' | 'limit'>
  ): Promise<MetricDetail[]> {
    return this.fetchAllPages((skip, limit) =>
      this.getMetrics({ ...params, skip, limit })
    );
  }

  /**
   * The target registry (what a metric can judge, in display order), and the
   * operators and special fields a target condition takes.
   */
  async getMetricTargetOptions(): Promise<MetricTargetOptions> {
    const options = await this.fetch<Partial<MetricTargetOptions>>(
      `${API_ENDPOINTS.metrics}/targets`
    );
    return {
      targets: options.targets ?? [],
      operators: options.operators ?? [],
      special_fields: options.special_fields ?? [],
      readers: options.readers ?? [],
      event_prefix: options.event_prefix ?? null,
    };
  }

  /** What a target picks in a project's latest traces, before any metric runs. */
  async previewMetricTarget(
    request: MetricTargetPreviewRequest,
    signal?: AbortSignal
  ): Promise<MetricTargetPreview> {
    return this.fetch<MetricTargetPreview>(
      `${API_ENDPOINTS.metrics}/targets/preview`,
      { method: 'POST', body: JSON.stringify(request), signal }
    );
  }

  /**
   * Each target in words, in the order asked. The words come from the targets
   * themselves, so this reads no traces: an editor can ask about the choices it
   * offers before anyone picks one.
   */
  async getTargetWords(
    targets: MetricTarget[],
    signal?: AbortSignal
  ): Promise<MetricTargetWords[]> {
    return this.fetch<MetricTargetWords[]>(
      `${API_ENDPOINTS.metrics}/targets/words`,
      { method: 'POST', body: JSON.stringify({ targets }), signal }
    );
  }

  /** A target read from a description, against the project's latest traces. */
  async describeMetricTarget(
    request: MetricTargetDescribeRequest,
    signal?: AbortSignal
  ): Promise<MetricTargetDescription> {
    return this.fetch<MetricTargetDescription>(
      `${API_ENDPOINTS.metrics}/targets/describe`,
      { method: 'POST', body: JSON.stringify(request), signal }
    );
  }

  /** Which of a project's endpoints give a target something to judge. */
  async getTargetAvailability(
    params: { project_id: string; target: MetricTarget; days?: number },
    signal?: AbortSignal
  ): Promise<TargetAvailabilityReport> {
    const query = new URLSearchParams({
      project_id: params.project_id,
      target: JSON.stringify(params.target),
    });
    if (params.days !== undefined) query.set('days', String(params.days));
    return this.fetch<TargetAvailabilityReport>(
      `${API_ENDPOINTS.metrics}/targets/availability?${query.toString()}`,
      { signal }
    );
  }

  /**
   * Metrics to give a target of kind *on*, those that can judge it first, each
   * group by name; *search* narrows them by name.
   */
  async getMetricsForTarget(params: {
    on: string;
    search?: string;
    limit?: number;
  }): Promise<MetricDetail[]> {
    const query = new URLSearchParams({ on: params.on });
    if (params.search) query.set('search', params.search);
    if (params.limit !== undefined) query.set('limit', String(params.limit));
    return this.fetch<MetricDetail[]>(
      `${API_ENDPOINTS.metrics}/for-target?${query.toString()}`
    );
  }

  /** Run a metric's code on a few units of the project's latest traces. Saves nothing. */
  async tryMetricCode(request: CodeTryRequest): Promise<CodeTryResult> {
    return this.fetch<CodeTryResult>(`${API_ENDPOINTS.metrics}/code/try`, {
      method: 'POST',
      body: JSON.stringify(request),
    });
  }

  /** A metric's code, written by a model from a description. */
  async generateMetricCode(
    request: CodeGenerateRequest
  ): Promise<CodeGenerated> {
    return this.fetch<CodeGenerated>(`${API_ENDPOINTS.metrics}/code/generate`, {
      method: 'POST',
      body: JSON.stringify(request),
    });
  }

  /** With *targetWarnings*, also the target keys no recent span carries. */
  async getMetric(id: UUID, targetWarnings = false): Promise<MetricDetail> {
    const query = targetWarnings ? '?target_warnings=true' : '';
    return this.fetch<MetricDetail>(`${API_ENDPOINTS.metrics}/${id}${query}`);
  }

  async createMetric(metric: MetricCreate): Promise<MetricSaved> {
    return this.fetch<MetricSaved>(`${API_ENDPOINTS.metrics}/`, {
      method: 'POST',
      body: JSON.stringify(metric),
    });
  }

  async updateMetric(id: UUID, metric: MetricUpdate): Promise<MetricSaved> {
    return this.fetch<MetricSaved>(`${API_ENDPOINTS.metrics}/${id}`, {
      method: 'PUT',
      body: JSON.stringify(metric),
    });
  }

  async deleteMetric(id: UUID): Promise<void> {
    return this.fetch<void>(`${API_ENDPOINTS.metrics}/${id}`, {
      method: 'DELETE',
    });
  }

  async addRequirementToMetric(
    metricId: UUID,
    requirementId: UUID
  ): Promise<void> {
    return this.fetch<void>(
      `${API_ENDPOINTS.metrics}/${metricId}${API_ENDPOINTS.requirements}/${requirementId}`,
      {
        method: 'POST',
      }
    );
  }

  async removeRequirementFromMetric(
    metricId: UUID,
    requirementId: UUID
  ): Promise<void> {
    return this.fetch<void>(
      `${API_ENDPOINTS.metrics}/${metricId}${API_ENDPOINTS.requirements}/${requirementId}`,
      {
        method: 'DELETE',
      }
    );
  }

  async getMetricRequirements(
    metricId: UUID,
    params?: PaginationParams
  ): Promise<PaginatedResponse<MetricDetail>> {
    const paginationParams = { ...DEFAULT_PAGINATION, ...params };

    return this.fetchPaginated<MetricDetail>(
      `${API_ENDPOINTS.metrics}/${metricId}${API_ENDPOINTS.requirements}`,
      paginationParams,
      {
        cache: 'no-store',
      }
    );
  }
}
