'use client';

import * as React from 'react';
import { Button, IconButton, Tooltip } from '@mui/material';
import PlaylistAddCheckIcon from '@mui/icons-material/PlaylistAddCheck';
import { useCan } from '@/components/common/Can';
import { Capability } from '@/constants/capabilities';
import { useTraceToolCalls } from '@/hooks/useExpectedToolCalls';
import CopyToolCallsDialog, {
  COPY_TOOL_CALLS_LABEL,
} from './CopyToolCallsDialog';

interface CopyToolCallsButtonProps {
  traceId: string;
  projectId: string;
  testId: string;
  /** An icon for tight headers, or a labelled button. */
  variant?: 'icon' | 'button';
}

/**
 * Opens the dialog that makes a trace's tool calls a test's expected tool calls. Hidden on
 * a trace with no tool calls, where there is nothing to copy.
 */
export default function CopyToolCallsButton({
  traceId,
  projectId,
  testId,
  variant = 'button',
}: CopyToolCallsButtonProps) {
  const canUpdate = useCan(Capability.Test.UPDATE);
  const [open, setOpen] = React.useState(false);
  // The dialog reads the same query, so opening it costs no second request.
  const toolCalls = useTraceToolCalls(traceId, projectId, canUpdate);
  const hasCalls = (toolCalls.data?.tool_calls.length ?? 0) > 0;

  if (!canUpdate || !hasCalls) return null;

  return (
    <>
      {variant === 'icon' ? (
        <Tooltip title={COPY_TOOL_CALLS_LABEL}>
          <IconButton
            size="small"
            aria-label={COPY_TOOL_CALLS_LABEL}
            onClick={() => setOpen(true)}
          >
            <PlaylistAddCheckIcon fontSize="small" />
          </IconButton>
        </Tooltip>
      ) : (
        <Button
          variant="outlined"
          startIcon={<PlaylistAddCheckIcon />}
          onClick={() => setOpen(true)}
        >
          {COPY_TOOL_CALLS_LABEL}
        </Button>
      )}
      <CopyToolCallsDialog
        open={open}
        onClose={() => setOpen(false)}
        traceId={traceId}
        projectId={projectId}
        testId={testId}
      />
    </>
  );
}
