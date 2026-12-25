'use client';

import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Box, LinearProgress, Stack, Tooltip, Typography } from '@mui/material';
import {
  GridColDef,
  GridRenderCellParams,
  GridRowModel,
} from '@mui/x-data-grid';
import GridBadge from '@/components/common/GridBadge';
import { useNotifications } from '@/components/common/NotificationContext';
import { createRowActionsColumn } from '@/components/common/createRowActionsColumn';
import { LinkOffIcon, AutoGraphIcon } from '@/components/icons';
import LinkedEntitiesGrid from '@/components/common/LinkedEntitiesGrid';
import AssignMetricsDrawer, {
  METRIC_BADGE_COLUMNS,
  METRIC_PILL_TABS,
  metricFilterSections,
  metricRowFilter,
} from '@/components/common/AssignMetricsDrawer';
import LinkedEntitiesFilterDrawer, {
  type LinkedFilterValues,
  emptyLinkedFilters,
  hasActiveLinkedFilters,
  countActiveLinkedFilters,
} from '@/components/common/LinkedEntitiesFilterDrawer';
import { useRouter } from 'next/navigation';
import type {
  RequirementWithMetrics,
  MetricWithRelationships,
} from '@/utils/api-client/interfaces/requirement';
import type { MetricTuningAgreement } from '@/utils/api-client/interfaces/metric-tuning';
import { RequirementClient } from '@/utils/api-client/requirement-client';
import { MetricsClient } from '@/utils/api-client/metrics-client';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import { useCan } from '@/components/common/Can';
import { Capability } from '@/constants/capabilities';
import { isTunableMetric } from '@/utils/metric-tunable';
import { useAccessibilityMode } from '@/hooks/useAccessibilityMode';
import { DeleteModal } from '@/components/common/DeleteModal';
import type { UUID } from 'crypto';
import { rem } from '@/styles/theme-constants';

interface TuningSummary {
  agreement: MetricTuningAgreement;
  predatesMetric: boolean;
}

/** How a metric's tuning stands, for the Tuning column. */
function TuningCell({
  metric,
  summary,
}: {
  metric: GridRowModel;
  summary: TuningSummary | null | undefined;
}) {
  if (!isTunableMetric(metric)) {
    return (
      <Typography variant="body2" color="text.secondary">
        —
      </Typography>
    );
  }
  if (summary === undefined) {
    return (
      <Typography variant="body2" color="text.secondary">
        …
      </Typography>
    );
  }
  if (summary === null || summary.agreement.judged === 0) {
    return (
      <Typography variant="body2" color="text.secondary">
        Not tuned
      </Typography>
    );
  }
  const { accepted, judged } = summary.agreement;
  return (
    <Stack direction="row" spacing={1} alignItems="center" sx={{ height: 1 }}>
      <LinearProgress
        variant="determinate"
        value={(accepted / judged) * 100}
        color="success"
        aria-label={`${accepted} of ${judged} accepted`}
        sx={{ width: theme => theme.spacing(8), flexShrink: 0 }}
      />
      <Typography variant="body2" noWrap>
        {accepted} of {judged} accepted
      </Typography>
      {summary.predatesMetric && (
        <Tooltip title="The metric changed after the last tuning run.">
          <Box component="span">
            <GridBadge
              label="outdated"
              sx={{ bgcolor: 'warning.light', color: 'warning.contrastText' }}
            />
          </Box>
        </Tooltip>
      )}
    </Stack>
  );
}

