'use client';

import * as React from 'react';
import { Alert, Button, Stack, Typography } from '@mui/material';
import { APPROVAL_STATE, APPROVE_ANCHOR } from '@/constants/dev-sessions';
import type { DevSessionPage } from '@/utils/api-client/interfaces/dev-session';
import { formatDate } from '@/utils/date';
import { usd } from '../../components/session-format';

/**
 * The developer's approval of the plan and budget. Nothing runs before it. The button shows
 * only when the server says this viewer may approve, which only a person signed in to the
 * app can: a coding agent's token never can.
 */
export default function SessionApprovalCard({
  approval,
  approving,
  focus,
  onApprove,
}: {
  approval: DevSessionPage['approval'];
  approving: boolean;
  focus: boolean;
  onApprove: () => void;
}) {
  const buttonRef = React.useRef<HTMLButtonElement>(null);
  React.useEffect(() => {
    if (focus && buttonRef.current) {
      buttonRef.current.scrollIntoView?.({ block: 'center' });
      buttonRef.current.focus();
    }
  }, [focus]);

  if (!approval) return null;
  if (approval.state === APPROVAL_STATE.APPROVED) {
    return (
      <Alert severity="success" sx={{ mb: 3 }}>
        You approved the plan and a budget of{' '}
        {usd(approval.approved_budget_usd ?? 0)}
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
  return (
    <Alert
      id={APPROVE_ANCHOR}
      severity="warning"
      sx={{ mb: 3 }}
      action={
        approval.can_approve ? (
          <Button
            ref={buttonRef}
            variant="contained"
            color="primary"
            disabled={approving}
            onClick={onApprove}
          >
            Approve plan and {usd(approval.budget_usd ?? 0)}
          </Button>
        ) : undefined
      }
    >
      <Stack spacing={0.5}>
        <Typography variant="body2" component="p">
          The coding agent proposes the plan below with a budget of{' '}
          {usd(approval.budget_usd ?? 0)}. Nothing runs until you approve it.
        </Typography>
        {!approval.can_approve && (
          <Typography variant="body2" component="p">
            Only you can approve it, signed in to Rhesis in your browser.
          </Typography>
        )}
      </Stack>
    </Alert>
  );
}
