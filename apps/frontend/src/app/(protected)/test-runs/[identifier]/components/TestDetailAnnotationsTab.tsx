'use client';

import React, { useEffect, useMemo, useRef, useState } from 'react';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import { TestResultDetail } from '@/utils/api-client/interfaces/test-results';
import { ANNOTATION_ENTITY_TYPES } from '@/utils/api-client/interfaces/annotation';
import AnnotationsPanel from '@/components/annotations/AnnotationsPanel';
import { useCan } from '@/components/common/Can';
import { Capability } from '@/constants/capabilities';
import {
  automatedMetricsPassed,
  hasConflictingAnnotation,
  ranWithoutMetrics,
} from '@/utils/test-result-status';
import {
  automatedStatusOf,
  automatedVerdicts,
  NOT_APPLICABLE_LABEL,
  STATUS_LABEL,
} from '@/constants/outcomes';
import type { MentionOption } from '@/components/common/MentionTextInput';
import AnnotationDrawer from '@/components/annotations/AnnotationDrawer';

interface TestDetailAnnotationsTabProps {
  test: TestResultDetail;
  onTestResultUpdate: (updatedTest: TestResultDetail) => void;
  currentUserId: string;
  initialComment?: string;
  initialStatus?: 'passed' | 'failed';
  onCommentUsed?: () => void;
  mentionableMetrics?: MentionOption[];
  mentionableTurns?: MentionOption[];
}

/**
 * The annotations tab for a test result: works out the automated verdict and
 * owns the create drawer, then hands the list to the shared panel.
 */
export default function TestDetailAnnotationsTab({
  test,
  onTestResultUpdate,
  currentUserId,
  initialComment = '',
  initialStatus,
  onCommentUsed,
  mentionableMetrics = [],
  mentionableTurns = [],
}: TestDetailAnnotationsTabProps) {
  const canCreate = useCan(Capability.Annotation.CREATE);
  const [createOpen, setCreateOpen] = useState(false);

  // Held in a ref so a parent reset does not clear what the drawer opened with.
  const pendingCommentRef = useRef<{
    comment: string;
    status?: 'passed' | 'failed';
  } | null>(null);

  useEffect(() => {
    if (!initialComment) return;
    pendingCommentRef.current = {
      comment: initialComment,
      status: initialStatus,
    };
    setCreateOpen(true);
    onCommentUsed?.();
  }, [initialComment, initialStatus, onCommentUsed]);

  /**
   * Each metric is read at its automated value -- `override.original_value`
   * when an annotation already flipped it -- or this would compare the human
   * verdict against a number a human had already moved.
   */
  const automatedStatus = useMemo(() => {
    if (ranWithoutMetrics(test)) {
      return {
        passed: false,
        status: 'Inconclusive' as const,
        label: STATUS_LABEL.Inconclusive,
      };
    }
    const verdicts = automatedVerdicts(test.test_metrics?.metrics);
    const passed = verdicts.filter(Boolean).length;
    const total = verdicts.length;
    if (total === 0 && Object.keys(test.test_metrics?.metrics ?? {}).length) {
      return {
        passed: false,
        status: 'Inconclusive' as const,
        label: NOT_APPLICABLE_LABEL,
      };
    }
    const status = automatedStatusOf(test.test_metrics?.metrics) ?? 'Fail';
    return {
      passed: status === 'Pass',
      status,
      label: STATUS_LABEL[status],
      count: `${passed}/${total}`,
    };
  }, [test]);

  const refreshParent = async () => {
    const updated = await new ApiClientFactory()
      .getTestResultsClient()
      .getTestResult(test.id);
    onTestResultUpdate(updated);
  };

  return (
    <>
      <AnnotationsPanel
        entityType={ANNOTATION_ENTITY_TYPES.TEST_RESULT}
        entityId={test.id}
        automatedStatus={automatedStatus}
        currentUserId={currentUserId}
        hasConflict={hasConflictingAnnotation(test)}
        onCreate={canCreate ? () => setCreateOpen(true) : undefined}
        onChanged={() => void refreshParent()}
      />
      <AnnotationDrawer
        open={createOpen}
        onClose={() => {
          pendingCommentRef.current = null;
          setCreateOpen(false);
        }}
        entityType={ANNOTATION_ENTITY_TYPES.TEST_RESULT}
        entityId={test.id}
        onSaved={refreshParent}
        initialComment={pendingCommentRef.current?.comment}
        initialStatus={pendingCommentRef.current?.status}
        initialRequirement={test.test?.requirement ?? null}
        automatedPassed={automatedMetricsPassed(test)}
        mentionableMetrics={mentionableMetrics}
        mentionableTurns={mentionableTurns}
      />
    </>
  );
}
