import { BaseApiClient } from './base-client';
import { API_ENDPOINTS } from './config';
import {
  CreatedIssue,
  CreateIssueRequest,
  IssueDestinations,
  Tool,
  ToolConnectFinish,
  ToolConnectRequest,
  ToolConnectStart,
  ToolCreate,
  ToolUpdate,
  ToolsQueryParams,
} from './interfaces/tool';
import { ToolProvider } from './interfaces/tool-provider';
import { PaginatedResponse } from './interfaces/pagination';

export class ToolsClient extends BaseApiClient {
  async getTools(
    params: ToolsQueryParams = {}
  ): Promise<PaginatedResponse<Tool>> {
    const { skip = 0, limit = 10, sort_by, sort_order, $filter } = params;

    // Use fetchPaginated which handles the count header correctly
    return this.fetchPaginated<Tool>(API_ENDPOINTS.tools, {
      skip,
      limit,
      sort_by,
      sort_order,
      $filter,
    });
  }

  /**
   * Every supported provider, with the fields and auth methods it needs.
   *
   * Drives the provider grid and the connection form, so neither has to keep
   * its own copy of what a provider requires.
   */
  async getToolProviders(): Promise<ToolProvider[]> {
    return this.fetch<ToolProvider[]>(`${API_ENDPOINTS.tools}/providers`);
  }

  async getTool(id: string): Promise<Tool> {
    return this.fetch<Tool>(`${API_ENDPOINTS.tools}/${id}`);
  }

  async createTool(tool: ToolCreate): Promise<Tool> {
    try {
      return await this.fetch<Tool>(`${API_ENDPOINTS.tools}/`, {
        method: 'POST',
        body: JSON.stringify(tool),
      });
    } catch (error) {
      throw error;
    }
  }

  /** Starts connecting a new tool on the provider's approval page. */
  async startConnect(tool: ToolConnectRequest): Promise<ToolConnectStart> {
    return this.fetch<ToolConnectStart>(
      `${API_ENDPOINTS.tools}/connect/start`,
      { method: 'POST', body: JSON.stringify(tool) }
    );
  }

  /** Same, for a tool that already exists. */
  async startReconnect(
    id: string,
    access: { write: boolean } = { write: false }
  ): Promise<ToolConnectStart> {
    return this.fetch<ToolConnectStart>(
      `${API_ENDPOINTS.tools}/${id}/reconnect`,
      { method: 'POST', body: JSON.stringify(access) }
    );
  }

  async finishConnect(answer: ToolConnectFinish): Promise<Tool> {
    return this.fetch<Tool>(`${API_ENDPOINTS.tools}/connect/finish`, {
      method: 'POST',
      body: JSON.stringify(answer),
    });
  }

  async getIssueDestinations(id: string): Promise<IssueDestinations> {
    return this.fetch<IssueDestinations>(
      `${API_ENDPOINTS.tools}/${id}/issue-destinations`
    );
  }

  async createIssue(
    id: string,
    request: CreateIssueRequest
  ): Promise<CreatedIssue> {
    return this.fetch<CreatedIssue>(`${API_ENDPOINTS.tools}/${id}/issues`, {
      method: 'POST',
      body: JSON.stringify(request),
    });
  }

  async updateTool(id: string, tool: ToolUpdate): Promise<Tool> {
    return this.fetch<Tool>(`${API_ENDPOINTS.tools}/${id}`, {
      method: 'PATCH',
      body: JSON.stringify(tool),
    });
  }

  async deleteTool(id: string): Promise<void> {
    return this.fetch<void>(`${API_ENDPOINTS.tools}/${id}`, {
      method: 'DELETE',
    });
  }
}
