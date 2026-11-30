import { REPORT_DAYS } from '@/constants/endpoint-report';
import { BaseApiClient } from './base-client';
import { API_ENDPOINTS } from './config';
import {
  AutoConfigureRequest,
  AutoConfigureResult,
  Endpoint,
  EndpointBulkDeleteResponse,
  EndpointReport,
  EndpointSetupStatus,
  EndpointTestRequest,
} from './interfaces/endpoint';
import { PaginatedResponse, PaginationParams } from './interfaces/pagination';

// Default pagination settings
const DEFAULT_PAGINATION: PaginationParams = {
  skip: 0,
  limit: 10,
  sort_by: 'created_at',
  sort_order: 'desc',
};

export type EndpointCreate = Omit<Endpoint, 'id' | 'capabilities'> & {
  auth_token?: string;
  client_secret?: string;
};

export class EndpointsClient extends BaseApiClient {
  async getEndpoints(
    params: Partial<PaginationParams> = {}
  ): Promise<PaginatedResponse<Endpoint>> {
    const paginationParams = { ...DEFAULT_PAGINATION, ...params };

    return this.fetchPaginated<Endpoint>(
      API_ENDPOINTS.endpoints,
      paginationParams,
      { cache: 'no-store' }
    );
  }

  /** Also sends the caller a one-time "set up an endpoint" notification when not configured. */
  async getSetupStatus(): Promise<EndpointSetupStatus> {
    return this.fetch<EndpointSetupStatus>(
      `${API_ENDPOINTS.endpoints}/setup-status`,
      { cache: 'no-store' }
    );
  }

  async getEndpoint(identifier: string): Promise<Endpoint> {
    return this.fetch<Endpoint>(`${API_ENDPOINTS.endpoints}/${identifier}`);
  }

  /** What the endpoint's newest traces of the last `days` days hold. */
  async getEndpointReport(
    id: string,
    days = REPORT_DAYS
  ): Promise<EndpointReport> {
    return this.fetch<EndpointReport>(
      `${API_ENDPOINTS.endpoints}/${id}/report?days=${days}`,
      { cache: 'no-store' }
    );
  }

  async createEndpoint(endpoint: EndpointCreate): Promise<Endpoint> {
    try {
      return await this.fetch<Endpoint>(`${API_ENDPOINTS.endpoints}/`, {
        method: 'POST',
        body: JSON.stringify(endpoint),
      });
    } catch (error) {
      throw error;
    }
  }

  async updateEndpoint(id: string, data: Partial<Endpoint>): Promise<Endpoint> {
    return this.fetch<Endpoint>(`${API_ENDPOINTS.endpoints}/${id}`, {
      method: 'PUT',
      body: JSON.stringify(data),
    });
  }

  async deleteEndpoint(id: string): Promise<void> {
    return this.fetch(`${API_ENDPOINTS.endpoints}/${id}`, {
      method: 'DELETE',
    });
  }

  async bulkDeleteEndpoints(
    endpointIds: string[]
  ): Promise<EndpointBulkDeleteResponse> {
    return this.bulkDelete<EndpointBulkDeleteResponse>(
      API_ENDPOINTS.endpoints,
      'endpoint_ids',
      endpointIds
    );
  }

  async invokeEndpoint(
    id: string,
    inputData: Record<string, unknown>
  ): Promise<Record<string, unknown>> {
    return this.fetch<Record<string, unknown>>(
      `${API_ENDPOINTS.endpoints}/${id}/invoke`,
      {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify(inputData),
      }
    );
  }

  async testEndpoint(
    testConfig: EndpointTestRequest
  ): Promise<Record<string, unknown>> {
    return this.fetch<Record<string, unknown>>(
      `${API_ENDPOINTS.endpoints}/test`,
      {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify(testConfig),
      }
    );
  }

  async testEndpointMapping(
    id: string,
    payload: {
      request_mapping: Record<string, unknown>;
      response_mapping: Record<string, string>;
      input_data: Record<string, unknown>;
    }
  ): Promise<Record<string, unknown>> {
    return this.fetch<Record<string, unknown>>(
      `${API_ENDPOINTS.endpoints}/${id}/test`,
      {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify(payload),
      }
    );
  }

  async executeTestSet(
    endpointId: string,
    testSetId: string
  ): Promise<Record<string, unknown>> {
    const response = await fetch(
      `${this.baseUrl}/endpoints/${endpointId}/test-sets/${testSetId}/execute`,
      {
        method: 'POST',
        headers: {
          ...this.buildAuthHeaders(),
          'Content-Type': 'application/json',
        },
      }
    );

    if (!response.ok) {
      throw new Error('Failed to execute test set');
    }

    return response.json() as Promise<Record<string, unknown>>;
  }

  async executeEndpoint(
    id: string,
    test_set_ids: string[]
  ): Promise<Record<string, unknown>> {
    return this.fetch<Record<string, unknown>>(
      `${API_ENDPOINTS.endpoints}/${id}/execute`,
      {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({ test_set_ids }),
      }
    );
  }

  async autoConfigure(
    payload: AutoConfigureRequest
  ): Promise<AutoConfigureResult> {
    return this.fetch<AutoConfigureResult>(
      `${API_ENDPOINTS.endpoints}/auto-configure`,
      {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify(payload),
      }
    );
  }
}
