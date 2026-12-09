import type { UUID } from 'crypto';
import type { ApiClientFactory } from '@/utils/api-client/client-factory';
import type { MetricDetail } from '@/utils/api-client/interfaces/metric';
import type { Project } from '@/utils/api-client/interfaces/project';
import {
  fetchProjectTraceMetrics,
  projectTraceMetricIds,
  withTraceMetricIds,
} from '../project-data';

const SINGLE: UUID = '00000000-0000-4000-8000-000000000001';
const MULTI: UUID = '00000000-0000-4000-8000-000000000002';
const GONE: UUID = '00000000-0000-4000-8000-000000000003';

function factoryReturning(
  byId: Record<string, Partial<MetricDetail> | Error>
): ApiClientFactory {
  const getMetric = jest.fn(async (id: string) => {
    const found = byId[id];
    if (found instanceof Error) throw found;
    return found as MetricDetail;
  });
  return {
    getMetricsClient: () => ({ getMetric }),
  } as unknown as ApiClientFactory;
}

describe('fetchProjectTraceMetrics', () => {
  it('returns every assigned metric, whatever its target', async () => {
    const factory = factoryReturning({
      [SINGLE]: { id: SINGLE, config: { target: { on: 'turn' } } },
      [MULTI]: { id: MULTI, config: { target: { on: 'conversation' } } },
    });

    const metrics = await fetchProjectTraceMetrics(factory, [SINGLE, MULTI]);

    expect(metrics.map(m => m.id)).toEqual([SINGLE, MULTI]);
  });

  it('drops metrics that no longer load', async () => {
    const factory = factoryReturning({
      [SINGLE]: { id: SINGLE, config: { target: { on: 'turn' } } },
      [GONE]: new Error('404'),
    });

    const metrics = await fetchProjectTraceMetrics(factory, [SINGLE, GONE]);

    expect(metrics.map(m => m.id)).toEqual([SINGLE]);
  });

  it('makes no request when nothing is assigned', async () => {
    const getMetricsClient = jest.fn();
    const factory = { getMetricsClient } as unknown as ApiClientFactory;

    expect(await fetchProjectTraceMetrics(factory, [])).toEqual([]);
    expect(getMetricsClient).not.toHaveBeenCalled();
  });
});

describe('trace metric ids on project attributes', () => {
  const project = (trace_metrics: unknown) =>
    ({
      id: 'p',
      name: 'P',
      attributes: { trace_metrics },
    }) as unknown as Project;

  it('reads the list form and the object form the API writes', () => {
    expect(projectTraceMetricIds(project(['a', 'b']))).toEqual(['a', 'b']);
    expect(
      projectTraceMetricIds(project({ enabled: true, metric_ids: ['a'] }))
    ).toEqual(['a']);
    expect(projectTraceMetricIds(project(undefined))).toEqual([]);
  });

  it('keeps the other keys of the object form when the ids change', () => {
    const stored = { enabled: false, metric_ids: ['a'], sampling_rate: 0.1 };
    expect(withTraceMetricIds(project(stored), ['a', 'b'])).toEqual({
      enabled: false,
      metric_ids: ['a', 'b'],
      sampling_rate: 0.1,
    });
    expect(withTraceMetricIds(project(['a']), ['a', 'b'])).toEqual(['a', 'b']);
  });
});
