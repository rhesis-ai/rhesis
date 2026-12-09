'use client';

import * as React from 'react';
import { useCallback, useRef } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { Box, Button, Typography } from '@mui/material';
import { AddIcon } from '@/components/icons';
import { SectionCard } from '@/components/common/SectionCard';
import { sectionEditButtonSx } from '@/components/common/SectionCardActions';
import DetailTabNav from '@/components/common/DetailTabNav';
import DetailTabPanel from '@/components/common/DetailTabPanel';
import { Project } from '@/utils/api-client/interfaces/project';
import type { MetricDetail } from '@/utils/api-client/interfaces/metric';
import { useCan } from '@/components/common/Can';
import { Capability } from '@/constants/capabilities';
import { useOrganizationTraceSettings } from '@/components/trace-settings/useOrganizationTraceSettings';
import { formatRate } from '@/components/trace-settings/trace-settings';
import ProjectTraceMetrics, {
  type ProjectTraceMetricsHandle,
} from './ProjectTraceMetrics';
import ProjectTraceSettings, {
  projectSamplingRate,
} from './ProjectTraceSettings';
import { projectTraceMetricIds } from './project-data';
import { rem } from '@/styles/theme-constants';

/** The `section` query param of the Traces tab. */
const SECTIONS = ['metrics', 'settings'] as const;
type Section = (typeof SECTIONS)[number];
const SECTION_PARAM = 'section';

interface ProjectTracesTabProps {
  project: Project;
  onProjectUpdate: (updatedProject: Partial<Project>) => Promise<boolean>;
  initialTraceMetrics?: MetricDetail[];
}

export default function ProjectTracesTab({
  project,
  onProjectUpdate,
  initialTraceMetrics,
}: ProjectTracesTabProps) {
  const router = useRouter();
  const searchParams = useSearchParams();
  const canUpdateProject = useCan(Capability.Project.UPDATE);
  const traceMetricsRef = useRef<ProjectTraceMetricsHandle>(null);
  const org = useOrganizationTraceSettings();

  const raw = searchParams.get(SECTION_PARAM);
  const section: Section = raw === 'settings' ? 'settings' : 'metrics';
  const activeIndex = SECTIONS.indexOf(section);

  const showSection = useCallback(
    (next: Section) => {
      const params = new URLSearchParams(searchParams.toString());
      params.set(SECTION_PARAM, next);
      router.push(`?${params.toString()}`, { scroll: false });
    },
    [router, searchParams]
  );

  const metricCount = projectTraceMetricIds(project).length;
  const rate = projectSamplingRate(project) ?? org.samplingRate ?? 1;

  return (
    <>
      <DetailTabNav
        tabs={[
          {
            key: 'metrics',
            label: `Metrics (${metricCount})`,
            id: 'project-traces-tab-0',
            'aria-controls': 'project-traces-tabpanel-0',
          },
          {
            key: 'settings',
            label: 'Settings',
            id: 'project-traces-tab-1',
            'aria-controls': 'project-traces-tabpanel-1',
          },
        ]}
        activeIndex={activeIndex}
        onChange={index => showSection(SECTIONS[index])}
        aria-label="Traces sections"
        size="compact"
        tabGap={4}
      />

      <DetailTabPanel value={activeIndex} index={0} prefix="project-traces">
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
          {metricCount > 0 && (
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mt: 2 }}>
              <Typography variant="body2" color="text.secondary">
                These metrics judge {formatRate(rate)} of this project&apos;s
                traces.
              </Typography>
              <Button size="small" onClick={() => showSection('settings')}>
                Change in Settings
              </Button>
            </Box>
          )}
        </SectionCard>
      </DetailTabPanel>

      <DetailTabPanel value={activeIndex} index={1} prefix="project-traces">
        <ProjectTraceSettings
          project={project}
          onProjectUpdate={onProjectUpdate}
        />
      </DetailTabPanel>
    </>
  );
}
