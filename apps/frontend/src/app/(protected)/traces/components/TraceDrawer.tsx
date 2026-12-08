'use client';

import { useEffect } from 'react';
import { Box } from '@mui/material';
import BaseDrawer from '@/components/common/BaseDrawer';
import TraceExplorer from './TraceExplorer';

interface TraceDrawerProps {
  open: boolean;
  onClose: () => void;
  traceId: string | null;
  projectId: string;
  initialTurnIndex?: number;
  /** OTel span_id to select on open; takes precedence over initialTurnIndex. */
  initialSpanId?: string;
  currentUserId?: string;
  currentUserName?: string;
  currentUserPicture?: string;
  onTraceUpdated?: () => void;
}

/** TraceExplorer in a resizable right-hand drawer that closes on Esc. */
export default function TraceDrawer({
  open,
  onClose,
  ...explorerProps
}: TraceDrawerProps) {
  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && open) onClose();
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [open, onClose]);

  return (
    <BaseDrawer
      open={open}
      onClose={onClose}
      width="85%"
      resizable
      showHeader={false}
      ariaLabel="Trace"
      closeButtonText=""
      contentLayout="fill"
      disablePadding
    >
      <Box
        sx={{
          position: 'relative',
          height: '100%',
          minHeight: 0,
          display: 'flex',
          flexDirection: 'column',
        }}
      >
        <TraceExplorer active={open} onClose={onClose} {...explorerProps} />
      </Box>
    </BaseDrawer>
  );
}
