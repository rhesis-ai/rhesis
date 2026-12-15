import {
  traceMetricsConfig,
  withTraceMetricsConfig,
} from '../trace-metrics-config';
import { projectTraceMetricIds } from '../project-data';
import type { Project } from '@/utils/api-client/interfaces/project';

const FILTER = [{ field: 'kind', op: '==', value: 'llm' }];

describe('traceMetricsConfig', () => {
  it('reads the plain list form', () => {
    expect(traceMetricsConfig({ trace_metrics: ['m-1', 'm-2'] })).toEqual({
      metric_ids: ['m-1', 'm-2'],
    });
  });

  it('reads the dict form', () => {
    const config = traceMetricsConfig({
      trace_metrics: {
        enabled: false,
        metric_ids: ['m-1'],
        filter: FILTER,
      },
    });
    expect(config).toMatchObject({
      enabled: false,
      metric_ids: ['m-1'],
      filter: FILTER,
    });
  });

  it('reads nothing set as no metrics', () => {
    expect(traceMetricsConfig(undefined).metric_ids).toEqual([]);
    expect(traceMetricsConfig({ trace_metrics: 'bad' }).metric_ids).toEqual([]);
  });

  it('gives the project page the ids of either form', () => {
    const list = {
      attributes: { trace_metrics: ['m-1'] },
    } as unknown as Project;
    const dict = {
      attributes: { trace_metrics: { metric_ids: ['m-2'] } },
    } as unknown as Project;
    expect(projectTraceMetricIds(list)).toEqual(['m-1']);
    expect(projectTraceMetricIds(dict)).toEqual(['m-2']);
  });
});

describe('withTraceMetricsConfig', () => {
  it('turns the list form into the dict form, keeping other attributes', () => {
    expect(
      withTraceMetricsConfig(
        { trace_metrics: ['m-1'], conversation_quiet_seconds: 120 },
        { filter: FILTER }
      )
    ).toEqual({
      conversation_quiet_seconds: 120,
      trace_metrics: { metric_ids: ['m-1'], filter: FILTER },
    });
  });

  it('keeps keys already in the setting', () => {
    const attributes = withTraceMetricsConfig(
      {
        trace_metrics: { enabled: false, metric_ids: ['m-1'], filter: FILTER },
      },
      { metric_ids: ['m-1', 'm-2'] }
    );
    expect(attributes.trace_metrics).toEqual({
      enabled: false,
      metric_ids: ['m-1', 'm-2'],
      filter: FILTER,
    });
  });

  it('drops an empty filter', () => {
    const attributes = withTraceMetricsConfig(
      { trace_metrics: { metric_ids: [], filter: FILTER } },
      { filter: [] }
    );
    expect(attributes.trace_metrics).toEqual({ metric_ids: [] });
  });
});