export default function RequirementLinkedMetrics({
  requirement,
}: {
  requirement: RequirementWithMetrics;
}) {
  const router = useRouter();
  const notifications = useNotifications();
  const canEditRequirement = useCan(Capability.Requirement.UPDATE);
  const [metrics, setMetrics] = useState<MetricWithRelationships[]>(
    requirement.metrics ?? []
  );
  const [loading, setLoading] = useState(false);
  // undefined: still loading; null: no run or it failed to load.
  const [tuning, setTuning] = useState<Record<string, TuningSummary | null>>(
    {}
  );

  const tunableIds = useMemo(
    () =>
      metrics
        .filter(m => isTunableMetric(m))
        .map(m => String(m.id))
        .sort()
        .join(','),
    [metrics]
  );

  // One request per custom metric, all at once.
  useEffect(() => {
    if (!tunableIds) return;
    let cancelled = false;
    const ids = tunableIds.split(',');
    const client = new ApiClientFactory().getMetricTuningClient();
    void Promise.allSettled(ids.map(id => client.getTuningRun(id))).then(
      results => {
        if (cancelled) return;
        const next: Record<string, TuningSummary | null> = {};
        results.forEach((result, index) => {
          next[ids[index]] =
            result.status === 'fulfilled'
              ? {
                  agreement: result.value.agreement,
                  predatesMetric: result.value.predates_metric,
                }
              : null;
        });
        setTuning(next);
      }
    );
    return () => {
      cancelled = true;
    };
  }, [tunableIds]);

  const accessibilityMode = useAccessibilityMode();
  const [pendingUnassign, setPendingUnassign] = useState<string | null>(null);

  const [assignOpen, setAssignOpen] = useState(false);

  // Toolbar filter state
  const [scorePill, setScorePill] = useState('all');
  const [filterOpen, setFilterOpen] = useState(false);
  const [appliedFilters, setAppliedFilters] = useState<LinkedFilterValues>({
    backend: [],
    score_type: [],
    status: [],
  });

  const fetchLinked = useCallback(async () => {
    setLoading(true);
    try {
      const client = new RequirementClient();
      const result = await client.getRequirementWithMetrics(
        requirement.id as UUID
      );
      setMetrics(result.metrics ?? []);
    } catch {
      // keep existing
    } finally {
      setLoading(false);
    }
  }, [requirement.id]);

  // No mount fetch: `requirement.metrics` arrives with the server-rendered
  // requirement, so `fetchLinked` only re-reads after an assignment.

  const handleUnassign = useCallback(
    async (metricId: string) => {
      try {
        const client = new MetricsClient();
        await client.removeRequirementFromMetric(
          metricId as UUID,
          requirement.id as UUID
        );
        setMetrics(prev => prev.filter(m => String(m.id) !== metricId));
        notifications.show('Metric unassigned', {
          severity: 'success',
          autoHideDuration: 4000,
        });
      } catch (error) {
        notifications.show(
          error instanceof Error
            ? `Failed to unassign metric: ${error.message}`
            : 'Failed to unassign metric',
          { severity: 'error', autoHideDuration: 6000 }
        );
      }
    },
    [requirement.id, notifications]
  );

  // Linked metrics columns (with unassign action)
  const linkedColumns = useMemo<GridColDef[]>(
    () => [
      { field: 'name', headerName: 'Name', flex: 1, minWidth: 160 },
      {
        field: 'description',
        headerName: 'Description',
        flex: 2,
        minWidth: 200,
        renderCell: (params: GridRenderCellParams) => (
          <Box
            title={typeof params.value === 'string' ? params.value : ''}
            sx={{
              overflow: 'hidden',
              textOverflow: 'ellipsis',
              whiteSpace: 'nowrap',
            }}
          >
            {typeof params.value === 'string' ? params.value : '—'}
          </Box>
        ),
      },
      ...METRIC_BADGE_COLUMNS,
      // Only custom metrics can be tuned; without one these columns are all dashes.
      ...(tunableIds
        ? [
            {
              field: 'tuning',
              headerName: 'Tuning',
              width: 260,
              sortable: false,
              renderCell: (params: GridRenderCellParams) => (
                <TuningCell
                  metric={params.row}
                  summary={tuning[String(params.row.id)]}
                />
              ),
            },
            {
              field: 'overruled',
              headerName: 'Overruled in runs',
              width: 150,
              sortable: false,
              valueGetter: (_value: unknown, row: GridRowModel) =>
                tuning[String(row.id)]?.agreement.disagreements_in_runs ?? null,
              renderCell: (params: GridRenderCellParams) => (
                <Typography
                  variant="body2"
                  color={
                    typeof params.value === 'number'
                      ? 'text.primary'
                      : 'text.secondary'
                  }
                >
                  {typeof params.value === 'number' ? params.value : '—'}
                </Typography>
              ),
            },
          ]
        : []),
      createRowActionsColumn({
        canDelete: () => canEditRequirement,
        onDelete: id =>
          accessibilityMode ? setPendingUnassign(id) : handleUnassign(id),
        deleteTooltip: 'Unassign',
        deleteIcon: LinkOffIcon,
      }),
    ],
    [handleUnassign, canEditRequirement, tuning, tunableIds, accessibilityMode]
  );

  const linkedIds = useMemo(
    () => new Set(metrics.map(m => String(m.id))),
    [metrics]
  );

  const handleAssign = useCallback(
    async (chosen: { id: string | UUID }[]) => {
      const client = new MetricsClient();
      await Promise.all(
        chosen.map(metric =>
          client.addRequirementToMetric(
            metric.id as UUID,
            requirement.id as UUID
          )
        )
      );
      await fetchLinked();
    },
    [requirement.id, fetchLinked]
  );

  const filterSections = useMemo(
    () => metricFilterSections(metrics as GridRowModel[]),
    [metrics]
  );

  const rowFilter = useMemo(
    () => metricRowFilter(scorePill, appliedFilters),
    [scorePill, appliedFilters]
  );

  return (
    <>
      <LinkedEntitiesGrid
        title="Linked Metrics"
        rows={metrics as GridRowModel[]}
        columns={linkedColumns}
        loading={loading}
        getRowId={row => String(row.id)}
        onRowClick={params => router.push(`/metrics/${String(params.id)}`)}
        onAssignClick={
          canEditRequirement ? () => setAssignOpen(true) : undefined
        }
        searchPlaceholder="Search metrics…"
        rowFilter={rowFilter}
        onFilterClick={() => setFilterOpen(true)}
        hasActiveFilters={hasActiveLinkedFilters(appliedFilters)}
        activeFilterCount={countActiveLinkedFilters(appliedFilters)}
        pillTabs={METRIC_PILL_TABS}
        activePill={scorePill}
        onPillChange={setScorePill}
        emptyState={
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
            <AutoGraphIcon sx={{ fontSize: rem(32), color: 'primary.main' }} />
            <Typography
              variant="h6"
              sx={{ fontWeight: 600, color: 'primary.main' }}
            >
              No metrics assigned yet
            </Typography>
            <Typography variant="body2" color="text.secondary">
              No metrics have been assigned to this requirement yet. Click
              Assign to link a metric and start measuring this requirement.
            </Typography>
          </Box>
        }
      />

      <AssignMetricsDrawer
        open={assignOpen}
        onClose={() => setAssignOpen(false)}
        takenIds={linkedIds}
        onAssign={handleAssign}
        onCreateNew={() => router.push('/metrics/new')}
      />

      <LinkedEntitiesFilterDrawer
        open={filterOpen}
        onClose={() => setFilterOpen(false)}
        sections={filterSections}
        filters={appliedFilters}
        onApply={next =>
          setAppliedFilters(next ?? emptyLinkedFilters(filterSections))
        }
      />

      <DeleteModal
        open={pendingUnassign !== null}
        onClose={() => setPendingUnassign(null)}
        onConfirm={() => {
          if (pendingUnassign) void handleUnassign(pendingUnassign);
          setPendingUnassign(null);
        }}
        title="Remove metric from requirement?"
        message={`Unassign "${
          metrics.find(m => String(m.id) === pendingUnassign)?.name ??
          'this metric'
        }" from this requirement? You can assign it again later.`}
        confirmButtonText="Remove"
      />
    </>
  );
}
