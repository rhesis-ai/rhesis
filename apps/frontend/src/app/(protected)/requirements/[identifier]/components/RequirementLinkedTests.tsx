'use client';

import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Box, Typography } from '@mui/material';
import {
  GridColDef,
  GridRenderCellParams,
  GridRowModel,
} from '@mui/x-data-grid';
import GridBadge from '@/components/common/GridBadge';
import LinkedEntitiesGrid from '@/components/common/LinkedEntitiesGrid';
import { useNotifications } from '@/components/common/NotificationContext';
import LinkedEntitiesFilterDrawer, {
  type LinkedFilterSectionConfig,
  type LinkedFilterValues,
  countActiveLinkedFilters,
  emptyLinkedFilters,
  hasActiveLinkedFilters,
} from '@/components/common/LinkedEntitiesFilterDrawer';
import { DescriptionIcon, ErrorIcon } from '@/components/icons';
import { useRouter } from 'next/navigation';
import type { RequirementWithMetrics } from '@/utils/api-client/interfaces/requirement';
import type { TestDetail } from '@/utils/api-client/interfaces/tests';
import { useQuery } from '@tanstack/react-query';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import { useIsAuthenticated } from '@/hooks/useIsAuthenticated';
import { requirementKeys } from '@/constants/query-keys';
import { fetchRequirementLinkedTests } from './linked-tests';
import { rem } from '@/styles/theme-constants';

const EMPTY_TESTS: TestDetail[] = [];
const SIMULATION_KEY = 'simulation';
const FILTER_SECTIONS: LinkedFilterSectionConfig[] = [
  {
    key: SIMULATION_KEY,
    title: SIMULATION_FILTER_TITLE,
    options: SIMULATION_FILTER_OPTIONS,
  },
];
import {
  getTestDisplayContent,
  renderTestContentCell,
} from '@/app/(protected)/tests/components/test-grid-helpers';
import {
  SIMULATION_FILTER_OPTIONS,
  SIMULATION_FILTER_TITLE,
  simulationFilterValue,
} from '@/constants/test-facets';
import { specOfTest } from '@/utils/api-client/test-spec-api';
import { hasSimulation } from '@/utils/test-spec';
import { formatTopic } from '@/utils/topic-path';

interface RequirementLinkedTestsProps {
  requirement: RequirementWithMetrics;
  /** Server-prefetched rows; when present the grid renders without a fetch. */
  initialTests?: TestDetail[];
}

export default function RequirementLinkedTests({
  requirement,
  initialTests,
}: RequirementLinkedTestsProps) {
  const router = useRouter();
  const notifications = useNotifications();
  const isAuthenticated = useIsAuthenticated();
  const [filterOpen, setFilterOpen] = useState(false);
  const [filters, setFilters] = useState<LinkedFilterValues>(() =>
    emptyLinkedFilters(FILTER_SECTIONS)
  );

  const requirementId = String(requirement.id);
  const {
    data,
    isLoading: loading,
    error,
  } = useQuery({
    queryKey: [...requirementKeys.detail(requirementId), 'linked-tests'],
    queryFn: () =>
      fetchRequirementLinkedTests(new ApiClientFactory(), requirementId),
    enabled: isAuthenticated,
    initialData: initialTests,
  });
  const tests = error ? EMPTY_TESTS : (data ?? EMPTY_TESTS);
  const loadError = !!error;

  useEffect(() => {
    if (!error) return;
    notifications.show(
      error instanceof Error
        ? `Failed to load linked tests: ${error.message}`
        : 'Failed to load linked tests',
      { severity: 'error', autoHideDuration: 6000 }
    );
  }, [error, notifications]);

  const rows = useMemo<GridRowModel[]>(
    () =>
      tests.map(test => ({
        ...test,
        // LinkedEntitiesGrid search matches `name` / `description`
        name: getTestDisplayContent(test),
      })),
    [tests]
  );

  const linkedColumns = useMemo<GridColDef[]>(
    () => [
      {
        field: 'content',
        headerName: 'Content',
        flex: 2,
        minWidth: 200,
        valueGetter: (_value: unknown, row: TestDetail) =>
          getTestDisplayContent(row),
        renderCell: renderTestContentCell,
      },
      {
        field: 'topic',
        headerName: 'Topic',
        width: 140,
        valueGetter: (_value: unknown, row: TestDetail) =>
          formatTopic(row.topic),
        renderCell: (params: GridRenderCellParams) =>
          typeof params.value === 'string' && params.value ? (
            <GridBadge size="detail" label={params.value} />
          ) : null,
      },
    ],
    []
  );

  const rowFilter = useCallback(
    (row: GridRowModel) => {
      const wanted = (filters[SIMULATION_KEY] ?? []).map(simulationFilterValue);
      if (wanted.length === 0) return true;
      return wanted.includes(hasSimulation(specOfTest(row as TestDetail)));
    },
    [filters]
  );

  return (
    <>
      <LinkedEntitiesGrid
        title="Linked Tests"
        rows={rows}
        columns={linkedColumns}
        loading={loading}
        getRowId={row => String(row.id)}
        onRowClick={params => router.push(`/tests/${String(params.id)}`)}
        searchPlaceholder="Search tests…"
        rowFilter={rowFilter}
        onFilterClick={() => setFilterOpen(true)}
        hasActiveFilters={hasActiveLinkedFilters(filters)}
        activeFilterCount={countActiveLinkedFilters(filters)}
        emptyState={
          loadError ? (
            <Box
              sx={{
                display: 'flex',
                flexDirection: 'column',
                alignItems: 'center',
                py: 5,
                gap: 2,
                textAlign: 'center',
              }}
            >
              <ErrorIcon sx={{ fontSize: rem(32), color: 'error.main' }} />
              <Typography
                variant="h6"
                sx={{ fontWeight: 600, color: 'primary.main' }}
              >
                Couldn't load linked tests
              </Typography>
              <Typography variant="body2" color="text.secondary">
                Something went wrong while loading tests for this requirement.
                Try refreshing the page.
              </Typography>
            </Box>
          ) : (
            <Box
              sx={{
                display: 'flex',
                flexDirection: 'column',
                alignItems: 'center',
                py: 5,
                gap: 2,
                textAlign: 'center',
              }}
            >
              <DescriptionIcon
                sx={{ fontSize: rem(32), color: 'primary.main' }}
              />
              <Typography
                variant="h6"
                sx={{ fontWeight: 600, color: 'primary.main' }}
              >
                No tests linked yet
              </Typography>
              <Typography variant="body2" color="text.secondary">
                No tests have this requirement assigned yet. Assign this
                requirement when creating or editing a test to see it here.
              </Typography>
            </Box>
          )
        }
      />
      <LinkedEntitiesFilterDrawer
        open={filterOpen}
        onClose={() => setFilterOpen(false)}
        sections={FILTER_SECTIONS}
        filters={filters}
        onApply={next =>
          setFilters(next ?? emptyLinkedFilters(FILTER_SECTIONS))
        }
      />
    </>
  );
}
