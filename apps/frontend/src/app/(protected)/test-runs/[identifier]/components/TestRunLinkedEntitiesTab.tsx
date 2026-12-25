'use client';

import React from 'react';
import { Paper } from '@mui/material';
import type { Theme } from '@mui/material/styles';
import TestRunFilterBar, { FilterState } from './TestRunFilterBar';
import TestsTableView from './TestsTableView';
import { TestResultDetail } from '@/utils/api-client/interfaces/test-results';
import { BORDER_RADIUS, ELEVATION } from '@/styles/theme';

interface TestRunLinkedEntitiesTabProps {
  filteredTests: TestResultDetail[];
  filter: FilterState;
  onFilterChange: (filter: FilterState) => void;
  availableRequirements: Array<{
    id: string;
    name: string;
    description?: string;
    metrics: Array<{ name: string; description?: string }>;
  }>;
  availableMetrics: string[];
  availableMessageCounts?: number[];
  isDownloading: boolean;
  onDownload: () => void;
  onCompare: () => void;
  canCompare?: boolean;
  onRerun: () => void;
  isRerunning: boolean;
  canRerun: boolean;
  totalTests: number;
  testRunId: string;
  loading?: boolean;
  requirements: Array<{
    id: string;
    name: string;
    description?: string;
    metrics: Array<{ name: string; description?: string }>;
  }>;
  onTestResultUpdate: (updated: TestResultDetail) => void;
  currentUserId: string;
  currentUserName: string;
  currentUserPicture?: string;
  initialSelectedTestId?: string;
  initialDetailTab?: string;
  project?: { icon?: string; useCase?: string; name?: string };
  projectId?: string;
  projectName?: string;
  metricsSource?: string;
  hasInconclusive?: boolean;
}

export default function TestRunLinkedEntitiesTab({
  filteredTests,
  filter,
  onFilterChange,
  availableRequirements,
  availableMetrics,
  availableMessageCounts,
  isDownloading,
  onDownload,
  onCompare,
  canCompare = true,
  onRerun,
  isRerunning,
  canRerun,
  totalTests,
  testRunId,
  loading = false,
  requirements,
  onTestResultUpdate,
  currentUserId,
  currentUserName,
  currentUserPicture,
  initialSelectedTestId,
  initialDetailTab,
  project,
  projectId,
  projectName,
  metricsSource,
  hasInconclusive = false,
}: TestRunLinkedEntitiesTabProps) {
  return (
    <Paper
      elevation={0}
      sx={{
        p: '30px',
        borderRadius: BORDER_RADIUS.md,
        boxShadow: (theme: Theme) =>
          theme.palette.mode === 'light' ? ELEVATION.xs : 'none',
        border: (theme: Theme) => `1px solid ${theme.palette.greyscale.border}`,
        bgcolor: (theme: Theme) =>
          theme.palette.mode === 'light'
            ? '#ffffff'
            : theme.palette.greyscale.surface1,
        display: 'flex',
        flexDirection: 'column',
        gap: '30px',
        minWidth: 0,
      }}
    >
      <TestRunFilterBar
        filter={filter}
        onFilterChange={onFilterChange}
        availableRequirements={availableRequirements}
        availableMetrics={availableMetrics.map(name => ({ name }))}
        availableMessageCounts={availableMessageCounts}
        onDownload={onDownload}
        onCompare={onCompare}
        canCompare={canCompare}
        isDownloading={isDownloading}
        totalTests={totalTests}
        filteredTests={filteredTests.length}
        onRerun={onRerun}
        isRerunning={isRerunning}
        canRerun={canRerun}
        variant="linkedEntities"
        hideViewModeToggle
        hasInconclusive={hasInconclusive}
      />

      <TestsTableView
        tests={filteredTests}
        requirements={requirements}
        testRunId={testRunId}
        loading={loading}
        onTestResultUpdate={onTestResultUpdate}
        currentUserId={currentUserId}
        currentUserName={currentUserName}
        currentUserPicture={currentUserPicture}
        initialSelectedTestId={initialSelectedTestId}
        initialDetailTab={initialDetailTab}
        project={project}
        projectId={projectId}
        projectName={projectName}
        metricsSource={metricsSource}
        embedded
      />
    </Paper>
  );
}
