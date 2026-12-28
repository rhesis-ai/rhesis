'use client';

import React, { useCallback, useEffect, useMemo, useState } from 'react';
import type {
  GridColDef,
  GridRenderCellParams,
  GridRowModel,
} from '@mui/x-data-grid';
import GridBadge from '@/components/common/GridBadge';
import AssignEntityDrawer from '@/components/common/AssignEntityDrawer';
import LinkedEntitiesFilterDrawer, {
  type LinkedFilterSectionConfig,
  type LinkedFilterValues,
  countActiveLinkedFilters,
  emptyLinkedFilters,
  hasActiveLinkedFilters,
} from '@/components/common/LinkedEntitiesFilterDrawer';
import type { ToolbarPillTab } from '@/components/common/GridToolbar';
import type { MetricDetail } from '@/utils/api-client/interfaces/metric';
import type { Status } from '@/utils/api-client/interfaces/status';
import { MetricsClient } from '@/utils/api-client/metrics-client';

export const METRIC_PILL_TABS: ToolbarPillTab[] = [
  { label: 'All', value: 'all' },
  { label: 'Numeric', value: 'numeric' },
  { label: 'Categorical', value: 'categorical' },
];

const ALL_PILL = 'all';

function backendOf(row: GridRowModel): string {
  return (row.backend_type as { type_value?: string } | null)?.type_value ?? '';
}

function scoreTypeOf(row: GridRowModel): string {
  return typeof row.score_type === 'string' ? row.score_type : '';
}

function statusOf(row: GridRowModel): string {
  return (row.status as Status | null | undefined)?.name ?? '';
}

function badgeCell(params: GridRenderCellParams) {
  return typeof params.value === 'string' && params.value ? (
    <GridBadge size="detail" label={params.value} />
  ) : null;
}

/** The Backend and Score Type columns every metric grid shows. */
export const METRIC_BADGE_COLUMNS: GridColDef[] = [
  {
    field: 'backend',
    headerName: 'Backend',
    width: 130,
    valueGetter: (_value: unknown, row: GridRowModel) => backendOf(row),
    renderCell: badgeCell,
  },
  {
    field: 'score_type',
    headerName: 'Score Type',
    width: 130,
    renderCell: badgeCell,
  },
];

const DRAWER_COLUMNS: GridColDef[] = [
  { field: 'name', headerName: 'Name', flex: 1, minWidth: 160 },
  { field: 'description', headerName: 'Description', flex: 2, minWidth: 200 },
  ...METRIC_BADGE_COLUMNS,
];

/** A row filter for metric grids: the score type pill, then the filter drawer's choices. */
export function metricRowFilter(pill: string, filters: LinkedFilterValues) {
  return (row: GridRowModel): boolean => {
    const scoreType = scoreTypeOf(row);
    if (pill !== ALL_PILL && scoreType !== pill) return false;
    const pass = (key: string, value: string) => {
      const chosen = filters[key] ?? [];
      return chosen.length === 0 || chosen.includes(value);
    };
    return (
      pass('backend', backendOf(row)) &&
      pass('score_type', scoreType) &&
      pass('status', statusOf(row))
    );
  };
}

function distinct(values: string[]): string[] {
  return Array.from(new Set(values.filter(Boolean))).sort();
}

/** Backend, Score Type and Status filter sections, from the rows a grid shows. */
export function metricFilterSections(
  rows: GridRowModel[]
): LinkedFilterSectionConfig[] {
  return [
    {
      key: 'backend',
      title: 'Backend',
      options: distinct(rows.map(backendOf)).map(value => ({
        value,
        label: value,
      })),
    },
    {
      key: 'score_type',
      title: 'Score Type',
      options: distinct(rows.map(scoreTypeOf)).map(value => ({
        value,
        label: value.charAt(0).toUpperCase() + value.slice(1),
      })),
    },
    {
      key: 'status',
      title: 'Status',
      options: distinct(rows.map(statusOf)).map(value => ({
        value,
        label: value,
      })),
    },
  ];
}

const NO_FILTERS: LinkedFilterValues = {
  backend: [],
  score_type: [],
  status: [],
};

export interface AssignMetricsDrawerProps {
  open: boolean;
  onClose: () => void;
  /** Ids of metrics already assigned, left out of the list. */
  takenIds: ReadonlySet<string>;
  /** Called with the chosen metrics; the drawer closes when it resolves. */
  onAssign: (metrics: MetricDetail[]) => Promise<void>;
  onCreateNew?: () => void;
  createNewLabel?: string;
}

/**
 * Pick project metrics to assign: the metric grid with score type pills, search and a
 * filter drawer. Used by the requirement page and the test page.
 */
export default function AssignMetricsDrawer({
  open,
  onClose,
  takenIds,
  onAssign,
  onCreateNew,
  createNewLabel = 'Create new metric',
}: AssignMetricsDrawerProps) {
  const [metrics, setMetrics] = useState<MetricDetail[]>([]);
  const [loading, setLoading] = useState(false);
  const [pill, setPill] = useState(ALL_PILL);
  const [filterOpen, setFilterOpen] = useState(false);
  const [filters, setFilters] = useState<LinkedFilterValues>(NO_FILTERS);

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setPill(ALL_PILL);
    setFilters(NO_FILTERS);
    setLoading(true);
    new MetricsClient()
      .getAllMetrics()
      .then(result => {
        if (!cancelled) setMetrics(result);
      })
      .catch(() => {
        if (!cancelled) setMetrics([]);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open]);

  const available: GridRowModel[] = useMemo(
    () => metrics.filter(m => !takenIds.has(String(m.id))),
    [metrics, takenIds]
  );
  const sections = useMemo(() => metricFilterSections(available), [available]);
  const rowFilter = useMemo(
    () => metricRowFilter(pill, filters),
    [pill, filters]
  );

  const handleAssign = useCallback(
    async (ids: string[]) => {
      const chosen = new Set(ids);
      await onAssign(metrics.filter(m => chosen.has(String(m.id))));
      onClose();
    },
    [metrics, onAssign, onClose]
  );

  return (
    <>
      <AssignEntityDrawer
        open={open}
        onClose={onClose}
        title="Assign Metric"
        rows={available}
        columns={DRAWER_COLUMNS}
        loading={loading}
        getRowId={row => String(row.id)}
        onAssign={handleAssign}
        searchPlaceholder="Search metrics…"
        rowFilter={rowFilter}
        pillTabs={METRIC_PILL_TABS}
        activePill={pill}
        onPillChange={setPill}
        onFilterClick={() => setFilterOpen(true)}
        hasActiveFilters={hasActiveLinkedFilters(filters)}
        activeFilterCount={countActiveLinkedFilters(filters)}
        onCreateNew={onCreateNew}
        createNewLabel={createNewLabel}
      />
      <LinkedEntitiesFilterDrawer
        open={filterOpen}
        onClose={() => setFilterOpen(false)}
        sections={sections}
        filters={filters}
        onApply={next => setFilters(next ?? emptyLinkedFilters(sections))}
      />
    </>
  );
}
