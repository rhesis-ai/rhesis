'use client';

import * as React from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useRouter } from 'next/navigation';
import { Alert, Box } from '@mui/material';
import DetailTabNav from '@/components/common/DetailTabNav';
import { useNotifications } from '@/components/common/NotificationContext';
import { SectionCard } from '@/components/common/SectionCard';
import {
  SectionEditButton,
  SectionSaveCancelActions,
} from '@/components/common/SectionCardActions';
import { testKeys } from '@/constants/query-keys';
import { useFiles } from '@/hooks/useFiles';
import { useIsAuthenticated } from '@/hooks/useIsAuthenticated';
import { EntityType } from '@/types/entity-type';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import type { TestDetail } from '@/utils/api-client/interfaces/tests';
import { saveTestSpec, specOfTest } from '@/utils/api-client/test-spec-api';
import { isUser, placesOf, specProblems } from '@/utils/test-spec';
import {
  type ConfigDraft,
  callsAreValid,
  configDraft,
  draftKey,
  parsedParameters,
  specOfDraft,
} from './config-draft';
import EvaluationTab from './EvaluationTab';
import MessagesTab from './MessagesTab';
import ParametersTab from './ParametersTab';
import SimulationTab from './SimulationTab';
import { SPEC_COPY } from './strings';

const TABS = [
  { key: 'messages', label: SPEC_COPY.MESSAGES },
  { key: 'simulation', label: SPEC_COPY.SIMULATION },
  { key: 'evaluation', label: SPEC_COPY.EVALUATION },
  { key: 'parameters', label: SPEC_COPY.PARAMETERS },
] as const;

const TAB = { MESSAGES: 0, SIMULATION: 1, EVALUATION: 2, PARAMETERS: 3 };

interface TestConfigurationCardProps {
  test: TestDetail;
  /** The caller may update the test. */
  editable: boolean;
  onUpdate?: () => void;
  /** The endpoint picked to run it can't take message history. */
  historyRefused?: boolean;
}

/** The tab a problem from `specProblems` belongs on. */
function tabOf(problem: string): number {
  if (problem.startsWith('simulation')) return TAB.SIMULATION;
  if (problem.startsWith('expect') || problem.startsWith('metrics')) {
    return TAB.EVALUATION;
  }
  return TAB.MESSAGES;
}

/** A problem as the SDK words it, with messages and replies named as the tabs name them. */
function readable(problem: string, draft: ConfigDraft): string {
  const messages = draft.messages.map(m => m.message);
  const places = placesOf(messages);
  return problem
    .replace(/messages\[(\d+)\](\.\w+)?/g, (_m, i: string) => {
      const index = Number(i);
      const message = messages[index];
      if (!message) return SPEC_COPY.MESSAGES;
      return isUser(message)
        ? SPEC_COPY.MESSAGE(places[index])
        : `${SPEC_COPY.WRITTEN_REPLY} (${SPEC_COPY.MESSAGE(places[index])})`;
    })
    .replace(/expect\.replies\[(\d+)\]/g, (_m, i: string) =>
      SPEC_COPY.REPLY(Number(i))
    )
    .replace(/simulation\.goal/g, SPEC_COPY.GOAL);
}

function attachedIdsOf(test: TestDetail): string[] {
  return (
    test.attached_metric_ids ??
    test.attached_metrics?.map(m => m.id) ??
    []
  ).map(String);
}

/**
 * The test's messages, simulation, evaluation and parameters, as four tabs with one
 * Edit and one Save.
 */
