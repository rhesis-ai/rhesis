'use client';

import * as React from 'react';
import Link from 'next/link';
import { useQuery } from '@tanstack/react-query';
import {
  Box,
  Link as MuiLink,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  Typography,
} from '@mui/material';
import { SectionCard } from '@/components/common/SectionCard';
import { useCan } from '@/components/common/Can';
import { Capability } from '@/constants/capabilities';
import { publicEnv } from '@/config/runtime-config';
import { projectKeys } from '@/constants/query-keys';
import { useIsAuthenticated } from '@/hooks/useIsAuthenticated';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import type { Project } from '@/utils/api-client/interfaces/project';
import SettingRow from '@/components/trace-settings/SettingRow';
import RetentionSelect from '@/components/trace-settings/RetentionSelect';
import SamplingSelect from '@/components/trace-settings/SamplingSelect';
import { useOrganizationTraceSettings } from '@/components/trace-settings/useOrganizationTraceSettings';
import {
  TRACE_RETENTION_DAYS_KEY,
  TRACE_SAMPLING_RATE_KEY,
  describeRetention,
  formatRetention,
  formatRate,
  positiveNumber,
  shortestRetention,
} from '@/components/trace-settings/trace-settings';

/** Enough for every project an organization has today; the list is a summary. */
const PROJECT_LIMIT = 100;

interface ProjectOverride {
  id: string;
  name: string;
  retentionDays: number | null;
  samplingRate: number | null;
}

function projectOverride(project: Project): ProjectOverride | null {
  const retentionDays = positiveNumber(
    project.attributes?.[TRACE_RETENTION_DAYS_KEY]
  );
  const samplingRate = positiveNumber(
    project.attributes?.[TRACE_SAMPLING_RATE_KEY]
  );
  if (retentionDays === null && samplingRate === null) return null;
  return {
    id: String(project.id),
    name: project.name,
    retentionDays,
    samplingRate,
  };
}

function ValueOrDefault({ value }: { value: string | null }) {
  return value !== null ? (
    <>{value}</>
  ) : (
    <Typography variant="body2" color="text.secondary">
      Default
    </Typography>
  );
}

/**
 * Trace retention and evaluation sampling for every project, plus the projects
 * that set their own.
 */
export default function OrganizationTracesForm() {
  const canUpdateOrg = useCan(Capability.Organization.UPDATE);
  const authenticated = useIsAuthenticated();
  const settings = useOrganizationTraceSettings();

  const { data: overrides = [] } = useQuery({
    queryKey: [...projectKeys.all(), 'trace-settings'],
    queryFn: async () => {
      const page = await new ApiClientFactory()
        .getProjectsClient()
        .getProjects({ limit: PROJECT_LIMIT });
      return page.data
        .map(projectOverride)
        .filter((row): row is ProjectOverride => row !== null);
    },
    enabled: authenticated,
  });

  const cap = settings.maxRetentionDays;
  const fallback = settings.defaultRetentionDays;
  // A project can't keep traces longer than its organization.
  const effectiveDays = (days: number) =>
    shortestRetention(days, settings.effectiveRetentionDays) ?? days;

  return (
    <>
      <SectionCard
        title="Trace Evaluation"
        subtitle="Defaults for every project. A project can set its own on its Traces tab."
      >
        <SettingRow
          labelId="org-trace-sampling-label"
          label="Evaluation sampling"
          description="The share of each project's traces its trace metrics judge. Every trace is still stored, and any trace can be re-scored by hand."
          divider={false}
        >
          <SamplingSelect
            labelId="org-trace-sampling-label"
            value={settings.samplingRate}
            inheritLabel="Default"
            inheritDetail="100% of traces"
            includeEvery={false}
            disabled={settings.loading || !canUpdateOrg}
            onSave={rate => settings.save({ sampling_rate: rate })}
          />
        </SettingRow>
      </SectionCard>

      <SectionCard title="Trace Retention">
        <SettingRow
          labelId="org-trace-retention-label"
          label="Keep traces for"
          description={
            <>
              Older traces in every project are deleted every night, except
              those with annotations.
              {cap !== null && (
                <>
                  {` Your plan keeps traces for up to ${formatRetention(cap)}. `}
                  <MuiLink href={`mailto:${publicEnv().supportEmail}`}>
                    Contact us
                  </MuiLink>{' '}
                  to keep them longer.
                </>
              )}
            </>
          }
          divider={false}
        >
          <RetentionSelect
            labelId="org-trace-retention-label"
            value={settings.retentionDays}
            inheritLabel="Default"
            inheritDetail={describeRetention(fallback)}
            inherited={fallback}
            ceiling={cap}
            scopeName="this organization"
            disabled={settings.loading || !canUpdateOrg}
            onSave={days => settings.save({ retention_days: days })}
          />
        </SettingRow>
      </SectionCard>

      {overrides.length > 0 && (
        <SectionCard
          title="Projects with their own settings"
          subtitle="Change these on each project's Traces tab."
        >
          <Box sx={{ overflowX: 'auto' }}>
            <Table
              size="small"
              aria-label="Projects with their own trace settings"
            >
              <TableHead>
                <TableRow>
                  <TableCell>Project</TableCell>
                  <TableCell>Keep traces for</TableCell>
                  <TableCell>Evaluation sampling</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {overrides.map(row => (
                  <TableRow key={row.id}>
                    <TableCell>
                      <Link href={`/projects/${row.id}?tab=traces`}>
                        {row.name}
                      </Link>
                    </TableCell>
                    <TableCell>
                      <ValueOrDefault
                        value={
                          row.retentionDays !== null
                            ? formatRetention(effectiveDays(row.retentionDays))
                            : null
                        }
                      />
                    </TableCell>
                    <TableCell>
                      <ValueOrDefault
                        value={
                          row.samplingRate !== null
                            ? formatRate(row.samplingRate)
                            : null
                        }
                      />
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </Box>
        </SectionCard>
      )}
    </>
  );
}
