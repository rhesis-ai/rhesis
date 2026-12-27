'use client';

import * as React from 'react';
import { useNotifications } from '@/components/common/NotificationContext';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import type {
  MetricDetail,
  MetricUpdate,
} from '@/utils/api-client/interfaces/metric';
import { getApiErrorMessage } from '@/utils/error-utils';
import type { UUID } from 'crypto';

/** Saves a patch to a metric, reads it back for `onSaved`, and says how it went. */
export function useSaveMetric(
  metricId: UUID,
  onSaved: (metric: MetricDetail) => void
) {
  const notifications = useNotifications();
  return React.useCallback(
    async (
      patch: MetricUpdate,
      messages: { saved: string; failed: string }
    ): Promise<boolean> => {
      const metricsClient = new ApiClientFactory().getMetricsClient();
      try {
        await metricsClient.updateMetric(metricId, patch);
        onSaved((await metricsClient.getMetric(metricId)) as MetricDetail);
        notifications.show(messages.saved, {
          severity: 'success',
          autoHideDuration: 4000,
        });
        return true;
      } catch (error) {
        notifications.show(getApiErrorMessage(error, messages.failed), {
          severity: 'error',
        });
        return false;
      }
    },
    [metricId, notifications, onSaved]
  );
}
