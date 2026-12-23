'use client';

import React from 'react';
import RestartAltOutlinedIcon from '@mui/icons-material/RestartAltOutlined';
import {
  Button,
  Dialog,
  DialogActions,
  DialogContent,
  DialogContentText,
  DialogTitle,
} from '@mui/material';
import { useRouter } from 'next/navigation';
import { Can } from '@/components/common/Can';
import { Fab, FabGroup } from '@/components/common/Fab';
import { useNotifications } from '@/components/common/NotificationContext';
import { plural } from '@/components/common/run-drawer/run-drawer-format';
import { Capability } from '@/constants/capabilities';
import { BATCH_RUNNING_STATUSES } from '@/constants/test-run-batches';
import { useQuotaErrorHandler } from '@/hooks/useQuotaGate';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import type { TestRunBatchDetail } from '@/utils/api-client/interfaces/test-run-batch';
import { getApiErrorMessage } from '@/utils/error-utils';
import { batchHref } from '@/utils/test-run-batch';

/** What the new batch will run, in the batch's own terms. */
function whatRunsAgain(batch: TestRunBatchDetail): string {
  const on = batch.endpoint?.name ? ` on ${batch.endpoint.name}` : '';
  return batch.test_set_tag
    ? `every test set tagged ${batch.test_set_tag}${on}, as it stands now`
    : `${plural(batch.test_sets.length, 'test set')}${on}`;
}

/** Run the batch again, with the settings it ran with, and open the new one. */
export default function RerunBatchFab({
  batch,
}: {
  batch: TestRunBatchDetail;
}) {
  const [asking, setAsking] = React.useState(false);
  const [starting, setStarting] = React.useState(false);
  const router = useRouter();
  const notifications = useNotifications();
  const asQuotaError = useQuotaErrorHandler();

  const running = BATCH_RUNNING_STATUSES.includes(batch.status);

  const runAgain = async () => {
    setStarting(true);
    try {
      const started = await new ApiClientFactory()
        .getTestRunsClient()
        .rerunBatch(batch.batch_id);
      setAsking(false);
      notifications.show(
        `Queued ${plural(started.members.length, 'test run')}`,
        { severity: 'success', autoHideDuration: 5000 }
      );
      // A tag that now matches one set starts a single run, which has no batch page.
      const runId = started.members[0]?.test_run_id;
      if (started.batch_id) router.push(batchHref(started.batch_id));
      else if (runId) router.push(`/test-runs/${runId}`);
    } catch (err) {
      notifications.show(
        asQuotaError(err)?.message ??
          getApiErrorMessage(err, 'Could not run this batch again'),
        { severity: 'error' }
      );
    } finally {
      setStarting(false);
    }
  };

  return (
    <Can capability={Capability.TestSet.EXECUTE}>
      <FabGroup>
        <Fab
          icon={<RestartAltOutlinedIcon />}
          tooltip={
            running
              ? 'This batch is still running. It can be run again once it has finished.'
              : 'Run this batch again'
          }
          onClick={() => setAsking(true)}
          disabled={running}
          // Kept off the tooltip, which says why the button is waiting rather
          // than what it does, so the button's name does not change under anyone.
          aria-label="Run this batch again"
        />
      </FabGroup>
      {/* Not dismissible while the request is in flight, matching the Cancel beside it. */}
      <Dialog
        open={asking}
        onClose={() => {
          if (!starting) setAsking(false);
        }}
      >
        <DialogTitle>Run this batch again?</DialogTitle>
        <DialogContent>
          <DialogContentText>
            This starts a new batch over {whatRunsAgain(batch)}, with the
            settings this one ran with. Nothing here changes.
          </DialogContentText>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setAsking(false)} disabled={starting}>
            Cancel
          </Button>
          <Button onClick={runAgain} variant="contained" loading={starting}>
            Run again
          </Button>
        </DialogActions>
      </Dialog>
    </Can>
  );
}
