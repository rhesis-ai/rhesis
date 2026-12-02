'use client';

import { useQuery } from '@tanstack/react-query';
import type { UUID } from 'crypto';
import { modelKeys } from '@/constants/query-keys';
import { ApiClientFactory } from '@/utils/api-client/client-factory';

/** A model's name. With no id the run took the default, and `fallback` says
 * which model that is, so the reader does not have to go looking. */
export function useModelName(id: string | null, fallback?: string | null) {
  const model = useQuery({
    queryKey: modelKeys.detail(id ?? ''),
    queryFn: () =>
      new ApiClientFactory().getModelsClient().getModel(id as UUID),
    enabled: Boolean(id),
    staleTime: Infinity,
  });
  if (!id) return fallback ? `Default · ${fallback}` : 'Default';
  return model.data?.name ?? (model.isError ? 'Not available' : '…');
}
