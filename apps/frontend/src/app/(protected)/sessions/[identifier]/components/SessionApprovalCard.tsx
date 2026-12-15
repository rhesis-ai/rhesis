'use client';

import * as React from 'react';
import { Alert, Button, Stack, Typography } from '@mui/material';
import { APPROVAL_STATE } from '@/constants/dev-sessions';
import type { SessionApproval } from '@/utils/api-client/interfaces/dev-session';
import { formatDate } from '@/utils/date';
import { formatMoney } from '@/utils/money';

/** The developer's approval of the plan and budget. Nothing runs before it. */
export default function SessionApprovalCard({
  approval,
  approving,
  highlight,
  onApprove,
}: {
  approval: SessionApproval | null | undefined;
  approving: boolean;
  highlight: boolean;
  onApprove: () => void;
}) {
  const cardRef = React.useRef<HTMLDivElement>(null);
  // The agent's link brings the card into view, but never focuses the button: a stray
  // Enter must not approve.
  React.useEffect(() => {
    if (highlight && cardRef.current) {
      cardRef.current.scrollIntoView?.({ block: 'center' });
      cardRef.current.focus({ preventScroll: true });
    }
  }, [highlight]);

  if (!approval) return null;
  if (approval.state === APPROVAL_STATE.APPROVED) {
    return (
      <Alert severity="success" sx={{ mb: 3 }}>
        You approved the plan and a budget of{' '}
        {formatMoney(approval.approved_budget_usd ?? 0)}
        {approval.approved_at ? ` on ${formatDate(approval.approved_at)}` : ''}.
      </Alert>
    );
  }
  if (approval.state === APPROVAL_STATE.NO_BUDGET) {
    return (
      <Alert severity="info" sx={{ mb: 3 }}>
        The coding agent has not proposed a budget yet. You approve its plan
        here once it has.
      </Alert>
    );
  }
  if (approval.state !== APPROVAL_STATE.NEEDED) return null;
  const budget = formatMoney(approval.budget_usd ?? 0);
  return (
    <Alert
      ref={cardRef}
      tabIndex={-1}
      severity="warning"
      sx={{ mb: 3, boxShadow: highlight ? 6 : 0 }}
      action={
        approval.can_approve ? (
          <Button
            variant="contained"
            color="primary"
            disabled={approving}
            onClick={onApprove}
          >
            Approve plan and {budget}
          </Button>
        ) : undefined
      }
    >
      <Stack spacing={0.5}>
        <Typography variant="body2" component="p">
          The coding agent proposes the plan below with a budget of {budget}.
          Nothing runs until you approve it.
        </Typography>
        {!approval.can_approve && (
          <Typography variant="body2" component="p">
            Only the person who started the session can approve it, signed in to
            Rhesis in their browser.
          </Typography>
        )}
      </Stack>
    </Alert>
  );
}
