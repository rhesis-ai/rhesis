'use client';

import * as React from 'react';
import Box from '@mui/material/Box';
import Typography from '@mui/material/Typography';
import EditableSectionCard from '@/components/common/EditableSection';
import { useNotifications } from '@/components/common/NotificationContext';
import SegmentedControl, {
  type Segment,
} from '@/components/common/SegmentedControl';
import {
  JUDGE_INPUT,
  JUDGE_INPUT_CLASSES,
  JUDGE_INPUT_LABELS,
  type JudgeInputValue,
  TRACE_ONLY_CLASSES,
  judgeInputOf,
  withJudgeInput,
} from '@/constants/judge-input';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import type { MetricDetail } from '@/utils/api-client/interfaces/metric';
import { useMetricTargets } from '@/hooks/useLookups';
import { getApiErrorMessage } from '@/utils/error-utils';
import {
  fitsReferenceAnswer,
  getMetricTarget,
  getMetricTargetIcon,
  METRIC_TARGET,
} from '@/utils/metric-targets';
import ReferenceAnswerField, {
  REFERENCE_ANSWER_HINT,
  REFERENCE_ANSWER_LABEL,
} from './ReferenceAnswerField';

const HINT: Record<JudgeInputValue, string> = {
  [JUDGE_INPUT.INPUT_OUTPUT]:
    'The judge reads the input and output, with any context, metadata and tool calls.',
  [JUDGE_INPUT.TRACE]:
    'The judge reads every step as numbered spans and cites the ones its score rests on. Prompts are longer, and long text is cut.',
};

const SEGMENTS: Segment<JudgeInputValue>[] = [
  {
    value: JUDGE_INPUT.INPUT_OUTPUT,
    label: JUDGE_INPUT_LABELS[JUDGE_INPUT.INPUT_OUTPUT],
    icon: getMetricTargetIcon(METRIC_TARGET.TURN),
  },
  {
    value: JUDGE_INPUT.TRACE,
    label: JUDGE_INPUT_LABELS[JUDGE_INPUT.TRACE],
    icon: getMetricTargetIcon(METRIC_TARGET.RUN),
  },
];

interface JudgeInputFieldProps {
  value: JudgeInputValue;
  onChange: (value: JudgeInputValue) => void;
}

/** "The judge reads": the input and output, or the trace, with what that means beside it. */
export default function JudgeInputField({
  value,
  onChange,
}: JudgeInputFieldProps) {
  const id = React.useId();
  return (
    <Box data-testid="judge-input-field">
      <Typography
        id={`${id}-label`}
        variant="body1"
        sx={{ mb: 1, fontWeight: 'medium' }}
      >
        The judge reads
      </Typography>
      <Box
        sx={{
          display: 'flex',
          flexDirection: { xs: 'column', sm: 'row' },
          alignItems: { xs: 'stretch', sm: 'center' },
          gap: { xs: 1, sm: 2 },
        }}
      >
        <Box sx={{ flexShrink: 0 }}>
          <SegmentedControl
            labelledBy={`${id}-label`}
            segments={SEGMENTS}
            value={value}
            onChange={onChange}
          />
        </Box>
        <Typography
          variant="body2"
          color="text.secondary"
          aria-live="polite"
          sx={{ minWidth: 0 }}
        >
          {HINT[value]}
        </Typography>
      </Box>
    </Box>
  );
}

interface JudgeSettings {
  judgeInput: JudgeInputValue;
  groundTruthRequired: boolean;
}

interface JudgeInputSectionProps {
  metric: MetricDetail;
  editable: boolean;
  onSaved: (metric: MetricDetail) => void;
}

/** The metric page's "Judge input" card, for judges that can read the trace. */
export function JudgeInputSection({
  metric,
  editable,
  onSaved,
}: JudgeInputSectionProps) {
  const notifications = useNotifications();
  const className = metric.class_name ?? '';
  const traceOnly = TRACE_ONLY_CLASSES.includes(className);
  const { data: allTargets = [] } = useMetricTargets();
  const stored: JudgeSettings = {
    judgeInput: judgeInputOf(metric.config, className),
    groundTruthRequired: metric.ground_truth_required === true,
  };

  const handleSave = React.useCallback(
    async (draft: JudgeSettings) => {
      const metricsClient = new ApiClientFactory().getMetricsClient();
      try {
        // A PUT replaces the whole config, so the target and other settings go back too.
        await metricsClient.updateMetric(metric.id, {
          config: withJudgeInput(
            { ...(metric.config ?? {}) },
            draft.judgeInput
          ),
          ground_truth_required: draft.groundTruthRequired,
        });
        onSaved((await metricsClient.getMetric(metric.id)) as MetricDetail);
        notifications.show('Judge input updated', {
          severity: 'success',
          autoHideDuration: 4000,
        });
        return true;
      } catch (error) {
        notifications.show(
          getApiErrorMessage(error, 'Failed to update judge input'),
          { severity: 'error' }
        );
        return false;
      }
    },
    [metric.id, metric.config, notifications, onSaved]
  );

  if (!traceOnly && !JUDGE_INPUT_CLASSES.includes(className)) return null;

  return (
    <EditableSectionCard
      editable={editable && !traceOnly}
      title="Judge input"
      subtitle="What the judge reads and compares with"
      initialValue={stored}
      onSave={handleSave}
    >
      {({ draft, setDraft, isEditing }) =>
        isEditing ? (
          <>
            <JudgeInputField
              value={draft.judgeInput}
              onChange={judgeInput =>
                setDraft(prev => ({ ...prev, judgeInput }))
              }
            />
            <Box sx={{ mt: 3 }}>
              <ReferenceAnswerField
                value={draft.groundTruthRequired}
                targetFits={fitsReferenceAnswer(
                  getMetricTarget(metric)?.on ?? METRIC_TARGET.TURN,
                  allTargets
                )}
                onChange={groundTruthRequired =>
                  setDraft(prev => ({ ...prev, groundTruthRequired }))
                }
              />
            </Box>
          </>
        ) : (
          <>
            <Typography variant="body1">
              {JUDGE_INPUT_LABELS[stored.judgeInput]}
            </Typography>
            <Typography variant="body2" color="text.secondary">
              {traceOnly
                ? 'This judge always reads the trace.'
                : HINT[stored.judgeInput]}
            </Typography>
            {stored.groundTruthRequired && (
              <Box sx={{ mt: 2 }}>
                <Typography variant="body1">
                  {REFERENCE_ANSWER_LABEL}
                </Typography>
                <Typography variant="body2" color="text.secondary">
                  {REFERENCE_ANSWER_HINT}
                </Typography>
              </Box>
            )}
          </>
        )
      }
    </EditableSectionCard>
  );
}
