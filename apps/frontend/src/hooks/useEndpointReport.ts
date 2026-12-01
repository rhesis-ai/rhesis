'use client';

import { useQuery } from '@tanstack/react-query';
import { REPORT_DAYS } from '@/constants/endpoint-report';
import { endpointKeys } from '@/constants/query-keys';
import { useIsAuthenticated } from '@/hooks/useIsAuthenticated';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import type { EndpointReport } from '@/utils/api-client/interfaces/endpoint';

/**
 * What the endpoint's newest traces hold. Under the `endpoints` root key, so saving the
 * endpoint refreshes it.
 */
export function useEndpointReport(
  id: string,
  days = REPORT_DAYS,
  enabled = true
) {
  const isAuthenticated = useIsAuthenticated();
  return useQuery<EndpointReport>({
    queryKey: endpointKeys.report(id, days),
    queryFn: () =>
      new ApiClientFactory().getEndpointsClient().getEndpointReport(id, days),
    enabled: enabled && Boolean(id) && isAuthenticated,
  });
}
