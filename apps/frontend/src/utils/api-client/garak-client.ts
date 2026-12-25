import { BaseApiClient } from './base-client';

/**
 * Individual probe class information
 */
export interface GarakProbeClass {
  class_name: string;
  full_name: string;
  module_name: string;
  description: string;
  prompt_count: number;
  tags: string[];
  detector: string | null;
  is_dynamic: boolean;
}

/**
 * Garak probe module information
 */
export interface GarakProbeModule {
  name: string;
  description: string;
  probe_count: number;
  total_prompt_count: number;
  tags: string[];
  default_detector: string | null;
  rhesis_category: string;
  rhesis_topic: string;
  rhesis_requirement: string;
  has_dynamic_probes: boolean;
  probes: GarakProbeClass[];
}

/**
 * List probes response
 */
export interface GarakProbesListResponse {
  garak_version: string;
  modules: GarakProbeModule[];
  total_modules: number;
}

/**
 * Probe detail response
 */
export interface GarakProbeDetailResponse {
  name: string;
  description: string;
  probe_classes: string[];
  probe_count: number;
  total_prompt_count: number;
  tags: string[];
  default_detector: string | null;
  rhesis_mapping: {
    category: string;
    topic: string;
    requirement: string;
  };
  probes: GarakProbeClass[];
}

/**
 * Probe selection for import
 */
export interface GarakProbeSelection {
  module_name: string;
  class_name: string;
  custom_name?: string;
}

/**
 * Import request
 */
export interface GarakImportRequest {
  probes: GarakProbeSelection[];
  name_prefix?: string;
  description_template?: string;
}

/**
 * Probe preview in import preview response
 */
export interface GarakProbePreview {
  module_name: string;
  class_name: string;
  full_name: string;
  test_set_name: string;
  prompt_count: number;
  detector: string | null;
}

/**
 * Import preview response
 */
export interface GarakImportPreviewResponse {
  garak_version: string;
  total_test_sets: number;
  total_tests: number;
  detector_count: number;
  detectors: string[];
  probes: GarakProbePreview[];
}

/**
 * Sync preview response
 */
export interface GarakSyncPreviewResponse {
  can_sync: boolean;
  old_version: string;
  new_version: string;
  to_add: number;
  to_remove: number;
  to_update: number;
  unchanged: number;
  probe_class?: string;
  module_name?: string;
  modules?: string[]; // Legacy format
  error?: string;
  last_synced_at: string | null;
}

/**
 * Response from launching an import (async task) — POST /garak/import runs
 * in the background since some probes produce thousands of tests.
 */
export interface GarakImportTaskResponse {
  task_id: string;
  probe_count: number;
  message: string;
}

/**
 * Response from launching a sync (async task) — POST /garak/sync/{id} runs
 * in the background for the same reason as import.
 */
export interface GarakSyncTaskResponse {
  task_id: string;
  test_set_id: string;
  message: string;
}

/**
 * Request to generate a test set from a dynamic probe
 */
export interface GarakGenerateRequest {
  module_name: string;
  class_name: string;
  name?: string;
  num_tests?: number;
  model_id?: string;
}

/**
 * Response from dynamic probe generation (async task)
 */
export interface GarakGenerateResponse {
  task_id: string;
  probe_full_name: string;
  num_tests: number;
  message: string;
}

/**
 * Client for Garak integration API endpoints
 */
export class GarakClient extends BaseApiClient {
  /**
   * List all available Garak probe modules
   */
  async listProbeModules(): Promise<GarakProbesListResponse> {
    return this.fetch<GarakProbesListResponse>('/garak/probes');
  }

  /**
   * Get detailed information about a specific probe module
   */
  async getProbeModuleDetail(
    moduleName: string
  ): Promise<GarakProbeDetailResponse> {
    return this.fetch<GarakProbeDetailResponse>(`/garak/probes/${moduleName}`);
  }

  /**
   * Preview what will be imported
   */
  async previewImport(
    request: GarakImportRequest
  ): Promise<GarakImportPreviewResponse> {
    return this.fetch<GarakImportPreviewResponse>('/garak/import/preview', {
      method: 'POST',
      body: JSON.stringify(request),
    });
  }

  /**
   * Import selected Garak probe modules as a test set.
   *
   * Runs as a background task (some probes produce thousands of tests) —
   * returns immediately with a task_id; the resulting test set(s) appear in
   * the test sets list once the task completes.
   */
  async importProbes(
    request: GarakImportRequest
  ): Promise<GarakImportTaskResponse> {
    return this.fetch<GarakImportTaskResponse>('/garak/import', {
      method: 'POST',
      body: JSON.stringify(request),
    });
  }

  /**
   * Preview sync changes for a Garak-imported test set
   */
  async previewSync(testSetId: string): Promise<GarakSyncPreviewResponse> {
    return this.fetch<GarakSyncPreviewResponse>(
      `/garak/sync/${testSetId}/preview`
    );
  }

  /**
   * Sync a Garak-imported test set with latest probes.
   *
   * Runs as a background task (some probes produce thousands of tests) —
   * returns immediately with a task_id; the test set updates once the task
   * completes.
   */
  async syncTestSet(testSetId: string): Promise<GarakSyncTaskResponse> {
    return this.fetch<GarakSyncTaskResponse>(`/garak/sync/${testSetId}`, {
      method: 'POST',
    });
  }

  /**
   * Generate a test set from a dynamic probe via LLM synthesis
   */
  async generateDynamicProbe(
    request: GarakGenerateRequest
  ): Promise<GarakGenerateResponse> {
    return this.fetch<GarakGenerateResponse>('/garak/generate', {
      method: 'POST',
      body: JSON.stringify(request),
    });
  }
}
