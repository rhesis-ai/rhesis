'use client';

import * as React from 'react';
import {
  Box,
  Button,
  InputAdornment,
  TextField,
  Typography,
} from '@mui/material';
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
import {
  FULL_SAMPLING_PERCENT,
  samplingPercent,
  samplingRateFromPercent,
  traceMetricsConfig,
} from '@/app/(protected)/projects/[identifier]/components/trace-metrics-config';
import type { TraceMetricsSave } from '@/app/(protected)/projects/[identifier]/components/useTraceMetricsSave';

const NO_OPERATORS: ConditionOperatorChoice[] = [];
const NO_SPECIAL_FIELDS: SpecialFieldChoice[] = [];

interface TraceMetricsRulesProps {
  project: Project;
  /** Shared with the metric list, so saves don't overwrite each other. */
  save: TraceMetricsSave;
  disabled?: boolean;
}

/** Which production traces the project's trace metrics score: a sampled share, and a filter. */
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
        Test runs are never scored here. Sampling and the filter apply to new
        traces.
      </Typography>
      <SamplingField
        stored={String(samplingPercent(config))}
        disabled={disabled}
        onSave={rate => save({ sampling_rate: rate })}
      />
      <Box>
        <Typography
          id={filterLabelId}
          variant="body2"
          sx={{ fontWeight: 'medium', mb: 1 }}
        >
          Only score turns where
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

function SamplingField({
  stored,
  disabled,
  onSave,
}: {
  stored: string;
  disabled: boolean;
  onSave: (rate: number) => Promise<boolean>;
}) {
  const notifications = useNotifications();
  const [value, setValue] = React.useState(stored);
  React.useEffect(() => setValue(stored), [stored]);
  const rate = samplingRateFromPercent(value);
  const invalid = rate === null;

  const save = async () => {
    if (rate === null || value === stored) return;
    if (await onSave(rate)) {
      notifications.show('Sampling saved', { severity: 'success' });
    } else {
      setValue(stored);
    }
  };

  return (
    <TextField
      label="Score this share of traces"
      type="number"
      size="small"
      value={value}
      disabled={disabled}
      onChange={event => setValue(event.target.value)}
      onBlur={() => void save()}
      error={invalid}
      helperText={
        invalid
          ? `A whole number from 0 to ${FULL_SAMPLING_PERCENT}.`
          : 'Chosen per trace, so a conversation is scored in full or not at all.'
      }
      slotProps={{
        htmlInput: { min: 0, max: FULL_SAMPLING_PERCENT, step: 1 },
        input: {
          endAdornment: <InputAdornment position="end">%</InputAdornment>,
        },
      }}
      sx={{ maxWidth: theme => theme.spacing(60) }}
      fullWidth
    />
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
