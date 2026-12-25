'use client';

import * as React from 'react';
import { Stack, Tooltip, Typography } from '@mui/material';
import HourglassEmptyIcon from '@mui/icons-material/HourglassEmpty';
import { formatDistanceToNowStrict } from 'date-fns';

export const CONVERSATION_QUIET_LABEL = 'Waiting for quiet';

/**
 * A conversation whose metrics wait for it to go quiet: they run at *until*, unless the
 * app marks its last turn first.
 */
export default function ConversationQuietBadge({ until }: { until: string }) {
  const due = new Date(until);
  const when =
    due.getTime() > Date.now()
      ? `in ${formatDistanceToNowStrict(due)}`
      : 'any moment';
  return (
    <Tooltip
      describeChild
      title={`Conversation metrics run ${when}, once the conversation has been quiet for the project's quiet period, or as soon as the app marks its last message.`}
    >
      <Stack
        direction="row"
        spacing={0.5}
        alignItems="center"
        data-testid="conversation-quiet"
        tabIndex={0}
      >
        <HourglassEmptyIcon fontSize="small" color="action" aria-hidden />
        <Typography variant="body2" color="text.secondary">
          {CONVERSATION_QUIET_LABEL} · {when}
        </Typography>
      </Stack>
    </Tooltip>
  );
}
