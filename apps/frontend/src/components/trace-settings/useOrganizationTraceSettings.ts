'use client';

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useIsAuthenticated } from '@/hooks/useIsAuthenticated';
import { organizationSettingsKeys } from '@/constants/query-keys';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import type { TraceSettings } from '@/utils/api-client/interfaces/organization';
import { shortestRetention } from './trace-settings';

/** The organization's trace defaults and the plan's limits, as projects inherit them. */
export function useOrganizationTraceSettings() {
  const authenticated = useIsAuthenticated();
  const queryClient = useQueryClient();
  const { data, isLoading } = useQuery({
    queryKey: organizationSettingsKeys.all(),
    queryFn: () =>
      new ApiClientFactory().getOrganizationsClient().getOrganizationSettings(),
    enabled: authenticated,
  });

  const save = async (traces: TraceSettings) => {
    await new ApiClientFactory()
      .getOrganizationsClient()
      .updateOrganizationSettings({ traces });
    await queryClient.invalidateQueries({
      queryKey: organizationSettingsKeys.all(),
    });
  };

  const retentionDays = data?.traces?.retention_days ?? null;
  const maxRetentionDays = data?.trace_retention_max_days ?? null;
  const defaultRetentionDays = data?.trace_retention_default_days ?? null;
  const quietSeconds = data?.conversation_quiet_default_seconds ?? null;

  return {
    loading: isLoading,
    retentionDays,
    samplingRate: data?.traces?.sampling_rate ?? null,
    /** The longest retention anyone may choose, `null` for no limit. */
    maxRetentionDays,
    /** What applies when nothing is chosen, `null` for keep until deleted. */
    defaultRetentionDays,
    /** The organization's window in effect, which its projects inherit. */
    effectiveRetentionDays:
      retentionDays !== null
        ? shortestRetention(retentionDays, maxRetentionDays)
        : defaultRetentionDays,
    /** Quiet period of a project that sets none, in minutes. */
    quietDefaultMinutes:
      quietSeconds === null ? null : Math.round(quietSeconds / 60),
    evaluationDefaultSeconds: data?.evaluation_timeout_default_seconds ?? null,
    maxEvaluationSeconds: data?.evaluation_timeout_max_seconds ?? null,
    save,
  };
}
