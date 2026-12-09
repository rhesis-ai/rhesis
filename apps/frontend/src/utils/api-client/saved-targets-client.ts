import type { UUID } from 'crypto';
import { BaseApiClient } from '@/utils/api-client/base-client';
import { API_ENDPOINTS } from '@/utils/api-client/config';
import type {
  SavedTarget,
  SavedTargetCreate,
  SavedTargetSaved,
  SavedTargetUpdate,
  SavedTargetUsage,
  SpanTargetProposal,
} from '@/utils/api-client/interfaces/saved-target';

/** Saved targets of the active project, and targets proposed from a span. */
export class SavedTargetsClient extends BaseApiClient {
  async listSavedTargets(): Promise<SavedTarget[]> {
    return this.fetchAllPages((skip, limit) =>
      this.fetchPaginated<SavedTarget>(
        API_ENDPOINTS.savedTargets,
        { skip, limit, sort_by: 'name', sort_order: 'asc' },
        { cache: 'no-store' }
      )
    );
  }

  async getSavedTarget(id: UUID | string): Promise<SavedTarget> {
    return this.fetch<SavedTarget>(`${API_ENDPOINTS.savedTargets}/${id}`, {
      cache: 'no-store',
    });
  }

  async getSavedTargetMetrics(id: UUID | string): Promise<SavedTargetUsage[]> {
    return this.fetch<SavedTargetUsage[]>(
      `${API_ENDPOINTS.savedTargets}/${id}/metrics`,
      { cache: 'no-store' }
    );
  }

  async createSavedTarget(body: SavedTargetCreate): Promise<SavedTargetSaved> {
    return this.fetch<SavedTargetSaved>(`${API_ENDPOINTS.savedTargets}/`, {
      method: 'POST',
      body: JSON.stringify(body),
    });
  }

  async updateSavedTarget(
    id: UUID | string,
    body: SavedTargetUpdate
  ): Promise<SavedTargetSaved> {
    return this.fetch<SavedTargetSaved>(`${API_ENDPOINTS.savedTargets}/${id}`, {
      method: 'PUT',
      body: JSON.stringify(body),
    });
  }

  async deleteSavedTarget(id: UUID | string): Promise<void> {
    return this.fetch<void>(`${API_ENDPOINTS.savedTargets}/${id}`, {
      method: 'DELETE',
    });
  }

  /** "Evaluate spans like this": conditions that pick spans like this one. */
  async proposeTargetFromSpan(
    spanDbId: string,
    signal?: AbortSignal
  ): Promise<SpanTargetProposal> {
    return this.fetch<SpanTargetProposal>(
      `/telemetry/spans/${spanDbId}/target_proposal`,
      { signal, cache: 'no-store' }
    );
  }
}
