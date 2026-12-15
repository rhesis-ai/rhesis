'use client';

import * as React from 'react';
import { useRef } from 'react';
import { Button } from '@mui/material';
import { AddIcon } from '@/components/icons';
import { SectionCard } from '@/components/common/SectionCard';
import { sectionEditButtonSx } from '@/components/common/SectionCardActions';
import { Project } from '@/utils/api-client/interfaces/project';
import type { MetricDetail } from '@/utils/api-client/interfaces/metric';
import { useCan } from '@/components/common/Can';
import { Capability } from '@/constants/capabilities';
import ProjectTraceMetrics, {
  type ProjectTraceMetricsHandle,
} from './ProjectTraceMetrics';
import ProjectTraceSettings from './ProjectTraceSettings';
import { rem } from '@/styles/theme-constants';

interface ProjectTracesTabProps {
  project: Project;
  onProjectUpdate: (updatedProject: Partial<Project>) => Promise<boolean>;
  initialTraceMetrics?: MetricDetail[];
}

/** The project's trace metrics, then how its traces are judged and kept. */
export default function ProjectTracesTab({
  project,
  onProjectUpdate,
  initialTraceMetrics,
}: ProjectTracesTabProps) {
  const canUpdateProject = useCan(Capability.Project.UPDATE);
  const traceMetricsRef = useRef<ProjectTraceMetricsHandle>(null);

  return (
    <>
      <SectionCard
        title="Trace Metrics"
        actions={
          canUpdateProject ? (
            <Button
              variant="outlined"
              size="small"
              startIcon={<AddIcon sx={{ fontSize: rem(20) }} />}
              onClick={() => traceMetricsRef.current?.openAddDialog()}
              sx={sectionEditButtonSx}
            >
              Add Metric
            </Button>
          ) : undefined
        }
      >
        <ProjectTraceMetrics
          ref={traceMetricsRef}
          project={project}
          onProjectUpdate={onProjectUpdate}
          initialMetrics={initialTraceMetrics}
        />
      </SectionCard>
      <ProjectTraceSettings
        project={project}
        onProjectUpdate={onProjectUpdate}
      />
    </>
  );
}
