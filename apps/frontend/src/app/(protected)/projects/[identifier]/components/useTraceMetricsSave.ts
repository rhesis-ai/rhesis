'use client';

import * as React from 'react';
import type { Project } from '@/utils/api-client/interfaces/project';
import {
  type TraceMetricsChange,
  withTraceMetricsConfig,
} from '@/app/(protected)/projects/[identifier]/components/trace-metrics-config';

export type TraceMetricsSave = (change: TraceMetricsChange) => Promise<boolean>;

/**
 * Saves a change to the project's trace metrics setting. Saves run one at a
 * time, each on top of the last saved attributes, so two quick saves (a field's
 * blur and a button's click) don't undo each other.
 */
export function useTraceMetricsSave(
  project: Project,
  onProjectUpdate: (update: Partial<Project>) => Promise<boolean>
): TraceMetricsSave {
  const latest = React.useRef(project.attributes);
  React.useEffect(() => {
    latest.current = project.attributes;
  }, [project.attributes]);
  const queue = React.useRef<Promise<unknown>>(Promise.resolve());

  return React.useCallback(
    change => {
      const run = queue.current.then(async () => {
        const attributes = withTraceMetricsConfig(latest.current, change);
        const saved = await onProjectUpdate({ attributes });
        if (saved) latest.current = attributes;
        return saved;
      });
      // A failed save doesn't stop the next one.
      queue.current = run.catch(() => undefined);
      return run;
    },
    [onProjectUpdate]
  );
}
