'use client';

import { useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';
import {
  statusKeys,
  requirementKeys,
  categoryKeys,
  topicKeys,
  tagKeys,
  userKeys,
  typeLookupKeys,
  testKeys,
  testSetKeys,
  annotationKeys,
  endpointKeys,
  metricTargetKeys,
} from '@/constants/query-keys';
import type { Endpoint } from '@/utils/api-client/interfaces/endpoint';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import { Status } from '@/utils/api-client/interfaces/status';
import { RequirementOption } from '@/utils/api-client/interfaces/requirement';
import { Category } from '@/utils/api-client/interfaces/category';
import { Topic } from '@/utils/api-client/interfaces/topic';
import { Tag } from '@/utils/api-client/interfaces/tag';
import type { EntityType } from '@/types/entity-type';
import { tagsOnEntityFilter } from '@/utils/api-client/tags-client';
import { User } from '@/utils/api-client/interfaces/user';
import { TestSet } from '@/utils/api-client/interfaces/test-set';
import type { AnnotationFacets } from '@/utils/api-client/interfaces/annotation';
import type { TestFacets } from '@/utils/api-client/interfaces/tests';
import { TypeLookup } from '@/utils/api-client/interfaces/type-lookup';
import type {
  MetricTargetChoice,
  MetricTargetOptions,
} from '@/utils/api-client/interfaces/metric';
import { getPriorities } from '@/utils/task-lookup';
import type { Priority } from '@/utils/api-client/interfaces/task';
import { useIsAuthenticated } from '@/hooks/useIsAuthenticated';

const STALE_TIME = 5 * 60_000;

// Without an explicit limit `/type_lookups` defaults to 10 and silently
// truncates. 100 is the server's ceiling (`validate_pagination` 400s above it).
const TYPE_LOOKUP_LIMIT = 100;

/**
 * Shared read-only lookup hooks for filter drawers and forms.
 *
 * These endpoints are near-static reference data (statuses, categories,
 * tags, etc.) fetched by multiple independent drawers today with no
 * caching — every re-open refetches, and drawers that need the same
 * lookup (e.g. statuses) don't share a call. Centralizing them here means
 * one network call per lookup per `staleTime` window, shared by whichever
 * component asks for it.
 */

export function useStatuses(entityType: string, enabled = true) {
  const isAuthenticated = useIsAuthenticated();
  return useQuery<Status[]>({
    queryKey: statusKeys.list(entityType),
    queryFn: async () => {
      const statuses = await new ApiClientFactory()
        .getStatusClient()
        .getStatuses({
          entity_type: entityType,
          sort_by: 'name',
          sort_order: 'asc',
        });
      return statuses;
    },
    enabled: enabled && isAuthenticated,
    staleTime: STALE_TIME,
  });
}

export function useRequirements(enabled = true) {
  const isAuthenticated = useIsAuthenticated();
  return useQuery<RequirementOption[]>({
    queryKey: requirementKeys.list('', 0, 100, 'name', 'asc'),
    queryFn: async () => {
      const requirements = await new ApiClientFactory()
        .getRequirementClient()
        .getAllRequirements<RequirementOption>({
          $select: 'name',
          sort_by: 'name',
          sort_order: 'asc',
        });
      return requirements;
    },
    enabled: enabled && isAuthenticated,
    staleTime: STALE_TIME,
  });
}

export function useCategories(entityType: string, enabled = true) {
  const isAuthenticated = useIsAuthenticated();
  return useQuery<Category[]>({
    queryKey: categoryKeys.list(entityType),
    queryFn: async () => {
      const categories = await new ApiClientFactory()
        .getCategoryClient()
        .getCategories({
          entity_type: entityType,
          sort_by: 'name',
          sort_order: 'asc',
        });
      return categories;
    },
    enabled: enabled && isAuthenticated,
    staleTime: STALE_TIME,
  });
}

export function useTopics(entityType: string, enabled = true) {
  const isAuthenticated = useIsAuthenticated();
  return useQuery<Topic[]>({
    queryKey: topicKeys.list(entityType),
    queryFn: async () => {
      const topics = await new ApiClientFactory().getTopicClient().getTopics({
        entity_type: entityType,
        sort_by: 'name',
        sort_order: 'asc',
      });
      return topics;
    },
    enabled: enabled && isAuthenticated,
    staleTime: STALE_TIME,
  });
}

/** Tags for suggestions. Pass `entityType` to list only tags in use on that kind of entity. */
export function useTags(enabled = true, entityType?: EntityType) {
  const isAuthenticated = useIsAuthenticated();
  return useQuery<Tag[]>({
    queryKey: tagKeys.list(entityType),
    queryFn: async () => {
      const tags = await new ApiClientFactory().getTagsClient().getTags({
        // `/tags` defaults to 10 rows, which silently cut the list.
        limit: TYPE_LOOKUP_LIMIT,
        sort_by: 'name',
        sort_order: 'asc',
        ...(entityType && { $filter: tagsOnEntityFilter(entityType) }),
      });
      return tags;
    },
    enabled: enabled && isAuthenticated,
    // Tagging doesn't invalidate this, so refetch on each open to show new tags.
    staleTime: 0,
  });
}

/** Test sets that have been run at least once -- the only ones a test-run filter can match. */
export function useRunTestSets(enabled = true) {
  const isAuthenticated = useIsAuthenticated();
  return useQuery<TestSet[]>({
    queryKey: testSetKeys.list('has_runs', 0, 100, 'name', 'asc'),
    queryFn: async () => {
      const response = await new ApiClientFactory()
        .getTestSetsClient()
        .getTestSets({
          has_runs: true,
          skip: 0,
          limit: 100,
          sort_by: 'name',
          sort_order: 'asc',
        });
      return response.data;
    },
    enabled: enabled && isAuthenticated,
    staleTime: STALE_TIME,
  });
}

export function useEndpoints(enabled = true) {
  const isAuthenticated = useIsAuthenticated();
  return useQuery<Endpoint[]>({
    queryKey: endpointKeys.list('', 0, 100, 'name', 'asc'),
    queryFn: async () => {
      const response = await new ApiClientFactory()
        .getEndpointsClient()
        .getEndpoints({
          skip: 0,
          limit: 100,
          sort_by: 'name',
          sort_order: 'asc',
        });
      return response.data;
    },
    enabled: enabled && isAuthenticated,
    staleTime: STALE_TIME,
  });
}

export function useAnnotationFacets(enabled = true) {
  const isAuthenticated = useIsAuthenticated();
  return useQuery<AnnotationFacets>({
    queryKey: [...annotationKeys.all(), 'facets'],
    queryFn: () => new ApiClientFactory().getAnnotationsClient().getFacets(),
    enabled: enabled && isAuthenticated,
    staleTime: STALE_TIME,
  });
}

export function useUsers(enabled = true) {
  const isAuthenticated = useIsAuthenticated();
  return useQuery<User[]>({
    queryKey: userKeys.list(),
    queryFn: () => new ApiClientFactory().getUsersClient().getAllUsers(),
    enabled: enabled && isAuthenticated,
    staleTime: STALE_TIME,
  });
}

export function useTypeLookups(filter: string, enabled = true) {
  const isAuthenticated = useIsAuthenticated();
  return useQuery<TypeLookup[]>({
    queryKey: typeLookupKeys.list(filter),
    queryFn: async () => {
      const types = await new ApiClientFactory()
        .getTypeLookupClient()
        .getTypeLookups({
          $filter: filter,
          limit: TYPE_LOOKUP_LIMIT,
          sort_by: 'type_value',
          sort_order: 'asc',
        });
      return types;
    },
    enabled: enabled && isAuthenticated,
    staleTime: STALE_TIME,
  });
}

/**
 * Distinct requirement/category/topic/test-type values that actually appear on
 * tests. Pass `testSetId` to scope to a single test set.
 */
export function useTestFacets(testSetId?: string, enabled = true) {
  const isAuthenticated = useIsAuthenticated();
  return useQuery<TestFacets>({
    queryKey: testKeys.facets(testSetId),
    queryFn: () =>
      new ApiClientFactory().getTestsClient().getTestFacets(testSetId),
    enabled: enabled && isAuthenticated,
    staleTime: STALE_TIME,
  });
}

/** Thin React Query wrapper around the existing TTL-cached `getPriorities` utility. */
export function usePriorities(enabled = true) {
  const isAuthenticated = useIsAuthenticated();
  return useQuery<Priority[]>({
    queryKey: ['task-priorities'],
    queryFn: () => getPriorities(),
    enabled: enabled && isAuthenticated,
    staleTime: STALE_TIME,
  });
}

/**
 * Text from the target registry by target `on`: each per-unit target's plural noun, for
 * "3 of 4 tool calls passed", and each target's description, shown on a not applicable
 * result as the hint to what it looks for.
 */
export function useMetricTargetText(): {
  unitLabels: Record<string, string>;
  targetHints: Record<string, string>;
} {
  const { data: targets } = useMetricTargets();
  return useMemo(
    () => ({
      unitLabels: Object.fromEntries(
        (targets ?? []).flatMap(t =>
          t.unit_label ? [[t.on, t.unit_label]] : []
        )
      ),
      targetHints: Object.fromEntries(
        (targets ?? []).flatMap(t =>
          t.description ? [[t.on, t.description]] : []
        )
      ),
    }),
    [targets]
  );
}

/**
 * `GET /metrics/targets`: the target registry, and the operators and special
 * fields a target condition takes.
 */
export function useMetricTargetOptions(enabled = true) {
  const isAuthenticated = useIsAuthenticated();
  return useQuery<MetricTargetOptions>({
    queryKey: metricTargetKeys.all(),
    queryFn: () =>
      new ApiClientFactory().getMetricsClient().getMetricTargetOptions(),
    enabled: enabled && isAuthenticated,
    staleTime: Infinity,
  });
}

const selectTargets = (options: MetricTargetOptions) => options.targets;

/** The metric target registry, in display order. */
export function useMetricTargets(enabled = true) {
  const isAuthenticated = useIsAuthenticated();
  // One query with useMetricTargetOptions: the same request, cached once.
  return useQuery<MetricTargetOptions, Error, MetricTargetChoice[]>({
    queryKey: metricTargetKeys.all(),
    queryFn: () =>
      new ApiClientFactory().getMetricsClient().getMetricTargetOptions(),
    enabled: enabled && isAuthenticated,
    staleTime: Infinity,
    select: selectTargets,
  });
}
