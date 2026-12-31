'use client';

import * as React from 'react';
import Alert from '@mui/material/Alert';
import AlertTitle from '@mui/material/AlertTitle';
import Box from '@mui/material/Box';
import EditableSectionCard from '@/components/common/EditableSection';
import { useNotifications } from '@/components/common/NotificationContext';
import { useCodeRunnerEnabled } from '@/contexts/FeaturesContext';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import type {
  CodeReview,
  MetricDetail,
} from '@/utils/api-client/interfaces/metric';
import {
  CODE_VERDICT,
  codeError,
  codeOf,
  codeReviewOf,
} from '@/utils/code-metric';
import { getApiErrorMessage } from '@/utils/error-utils';
import { getMetricTarget } from '@/utils/metric-targets';
import CodeFields from '../components/CodeFields';
import PythonEditor from '../components/PythonEditor';

/** What the review said, unless it found nothing. */
function CodeReviewNote({ review }: { review: CodeReview | null }) {
  if (review?.verdict === CODE_VERDICT.SUSPICIOUS) {
    return (
      <Alert severity="warning" sx={{ mb: 2 }}>
        <AlertTitle>The review found something unusual in this code</AlertTitle>
        <Box component="ul" sx={{ m: 0, pl: 2.5 }}>
          {(review.findings ?? []).map(finding => (
            <li key={`${finding.line}:${finding.reason}`}>
              {finding.line ? `Line ${finding.line}: ` : ''}
              {finding.reason}
            </li>
          ))}
        </Box>
      </Alert>
    );
  }
  if (review?.verdict === CODE_VERDICT.NOT_REVIEWED) {
    return (
      <Alert severity="info" sx={{ mb: 2 }}>
        <AlertTitle>Not reviewed</AlertTitle>
        {review.reason ? `${review.reason}. ` : ''}The metric works. Its code is
        reviewed the next time you save it.
      </Alert>
    );
  }
  return null;
}

/** The Evaluation Process card of a code metric: its code. */
export default function CodeEvaluation({
  metric,
  editable,
  onSaved,
}: {
  metric: MetricDetail;
  editable: boolean;
  onSaved: (metric: MetricDetail) => void;
}) {
  const notifications = useNotifications();
  const canRun = useCodeRunnerEnabled();
  const [saveError, setSaveError] = React.useState<string | null>(null);
  const [writing, setWriting] = React.useState(false);
  // Stable: the card calls it again whenever it changes, which would clear a new error.
  const clearError = React.useCallback(() => setSaveError(null), []);
  const target = getMetricTarget(metric);

  const handleSave = React.useCallback(
    async (code: string) => {
      const invalid = codeError(code);
      if (invalid) {
        setSaveError(invalid);
        return false;
      }
      const metricsClient = new ApiClientFactory().getMetricsClient();
      try {
        // A PUT replaces the whole config, so the target goes back with the code.
        const { warnings = [] } = await metricsClient.updateMetric(metric.id, {
          config: { ...metric.config, code },
        });
        onSaved(await metricsClient.getMetric(metric.id));
        setSaveError(null);
        notifications.show(['Code updated.', ...warnings].join(' '), {
          severity: warnings.length ? 'warning' : 'success',
          autoHideDuration: warnings.length ? 10000 : 4000,
        });
        return true;
      } catch (error) {
        setSaveError(getApiErrorMessage(error, 'Failed to update the code'));
        return false;
      }
    },
    [metric, notifications, onSaved]
  );

  return (
    <EditableSectionCard
      editable={editable}
      title="Evaluation Process"
      subtitle="Python code that runs in a sandbox, with no model"
      initialValue={codeOf(metric.config)}
      onSave={handleSave}
      onEditingChange={clearError}
      saveDisabled={writing}
    >
      {({ draft, setDraft, isEditing }) => (
        <>
          {!canRun && (
            <Alert severity="warning" sx={{ mb: 2 }}>
              This install has no code runner, so this metric can&apos;t run.
              Ask whoever runs it to turn the code runner on.
            </Alert>
          )}
          {isEditing ? (
            <CodeFields
              code={draft}
              onChange={next => {
                setSaveError(null);
                setDraft(next);
              }}
              target={target ?? { on: 'turn' }}
              showErrors
              saveError={saveError}
              onWritingChange={setWriting}
            />
          ) : (
            <>
              <CodeReviewNote review={codeReviewOf(metric.config)} />
              <PythonEditor value={codeOf(metric.config)} readOnly />
            </>
          )}
        </>
      )}
    </EditableSectionCard>
  );
}
