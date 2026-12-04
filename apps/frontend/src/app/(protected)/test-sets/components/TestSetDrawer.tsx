'use client';

import React from 'react';
import { useSession } from 'next-auth/react';
import BaseDrawer from '@/components/common/BaseDrawer';
import { TestSet } from '@/utils/api-client/interfaces/test-set';
import { TextField, Stack } from '@mui/material';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import { isAuthenticated } from '@/hooks/useIsAuthenticated';

interface TestSetDrawerProps {
  open: boolean;
  onClose: () => void;
  testSet?: TestSet;
  onSuccess?: () => void;
}

export default function TestSetDrawer({
  open,
  onClose,
  testSet,
  onSuccess,
}: TestSetDrawerProps) {
  const { status } = useSession();
  const [error, setError] = React.useState<string>();
  const [loading, setLoading] = React.useState(false);
  const [name, setName] = React.useState(testSet?.name || '');
  const [description, setDescription] = React.useState(
    testSet?.description || ''
  );
  const [nameError, setNameError] = React.useState<string>('');

  React.useEffect(() => {
    if (open) {
      setName(testSet?.name || '');
      setDescription(testSet?.description || '');
      setNameError('');
      setError(undefined);
    }
  }, [open, testSet]);

  const handleSave = async () => {
    if (!isAuthenticated(status)) return;

    setNameError('');
    setError(undefined);

    const trimmedName = name.trim();
    let hasError = false;

    if (!trimmedName) {
      setNameError('Test set name is required');
      hasError = true;
    } else if (trimmedName.length < 2) {
      setNameError('Test set name must be at least 2 characters');
      hasError = true;
    }

    if (hasError) return;

    try {
      setLoading(true);

      const clientFactory = new ApiClientFactory();
      const testSetsClient = clientFactory.getTestSetsClient();

      const testSetData = {
        name: trimmedName,
        description: description.trim(),
        priority: 1,
        is_published: false,
        attributes: {},
      };

      if (testSet) {
        await testSetsClient.updateTestSet(testSet.id, testSetData);
      } else {
        await testSetsClient.createTestSet(testSetData);
      }

      onSuccess?.();
      onClose();
    } catch (_err) {
      setError('Failed to save test set');
    } finally {
      setLoading(false);
    }
  };

  return (
    <BaseDrawer
      open={open}
      onClose={onClose}
      title={testSet ? 'Edit Test Set' : 'New Test Set'}
      loading={loading}
      error={error}
      onSave={handleSave}
    >
      <Stack spacing={3}>
        <TextField
          label="Name"
          value={name}
          onChange={e => {
            setName(e.target.value);
            if (nameError) setNameError('');
          }}
          fullWidth
          required
          disabled={loading}
          error={!!nameError}
          helperText={
            nameError || 'A clear, descriptive name for this test set'
          }
        />

        <TextField
          label="Description"
          value={description}
          onChange={e => setDescription(e.target.value)}
          multiline
          rows={4}
          fullWidth
          disabled={loading}
        />
      </Stack>
    </BaseDrawer>
  );
}
