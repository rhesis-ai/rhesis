'use client';

import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Alert, Box, Skeleton, TextField } from '@mui/material';
import BaseDrawer from '@/components/common/BaseDrawer';
import { useCan } from '@/components/common/Can';
import TestConfigurationCard from '@/components/tests/spec-editor/TestConfigurationCard';
import { Capability } from '@/constants/capabilities';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import type { Topic } from '@/utils/api-client/interfaces/explorer';
import type { TestDetail } from '@/utils/api-client/interfaces/tests';

const DRAWER_COPY = {
  TITLE: 'Test',
  TOPIC: 'Topic',
  NO_TOPIC: 'No topic',
  LOAD_FAILED: 'The test could not be loaded.',
  CLOSE: 'Close',
} as const;

interface ExplorerTestDrawerProps {
  open: boolean;
  testId: string | null;
  topic: string;
  topics: Topic[];
  onClose: () => void;
  /** The test was saved; reload its row. */
  onChanged: (testId: string) => void;
  onMove: (testId: string, topic: string) => void;
}

/** A session test in the test page's editor, with its topic. */
export default function ExplorerTestDrawer({
  open,
  testId,
  topic,
  topics,
  onClose,
  onChanged,
  onMove,
}: ExplorerTestDrawerProps) {
  const canEdit = useCan(Capability.Test.UPDATE);
  const [test, setTest] = useState<TestDetail | null>(null);
  const [failed, setFailed] = useState(false);
  /** The test the drawer shows now; a slower load of another one is dropped. */
  const shownId = useRef<string | null>(null);

  const load = useCallback(async (id: string) => {
    setFailed(false);
    try {
      const loaded = await new ApiClientFactory().getTestsClient().getTest(id);
      if (shownId.current === id) setTest(loaded);
    } catch {
      if (shownId.current === id) setFailed(true);
    }
  }, []);

  useEffect(() => {
    shownId.current = open ? testId : null;
    setTest(null);
    if (open && testId) void load(testId);
  }, [open, testId, load]);

  const handleUpdate = () => {
    if (!testId) return;
    void load(testId);
    onChanged(testId);
  };

  return (
    <BaseDrawer
      open={open}
      onClose={onClose}
      title={DRAWER_COPY.TITLE}
      closeButtonText={DRAWER_COPY.CLOSE}
      anchor="right"
    >
      <TextField
        select
        label={DRAWER_COPY.TOPIC}
        fullWidth
        value={topic}
        onChange={event => testId && onMove(testId, event.target.value)}
        disabled={!canEdit || !testId}
        SelectProps={{ native: true }}
        InputLabelProps={{ shrink: true }}
      >
        <option value="">{DRAWER_COPY.NO_TOPIC}</option>
        {topics.map(t => (
          <option key={t.path} value={t.path}>
            {t.display_path ?? t.path}
          </option>
        ))}
      </TextField>
      {failed && <Alert severity="error">{DRAWER_COPY.LOAD_FAILED}</Alert>}
      {!failed && !test && (
        <Box>
          <Skeleton variant="rectangular" height={160} />
        </Box>
      )}
      {test && (
        <TestConfigurationCard
          test={test}
          editable={canEdit}
          onUpdate={handleUpdate}
        />
      )}
    </BaseDrawer>
  );
}
