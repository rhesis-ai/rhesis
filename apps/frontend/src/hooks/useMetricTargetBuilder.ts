'use client';

import * as React from 'react';
import {
  keepPreviousData,
  useMutation,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query';
import { metricTargetKeys, spanAttributeKeys } from '@/constants/query-keys';
import { useIsAuthenticated } from '@/hooks/useIsAuthenticated';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import type {
  MetricEstimateSubject,
  MetricTarget,
  MetricTargetDescribeRequest,
  MetricTargetDescription,
  MetricTargetPreview,
  MetricTargetWords,
  TargetAvailabilityReport,
} from '@/utils/api-client/interfaces/metric';
import type { SpanAttributeCatalogue } from '@/utils/api-client/interfaces/telemetry';
import { REPORT_DAYS } from '@/constants/endpoint-report';

/** How long the builder waits after the last edit before it previews. */
export const TARGET_PREVIEW_DEBOUNCE_MS = 600;
/** Longer for the estimate, which follows the metric's criteria as they are typed. */
export const TARGET_ESTIMATE_DEBOUNCE_MS = 1200;
/** How long the builder waits before wording a target nothing has worded yet. */
export const TARGET_WORDS_DEBOUNCE_MS = 250;
/** Targets one request may ask the words for; the route refuses more. */
export const TARGET_WORDS_AT_ONCE = 24;
/** The latest traces a preview reads. */
export const TARGET_PREVIEW_TRACES = 50;
/** Days of spans the attribute catalogue reads. */
export const ATTRIBUTE_CATALOGUE_DAYS = 7;
/** Days of traces "Reported by" reads, as the endpoint page's report does. */
export const TARGET_AVAILABILITY_DAYS = REPORT_DAYS;

const CATALOGUE_STALE_MS = 5 * 60_000;

/** The attribute keys a project's recent spans carry, by span kind. */
export function useSpanAttributeCatalogue(projectId: string | null) {
  const isAuthenticated = useIsAuthenticated();
  return useQuery<SpanAttributeCatalogue>({
    queryKey: spanAttributeKeys.catalogue(projectId ?? ''),
    queryFn: () =>
      new ApiClientFactory().getTelemetryClient().getAttributeCatalogue({
        project_id: projectId ?? '',
        days: ATTRIBUTE_CATALOGUE_DAYS,
      }),
    enabled: isAuthenticated && !!projectId,
    staleTime: CATALOGUE_STALE_MS,
    retry: false,
  });
}

/** *value*, once it has stopped changing for *delay* ms. */
export function useDebouncedValue<T>(value: T, delay: number): T {
  const [debounced, setDebounced] = React.useState(value);
  React.useEffect(() => {
    const timer = window.setTimeout(() => setDebounced(value), delay);
    return () => window.clearTimeout(timer);
  }, [value, delay]);
  return debounced;
}

/** A preview as fetched, with the target and endpoint it was asked for. */
interface ScopedPreview {
  preview: MetricTargetPreview;
  scope: string;
}

export interface TargetPreviewOptions {
  /** A metric (saved or a draft) to estimate the cost of in the same request. */
  subject?: MetricEstimateSubject | null;
  /** Read only this endpoint's latest traces; null reads the project's. */
  endpointId?: string | null;
  /** False holds the request, such as while the endpoint to read is decided. */
  ready?: boolean;
}

/**
 * What *target* picks in the latest traces of the project (or of one
 * endpoint), and with a *subject*, what judging them would cost: one request
 * for both. The target is re-read a moment after the last edit, the subject
 * (criteria as they are typed) only after a longer pause, and the endpoint at
 * once. Null *target* (an incomplete draft) previews nothing.
 *
 * `targetStale` says the shown counts are for another target or endpoint;
 * `estimateStale` also covers a subject not sent yet.
 */
export function useMetricTargetPreview(
  projectId: string | null,
  target: MetricTarget | null,
  { subject = null, endpointId = null, ready = true }: TargetPreviewOptions = {}
) {
  const isAuthenticated = useIsAuthenticated();
  const targetKey = target ? JSON.stringify(target) : '';
  const sentTarget = useDebouncedValue(targetKey, TARGET_PREVIEW_DEBOUNCE_MS);
  const subjectKey = subject ? JSON.stringify(subject) : '';
  const typedSubject = useDebouncedValue(
    subjectKey,
    TARGET_ESTIMATE_DEBOUNCE_MS
  );
  // Only edits to a subject wait: one that comes or goes is sent at once.
  const sentSubject = subjectKey ? typedSubject || subjectKey : '';
  const scope = JSON.stringify([sentTarget, endpointId]);
  const query = useQuery<ScopedPreview, Error>({
    queryKey: metricTargetKeys.preview(
      projectId ?? '',
      JSON.stringify([sentTarget, endpointId, sentSubject])
    ),
    queryFn: async ({ signal }) => {
      const preview = await new ApiClientFactory()
        .getMetricsClient()
        .previewMetricTarget(
          {
            project_id: projectId ?? '',
            target: JSON.parse(sentTarget) as MetricTarget,
            traces: TARGET_PREVIEW_TRACES,
            ...(endpointId !== null ? { endpoint_id: endpointId } : {}),
            ...(sentSubject
              ? (JSON.parse(sentSubject) as MetricEstimateSubject)
              : {}),
          },
          signal
        );
      return { preview, scope };
    },
    enabled: isAuthenticated && !!projectId && !!sentTarget && ready,
    // Keep the last counts on screen, marked stale, while the next ones load.
    placeholderData: keepPreviousData,
    retry: false,
    staleTime: 30_000,
  });
  const targetStale =
    targetKey !== sentTarget ||
    !ready ||
    (query.data !== undefined &&
      query.data.scope !== JSON.stringify([targetKey, endpointId]));
  return {
    data: query.data?.preview,
    error: query.error,
    isLoading: query.isLoading,
    isFetching: query.isFetching,
    targetStale,
    estimateStale:
      targetStale || subjectKey !== sentSubject || query.isFetching,
  };
}

/**
 * *target* in words: what a metric with it judges, its pass rule as a sentence,
 * and a name for it if it is saved. The words come from the target itself, so
 * they never change and are kept once read, and nothing is read for them. A
 * target whose words `usePreloadTargetWords` has already read answers at once,
 * without a request.
 *
 * `pending` says the words for this target are not in yet.
 */
export function useTargetWords(target: MetricTarget | null) {
  const isAuthenticated = useIsAuthenticated();
  const key = target ? JSON.stringify(target) : '';
  const sent = useDebouncedValue(key, TARGET_WORDS_DEBOUNCE_MS);
  const query = useQuery<MetricTargetWords, Error>({
    queryKey: metricTargetKeys.words(key),
    queryFn: async ({ signal }) => {
      const [words] = await new ApiClientFactory()
        .getMetricsClient()
        .getTargetWords([JSON.parse(key) as MetricTarget], signal);
      return words;
    },
    // Words already read answer at once, whoever read them; a target no one
    // has worded waits for the typing to stop, so a name isn't sent letter by
    // letter.
    enabled: isAuthenticated && !!key && sent === key,
    staleTime: Infinity,
    retry: false,
  });
  return {
    ...query,
    pending: isAuthenticated && !!key && !query.data && !query.error,
  };
}

/**
 * Reads the words for the *targets* nothing has read yet, in one request, and
 * keeps each under its own key. Showing one of them afterwards asks nothing,
 * which is how a segment the editor offers has its summary the moment it is
 * picked. A request that fails changes nothing: the target it was for reads
 * its own words when it is shown.
 */
export function usePreloadTargetWords(targets: MetricTarget[]) {
  const client = useQueryClient();
  const isAuthenticated = useIsAuthenticated();
  const keys = targets.map(target => JSON.stringify(target)).join('\n');
  const settled = useDebouncedValue(keys, TARGET_PREVIEW_DEBOUNCE_MS);
  React.useEffect(() => {
    if (!isAuthenticated || !settled) return;
    const missing = [...new Set(settled.split('\n'))]
      .filter(key => !client.getQueryData(metricTargetKeys.words(key)))
      .slice(0, TARGET_WORDS_AT_ONCE);
    if (!missing.length) return;
    const stop = new AbortController();
    new ApiClientFactory()
      .getMetricsClient()
      .getTargetWords(
        missing.map(key => JSON.parse(key) as MetricTarget),
        stop.signal
      )
      .then(read =>
        read.forEach((words, i) =>
          client.setQueryData(metricTargetKeys.words(missing[i]), words)
        )
      )
      .catch(() => {});
    return () => stop.abort();
  }, [settled, client, isAuthenticated]);
}

/**
 * Which of the project's endpoints give *target* something to judge, re-read
 * a moment after the last edit. Null *target* reads nothing.
 */
export function useTargetAvailability(
  projectId: string | null,
  target: MetricTarget | null
) {
  const isAuthenticated = useIsAuthenticated();
  const key = target ? JSON.stringify(target) : '';
  const debouncedKey = useDebouncedValue(key, TARGET_PREVIEW_DEBOUNCE_MS);
  const query = useQuery<TargetAvailabilityReport, Error>({
    queryKey: metricTargetKeys.availability(projectId ?? '', debouncedKey),
    queryFn: ({ signal }) =>
      new ApiClientFactory().getMetricsClient().getTargetAvailability(
        {
          project_id: projectId ?? '',
          target: JSON.parse(debouncedKey) as MetricTarget,
          days: TARGET_AVAILABILITY_DAYS,
        },
        signal
      ),
    enabled: isAuthenticated && !!projectId && !!debouncedKey,
    placeholderData: keepPreviousData,
    retry: false,
    staleTime: 60_000,
  });
  return { ...query, pending: key !== debouncedKey };
}

/** Reads a target from a description, against the latest traces. */
export function useDescribeTarget() {
  return useMutation<
    MetricTargetDescription,
    Error,
    MetricTargetDescribeRequest
  >({
    mutationFn: request =>
      new ApiClientFactory().getMetricsClient().describeMetricTarget(request),
  });
}
