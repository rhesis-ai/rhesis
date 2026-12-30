import { BaseApiClient } from './base-client';
import { API_ENDPOINTS } from './config';
import type {
  InsightsQueryRequest,
  InsightsQueryResponse,
} from './interfaces/insights';

export class InsightsClient extends BaseApiClient {
  async getInsightsQuery(
    request: InsightsQueryRequest
  ): Promise<InsightsQueryResponse> {
    return this.fetch<InsightsQueryResponse>(
      `${API_ENDPOINTS.insights}/query`,
      {
        method: 'POST',
        body: JSON.stringify(request),
        cache: 'no-store',
      }
    );
  }
}
