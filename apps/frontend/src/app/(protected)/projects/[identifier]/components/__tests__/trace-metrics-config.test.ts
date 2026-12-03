import {
  samplingPercent,
  samplingRateFromPercent,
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
        sampling_rate: 0.25,
        filter: FILTER,
      },
    });
    expect(config).toMatchObject({
      enabled: false,
      metric_ids: ['m-1'],
      sampling_rate: 0.25,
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
        { sampling_rate: 0.5 }
      )
    ).toEqual({
      conversation_quiet_seconds: 120,
      trace_metrics: { metric_ids: ['m-1'], sampling_rate: 0.5 },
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

  it('drops an empty filter and a full sampling rate', () => {
    const attributes = withTraceMetricsConfig(
      {
        trace_metrics: { metric_ids: [], sampling_rate: 0.5, filter: FILTER },
      },
      { filter: [], sampling_rate: 1 }
    );
    expect(attributes.trace_metrics).toEqual({ metric_ids: [] });
  });
});

describe('sampling percent', () => {
  it('shows 100 when unset and the stored rate as a percent', () => {
    expect(samplingPercent({ metric_ids: [] })).toBe(100);
    expect(samplingPercent({ metric_ids: [], sampling_rate: 0.1 })).toBe(10);
  });

  it('takes 0 to 100 and refuses anything else', () => {
    expect(samplingRateFromPercent('0')).toBe(0);
    expect(samplingRateFromPercent('25')).toBe(0.25);
    expect(samplingRateFromPercent('100')).toBe(1);
    expect(samplingRateFromPercent('101')).toBeNull();
    expect(samplingRateFromPercent('0.4')).toBeNull();
    expect(samplingRateFromPercent('-1')).toBeNull();
    expect(samplingRateFromPercent('')).toBeNull();
    expect(samplingRateFromPercent('ten')).toBeNull();
  });
});
