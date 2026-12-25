'use client';

import * as React from 'react';
import { Box, Button, Typography } from '@mui/material';
import type { Project } from '@/utils/api-client/interfaces/project';
import type {
  ConditionOperatorChoice,
  MetricTargetCondition,
  SpecialFieldChoice,
} from '@/utils/api-client/interfaces/metric';
import { useNotifications } from '@/components/common/NotificationContext';
import { useMetricTargetOptions } from '@/hooks/useLookups';
import { useSpanAttributeCatalogue } from '@/hooks/useMetricTargetBuilder';
import {
  type ConditionDraft,
  conditionDraft,
  conditionFromDraft,
  conditionWords,
  fieldOptions,
} from '@/utils/metric-target-draft';
import TargetConditionList from '@/app/(protected)/metrics/components/TargetConditionList';
import { TARGET_BUTTON_SX } from '@/app/(protected)/metrics/components/target-button-sx';
import { traceMetricsConfig } from '@/app/(protected)/projects/[identifier]/components/trace-metrics-config';
import type { TraceMetricsSave } from '@/app/(protected)/projects/[identifier]/components/useTraceMetricsSave';

const NO_OPERATORS: ConditionOperatorChoice[] = [];
const NO_SPECIAL_FIELDS: SpecialFieldChoice[] = [];

interface TraceMetricsRulesProps {
  project: Project;
  /** Shared with the metric list, so saves don't overwrite each other. */
  save: TraceMetricsSave;
  disabled?: boolean;
}

/** Which production replies the project's trace metrics score: a filter on their root span. */
export default function TraceMetricsRules({
  project,
  save,
  disabled = false,
}: TraceMetricsRulesProps) {
  const filterLabelId = React.useId();
  const config = traceMetricsConfig(project.attributes);

  return (
    <Box sx={{ mt: 3, display: 'flex', flexDirection: 'column', gap: 2 }}>
      <Typography variant="body2" color="text.secondary">
        Test runs are never scored here. The filter applies to new traces.
      </Typography>
      <Box>
        <Typography
          id={filterLabelId}
          variant="body2"
          sx={{ fontWeight: 'medium', mb: 1 }}
        >
          Only score replies where
        </Typography>
        <FilterEditor
          projectId={String(project.id)}
          stored={config.filter ?? []}
          labelledBy={filterLabelId}
          disabled={disabled}
          onSave={filter => save({ filter })}
        />
      </Box>
    </Box>
  );
}

function FilterEditor({
  projectId,
  stored,
  labelledBy,
  disabled,
  onSave,
}: {
  projectId: string;
  stored: MetricTargetCondition[];
  labelledBy: string;
  disabled: boolean;
  onSave: (filter: MetricTargetCondition[]) => Promise<boolean>;
}) {
  const notifications = useNotifications();
  const { data: options } = useMetricTargetOptions();
  const { data: catalogue } = useSpanAttributeCatalogue(projectId);
  const operators = options?.operators ?? NO_OPERATORS;
  const specialFields = options?.special_fields ?? NO_SPECIAL_FIELDS;
  const choices = options?.targets;
  const fieldOptionList = React.useMemo(
    () => fieldOptions(specialFields, catalogue, choices ?? []),
    [specialFields, catalogue, choices]
  );

  const storedKey = JSON.stringify(stored);
  const [rows, setRows] = React.useState<ConditionDraft[]>(() =>
    stored.map(conditionDraft)
  );
  const [dirty, setDirty] = React.useState(false);
  const [showErrors, setShowErrors] = React.useState(false);
  const [saving, setSaving] = React.useState(false);

  React.useEffect(() => {
    setRows(stored.map(conditionDraft));
    setDirty(false);
    setShowErrors(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- storedKey stands for stored
  }, [storedKey]);

  const edit = (next: ConditionDraft[]) => {
    setRows(next);
    setDirty(true);
  };

  const save = async () => {
    const conditions = rows.map(row => conditionFromDraft(row, operators));
    if (conditions.some(c => c === null)) {
      setShowErrors(true);
      return;
    }
    setSaving(true);
    try {
      if (await onSave(conditions as MetricTargetCondition[])) {
        setDirty(false);
        notifications.show('Filter saved', { severity: 'success' });
      }
    } finally {
      setSaving(false);
    }
  };

  const empty = rows.length === 0 && (
    <Typography variant="body2" color="text.secondary">
      No filter. Every sampled turn is scored.
    </Typography>
  );
  const error = showErrors && (
    <Typography variant="body2" color="error.main" role="alert" sx={{ mt: 1 }}>
      Complete or remove the marked conditions.
    </Typography>
  );

  if (disabled) {
    return (
      <Box
        role="group"
        aria-labelledby={labelledBy}
        sx={{ display: 'flex', flexDirection: 'column', gap: 1 }}
      >
        {empty}
        {rows.map(row => (
          <Typography key={row.id} variant="body2">
            {conditionWords(row)}
          </Typography>
        ))}
      </Box>
    );
  }

  return (
    <>
      <TargetConditionList
        name={{ labelledBy }}
        conditions={rows}
        onChange={edit}
        operators={operators}
        specialFields={specialFields}
        fieldOptions={fieldOptionList}
        catalogue={catalogue}
        showErrors={showErrors}
        before={empty}
        actions={
          dirty && (
            <Button
              size="small"
              variant="contained"
              sx={TARGET_BUTTON_SX}
              onClick={() => void save()}
              disabled={saving}
            >
              Save filter
            </Button>
          )
        }
      />
      {error}
    </>
  );
}