export default function TestConfigurationCard({
  test,
  editable,
  onUpdate,
  historyRefused = false,
}: TestConfigurationCardProps) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const notifications = useNotifications();
  const isAuthenticated = useIsAuthenticated();
  const [activeTab, setActiveTab] = React.useState(0);
  const [isEditing, setIsEditing] = React.useState(false);
  const [isSaving, setIsSaving] = React.useState(false);
  const [showErrors, setShowErrors] = React.useState(false);
  const [problems, setProblems] = React.useState<string[]>([]);
  const { files, isLoading: filesLoading } = useFiles({
    entityId: test.id,
    entityType: EntityType.TEST,
  });

  const evaluationKey = [...testKeys.detail(test.id), 'evaluation'];
  const evaluation = useQuery({
    queryKey: evaluationKey,
    queryFn: () =>
      new ApiClientFactory().getTestsClient().getTestEvaluation(test.id),
    enabled: isAuthenticated,
    retry: false,
  });

  const spec = specOfTest(test);
  const attachedIds = attachedIdsOf(test);
  const sourceKey = JSON.stringify([spec, attachedIds, test.test_parameters]);
  // Keyed on what the test says, so message keys stay put between renders.
  const initialDraft = React.useMemo(
    () => configDraft(spec, attachedIds, test.test_parameters),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- sourceKey stands for its parts
    [sourceKey]
  );
  const [draft, setDraft] = React.useState<ConfigDraft>(initialDraft);
  React.useEffect(() => {
    if (!isEditing) setDraft(initialDraft);
  }, [initialDraft, isEditing]);

  const startEditing = React.useCallback(() => {
    setDraft(initialDraft);
    setIsEditing(true);
  }, [initialDraft]);

  const stopEditing = () => {
    setIsEditing(false);
    setShowErrors(false);
    setProblems([]);
  };

  const handleCancel = () => {
    setDraft(initialDraft);
    stopEditing();
  };

  // Editing was taken away: close the form.
  React.useEffect(() => {
    if (!editable && isEditing) {
      setIsEditing(false);
      setDraft(initialDraft);
    }
  }, [editable, isEditing, initialDraft]);

  const dirty = draftKey(draft) !== draftKey(initialDraft);

  const refuse = (found: string[]) => {
    setShowErrors(true);
    setProblems(found);
    if (found.length) setActiveTab(tabOf(found[0]));
    notifications.show(SPEC_COPY.FIX_ERRORS, {
      severity: 'error',
      autoHideDuration: 4000,
    });
  };

  const handleSave = async () => {
    if (!dirty || isSaving) return;
    const next = specOfDraft(draft);
    // A file deleted from the test leaves no id on a message.
    if (!filesLoading) {
      const known = new Set(files.map(file => String(file.id)));
      next.messages = next.messages.map(message =>
        message.files
          ? { ...message, files: message.files.filter(id => known.has(id)) }
          : message
      );
    }
    const parameters = parsedParameters(draft.parameters);
    const found = specProblems(next);
    if (found.length || !callsAreValid(draft) || parameters === undefined) {
      if (parameters === undefined && !found.length) {
        setActiveTab(TAB.PARAMETERS);
      }
      refuse(found);
      return;
    }
    setIsSaving(true);
    try {
      await saveTestSpec(test.id, next, { test_parameters: parameters });
      const before = new Set(attachedIds);
      const after = new Set(draft.attachedIds);
      const client = new ApiClientFactory().getTestsClient();
      await Promise.all([
        ...draft.attachedIds
          .filter(id => !before.has(id))
          .map(id => client.attachMetric(test.id, id)),
        ...attachedIds
          .filter(id => !after.has(id))
          .map(id => client.detachMetric(test.id, id)),
      ]);
    } catch (error) {
      notifications.show(
        error instanceof Error ? error.message : SPEC_COPY.SAVE_FAILED,
        { severity: 'error', autoHideDuration: 6000 }
      );
      setIsSaving(false);
      return;
    }
    setIsSaving(false);
    stopEditing();
    await queryClient.invalidateQueries({ queryKey: testKeys.detail(test.id) });
    notifications.show(SPEC_COPY.SAVED, {
      severity: 'success',
      autoHideDuration: 4000,
    });
    onUpdate?.();
    router.refresh();
  };

  const actions = isEditing ? (
    <SectionSaveCancelActions
      onSave={handleSave}
      onCancel={handleCancel}
      isSaving={isSaving}
      saveDisabled={!dirty}
    />
  ) : editable ? (
    <SectionEditButton onClick={startEditing} />
  ) : undefined;

  const tabProps = { draft, setDraft, isEditing, showErrors };
  const navTabs = TABS.map((tab, index) => ({
    ...tab,
    id: `test-config-tab-${test.id}-${index}`,
    'aria-controls': `test-config-panel-${test.id}-${index}`,
  }));

  return (
    <SectionCard title={SPEC_COPY.TITLE} actions={actions}>
      <DetailTabNav
        tabs={navTabs}
        activeIndex={activeTab}
        onChange={setActiveTab}
        aria-label={SPEC_COPY.TITLE}
        size="compact"
        tabGap={4}
      />
      <Box
        role="tabpanel"
        id={navTabs[activeTab]['aria-controls']}
        aria-labelledby={navTabs[activeTab].id}
        sx={{ pt: 3, display: 'flex', flexDirection: 'column', gap: 2 }}
      >
        {isEditing && problems.length > 0 && (
          <Alert severity="error">
            <Box component="ul" sx={{ m: 0, pl: 2 }}>
              {problems.map(problem => (
                <li key={problem}>{readable(problem, draft)}</li>
              ))}
            </Box>
          </Alert>
        )}
        {activeTab === TAB.MESSAGES && (
          <MessagesTab
            {...tabProps}
            testId={test.id}
            editable={editable}
            historyRefused={historyRefused}
            files={files}
          />
        )}
        {activeTab === TAB.SIMULATION && (
          <SimulationTab
            {...tabProps}
            editable={editable}
            startEditing={startEditing}
          />
        )}
        {activeTab === TAB.EVALUATION && (
          <EvaluationTab
            {...tabProps}
            testId={test.id}
            entries={evaluation.data}
            entriesFailed={evaluation.isError}
            attachedMetrics={test.attached_metrics ?? []}
            interpretable={!!spec.simulation?.goal}
          />
        )}
        {activeTab === TAB.PARAMETERS && (
          <ParametersTab {...tabProps} testId={test.id} />
        )}
      </Box>
    </SectionCard>
  );
}
