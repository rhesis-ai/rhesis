'use client';

import * as React from 'react';
import { SectionCard } from '@/components/common/SectionCard';
import { useCan } from '@/components/common/Can';
import { Capability } from '@/constants/capabilities';
import type { Project } from '@/utils/api-client/interfaces/project';
import SettingRow from '@/components/trace-settings/SettingRow';
import RetentionSelect from '@/components/trace-settings/RetentionSelect';
import SamplingSelect from '@/components/trace-settings/SamplingSelect';
import { useOrganizationTraceSettings } from '@/components/trace-settings/useOrganizationTraceSettings';
import {
  TRACE_RETENTION_DAYS_KEY,
  TRACE_SAMPLING_RATE_KEY,
  describeRetention,
  formatRate,
  positiveNumber,
  shortestRetention,
} from '@/components/trace-settings/trace-settings';
import ConversationQuietSetting from './ConversationQuietSetting';
import ProjectEvaluationTimeoutSetting from './ProjectEvaluationTimeoutSetting';

/** The project's own sampling rate, if it chose one. */
function projectSamplingRate(project: Project): number | null {
  return positiveNumber(project.attributes?.[TRACE_SAMPLING_RATE_KEY]);
}

/** Project attributes with `key` set to `value`, or removed when it is `null`. */
function withAttribute(
  project: Project,
  key: string,
  value: number | null
): Record<string, unknown> {
  const attributes = { ...(project.attributes || {}) };
  if (value === null) delete attributes[key];
  else attributes[key] = value;
  return attributes;
}

/** Evaluation and data settings for one project's traces, over the organization's defaults. */
export default function ProjectTraceSettings({
  project,
  onProjectUpdate,
}: {
  project: Project;
  onProjectUpdate: (update: Partial<Project>) => Promise<boolean>;
}) {
  const canUpdate = useCan(Capability.Project.UPDATE);
  const org = useOrganizationTraceSettings();

  const update = async (attributes: Record<string, unknown>) => {
    if (!(await onProjectUpdate({ attributes }))) {
      throw new Error('Could not save the setting');
    }
  };

  const orgRetention = org.effectiveRetentionDays;
  const orgRate = org.samplingRate ?? 1;
  const projectName = project.name || 'this project';

  return (
    <>
      <SectionCard title="Metric Evaluation">
        <SettingRow
          labelId="project-evaluation-timeout-label"
          label="Evaluation timeout"
          description="The time budget for local metric evaluation, including judge requests and retries"
          divider={false}
        >
          <ProjectEvaluationTimeoutSetting
            project={project}
            onProjectUpdate={onProjectUpdate}
            disabled={org.loading || !canUpdate}
            labelId="project-evaluation-timeout-label"
            defaultSeconds={org.evaluationDefaultSeconds}
            maxSeconds={org.maxEvaluationSeconds}
          />
        </SettingRow>
      </SectionCard>
      <SectionCard title="Trace Evaluation">
        <SettingRow
          labelId="project-trace-sampling-label"
          label="Evaluation sampling"
          description={`The share of this project's traces its trace metrics judge. Every trace is still stored, and any trace can be re-scored by hand.`}
        >
          <SamplingSelect
            labelId="project-trace-sampling-label"
            value={projectSamplingRate(project)}
            inheritLabel="Organization default"
            inheritDetail={`${formatRate(orgRate)} of traces`}
            includeEvery
            disabled={!canUpdate}
            onSave={rate =>
              update(withAttribute(project, TRACE_SAMPLING_RATE_KEY, rate))
            }
          />
        </SettingRow>
        <SettingRow
          labelId="project-conversation-quiet-label"
          label="Conversation ends after"
          description={
            <>
              Per-conversation metrics run once no new turn has arrived for this
              long.
              {org.quietDefaultMinutes !== null &&
                ` Empty keeps the default of ${org.quietDefaultMinutes} ${org.quietDefaultMinutes === 1 ? 'minute' : 'minutes'}.`}{' '}
              An app can end a conversation sooner with{' '}
              <code>end_conversation()</code> in the SDK.
            </>
          }
          divider={false}
        >
          <ConversationQuietSetting
            project={project}
            onProjectUpdate={onProjectUpdate}
            disabled={!canUpdate}
            labelId="project-conversation-quiet-label"
            defaultMinutes={org.quietDefaultMinutes}
          />
        </SettingRow>
      </SectionCard>

      <SectionCard title="Trace Retention">
        <SettingRow
          labelId="project-trace-retention-label"
          label="Keep traces for"
          description={`Older traces in this project are deleted every night, except those with annotations. They are never kept longer than the organization keeps them, and the default follows the organization.`}
          divider={false}
        >
          <RetentionSelect
            labelId="project-trace-retention-label"
            value={positiveNumber(
              project.attributes?.[TRACE_RETENTION_DAYS_KEY]
            )}
            inheritLabel="Organization default"
            inheritDetail={describeRetention(orgRetention)}
            inherited={orgRetention}
            ceiling={shortestRetention(orgRetention, org.maxRetentionDays)}
            projectId={String(project.id)}
            scopeName={projectName}
            disabled={org.loading || !canUpdate}
            onSave={days =>
              update(withAttribute(project, TRACE_RETENTION_DAYS_KEY, days))
            }
          />
        </SettingRow>
      </SectionCard>
    </>
  );
}
