'use client';

import React, { useState, useEffect, useMemo, useRef } from 'react';
import BaseDrawer from '@/components/common/BaseDrawer';
import ConversationHistory from '@/components/common/ConversationHistory';
import {
  Box,
  Typography,
  FormControl,
  FormHelperText,
  CircularProgress,
  Paper,
  Chip,
  Autocomplete,
  TextField,
  useTheme,
} from '@mui/material';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import { useSession } from 'next-auth/react';
import { TestDetail } from '@/utils/api-client/interfaces/tests';
import { useNotifications } from '@/components/common/NotificationContext';
import { useEndpoints } from '@/hooks/useEndpoints';
import { UUID } from 'crypto';
import { useActiveProject } from '@/contexts/ActiveProjectContext';
import TestSpecEditor from '@/components/tests/spec-editor/TestSpecEditor';
import { specOfTest } from '@/utils/api-client/test-spec-api';
import { isGiven, isSingleExchange } from '@/utils/test-spec';
import { SPEC_COPY } from '@/components/tests/spec-editor/strings';
import type { ConversationTurn } from '@/utils/api-client/interfaces/test-results';
import { lastReply, sentTurnCount, turnsOfResult } from '@/utils/test-output';
import { isAuthenticated } from '@/hooks/useIsAuthenticated';
import type { Endpoint } from '@/utils/api-client/interfaces/endpoint';

interface EndpointOption {
  id: UUID;
  name: string;
  environment?: Endpoint['environment'];
  project_id?: string;
  project_name?: string;
  /** False when the request mapping has no `{{ messages }}`. */
  takesHistory?: boolean;
}

interface TrialDrawerProps {
  open: boolean;
  onClose: () => void;
  testIds: string[];
  onSuccess?: () => void;
}

export default function TrialDrawer({
  open,
  onClose,
  testIds,
  onSuccess: _onSuccess,
}: TrialDrawerProps) {
  const [error, setError] = useState<string>();
  const theme = useTheme();
  const { status } = useSession();
  const [loading, setLoading] = useState(false);
  const [testData, setTestData] = useState<TestDetail | null>(null);
  const { activeProject } = useActiveProject();
  const {
    data: rawEndpoints,
    isLoading: endpointsLoading,
    isError: endpointsError,
  } = useEndpoints({ sort_by: 'name', sort_order: 'asc', limit: 100 }, open);
  const endpoints = useMemo<EndpointOption[]>(
    () =>
      (rawEndpoints ?? [])
        .filter(e => e.id && e.name && e.name.trim() !== '')
        .map(e => ({
          id: e.id as UUID,
          name: e.name,
          environment: e.environment,
          project_id: e.project_id,
          project_name: e.project?.name,
          takesHistory: e.capabilities?.takes_history,
        })),
    [rawEndpoints]
  );
  useEffect(() => {
    if (endpointsError) {
      notifications.show('Failed to load endpoints. Please refresh the page.', {
        severity: 'error',
      });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [endpointsError]);
  const [selectedEndpoint, setSelectedEndpoint] = useState<string | null>(null);
  const [filteredEndpoints, setFilteredEndpoints] = useState<EndpointOption[]>(
    []
  );
  const [trialResponse, setTrialResponse] = useState<{
    type: 'exchange' | 'conversation';
    output?: unknown;
    conversation?: ConversationTurn[];
    /** Turns sent to the endpoint; given history doesn't count. */
    sentCount?: number;
    execution_time?: number;
    status?: string;
    raw_response?: unknown;
  } | null>(null);
  const [trialInProgress, setTrialInProgress] = useState(false);
  const [_trialCompleted, setTrialCompleted] = useState(false);
  const notifications = useNotifications();
  const hasLoadedRef = useRef(false);
  const testIdsRef = useRef<string>('');

  // Fetch test data when drawer opens
  useEffect(() => {
    const fetchData = async () => {
      if (!isAuthenticated(status) || !open) {
        return;
      }

      // Check if testIds actually changed (not just reference)
      const testIdsKey = JSON.stringify(testIds);
      const isTestIdsChanged = testIdsRef.current !== testIdsKey;
      testIdsRef.current = testIdsKey;

      if (!isTestIdsChanged && hasLoadedRef.current) {
        return;
      }

      const isInitialOpen = !hasLoadedRef.current;

      try {
        setLoading(true);
        if (isInitialOpen) {
          setTrialResponse(null);
          setTrialCompleted(false);
          setError(undefined);
        }

        if (testIds.length > 0) {
          const clientFactory = new ApiClientFactory();
          const testsClient = clientFactory.getTestsClient();
          setTestData(await testsClient.getTest(testIds[0]));
        }
      } catch (error) {
        console.error('[TrialDrawer] Error loading data:', error);
        setError(
          'Failed to load data. Please check your connection and try again.'
        );
      } finally {
        setLoading(false);
        hasLoadedRef.current = true;
      }
    };

    if (open) {
      fetchData();
    } else {
      // Reset the refs when drawer closes so next open will be treated as initial
      hasLoadedRef.current = false;
      testIdsRef.current = '';
    }
    // testIds is intentionally not in deps - we track changes via testIdsRef to avoid re-running on array reference changes
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  // Filter endpoints by active project; when no project is active show all
  useEffect(() => {
    if (!activeProject?.id) {
      setFilteredEndpoints(endpoints);
      return;
    }

    const filtered = endpoints.filter(
      endpoint => endpoint.project_id === activeProject.id
    );
    setFilteredEndpoints(filtered);

    setSelectedEndpoint(null);
  }, [activeProject?.id, endpoints]);

  // Without an active project the list spans projects, so name the project too
  const getEndpointLabel = (option: EndpointOption) =>
    !activeProject?.id && option.project_name
      ? `${option.project_name} › ${option.name}`
      : option.name;

  const handleEndpointChange = (value: EndpointOption | null) => {
    if (!value) {
      setSelectedEndpoint(null);
      return;
    }

    setSelectedEndpoint(value.id);
  };

  // An older backend leaves takes_history out; only a definite no refuses.
  const historyRefused =
    !!testData &&
    filteredEndpoints.find(e => e.id === selectedEndpoint)?.takesHistory ===
      false &&
    specOfTest(testData).turns.some(isGiven);

  const handleSave = async () => {
    if (!isAuthenticated(status) || !selectedEndpoint || !testData) return;

    const spec = specOfTest(testData);
    const isConversation = !isSingleExchange(spec);
    if (!spec.simulation && spec.turns.every(turn => !turn.input.trim())) {
      setError('The test has nothing to send');
      return;
    }

    try {
      // Clear previous results immediately when starting a new execution
      setTrialResponse(null);
      setTrialInProgress(true);
      setError(undefined);

      const clientFactory = new ApiClientFactory();
      const testsClient = clientFactory.getTestsClient();

      const executeResponse = await testsClient.executeTest({
        test_id: testData.id,
        endpoint_id:
          selectedEndpoint as `${string}-${string}-${string}-${string}-${string}`,
        evaluate_metrics: false,
      });

      const output = executeResponse.test_output;
      if (isConversation) {
        setTrialResponse({
          type: 'conversation',
          conversation: turnsOfResult(executeResponse),
          sentCount: sentTurnCount(output),
          execution_time: executeResponse.execution_time,
          status: executeResponse.status,
          raw_response: executeResponse,
        });
      } else {
        setTrialResponse({
          type: 'exchange',
          output: lastReply(output) ?? output?.error?.message,
          execution_time: executeResponse.execution_time,
          status: executeResponse.status,
        });
      }

      notifications.show('Test executed successfully', { severity: 'success' });
    } catch (error) {
      console.error('[TrialDrawer] Test execution failed', error);
      setError(
        `Failed to execute test: ${error instanceof Error ? error.message : 'Unknown error'}`
      );
      notifications.show('Failed to execute test', { severity: 'error' });
    } finally {
      setTrialInProgress(false);
    }
  };

  return (
    <BaseDrawer
      open={open}
      onClose={onClose}
      title="Run Test"
      loading={loading || endpointsLoading || trialInProgress}
      error={error}
      onSave={trialResponse ? onClose : handleSave}
      saveDisabledReason={
        !trialResponse && historyRefused ? SPEC_COPY.HISTORY_REFUSED : undefined
      }
      saveButtonText={
        trialResponse
          ? 'Close'
          : trialInProgress
            ? 'Running Test...'
            : 'Run Test'
      }
      closeButtonText={trialResponse ? '' : 'Cancel'}
      width={900}
    >
      <Box
        sx={{
          display: 'flex',
          flexDirection: 'column',
          gap: 3,
          height: '100%',
          overflow: 'hidden',
        }}
      >
        <FormControl fullWidth sx={{ mt: 1 }}>
          <Autocomplete
            options={filteredEndpoints}
            value={
              filteredEndpoints.find(e => e.id === selectedEndpoint) || null
            }
            onChange={(_, newValue) => handleEndpointChange(newValue)}
            getOptionLabel={getEndpointLabel}
            renderInput={params => (
              <TextField
                {...params}
                label="Endpoint"
                required
                placeholder="Select endpoint"
              />
            )}
            renderOption={(props, option) => {
              const { key: _key, ...otherProps } = props;
              return (
                <Box
                  key={option.id}
                  {...otherProps}
                  component="li"
                  sx={{
                    display: 'flex',
                    justifyContent: 'space-between',
                    alignItems: 'center',
                  }}
                >
                  <span>{getEndpointLabel(option)}</span>
                  {option.environment && (
                    <Chip
                      label={option.environment}
                      size="small"
                      color={
                        option.environment === 'production'
                          ? 'error'
                          : option.environment === 'staging'
                            ? 'warning'
                            : 'success'
                      }
                      sx={{ ml: 1 }}
                    />
                  )}
                </Box>
              );
            }}
            isOptionEqualToValue={(option, value) => option.id === value.id}
          />
          {filteredEndpoints.length === 0 &&
            activeProject &&
            !loading &&
            !endpointsLoading && (
              <FormHelperText>
                No endpoints available for this project
              </FormHelperText>
            )}
        </FormControl>

        {testData && (
          <TestSpecEditor
            test={testData}
            editable={false}
            historyRefused={historyRefused}
          />
        )}

        {/* Response Output */}
        <Paper
          variant="outlined"
          sx={{
            p: 2,
            flex: 1,
            display: 'flex',
            flexDirection: 'column',
            overflow: 'hidden',
            minHeight: 0,
          }}
        >
          <Typography variant="subtitle2" gutterBottom>
            Response Output
            {trialInProgress && <CircularProgress size={16} sx={{ ml: 1 }} />}
          </Typography>

          <Box
            sx={{
              flex: 1,
              overflow: 'auto',
              minHeight: 0,
            }}
          >
            {!trialResponse ? (
              <Typography
                variant="body2"
                component="pre"
                sx={{
                  whiteSpace: 'pre-wrap',
                  fontFamily: 'monospace',
                  p: 1,
                  bgcolor: 'action.hover',
                  borderRadius: theme.shape.sharp,
                  minHeight: '100px',
                  color: 'text.secondary',
                }}
              >
                Run the test to see the response
              </Typography>
            ) : trialResponse.type === 'conversation' ? (
              <Box>
                {trialResponse.conversation &&
                trialResponse.conversation.length > 0 ? (
                  <Box>
                    <Box sx={{ mb: 2 }}>
                      <Typography variant="caption" color="text.secondary">
                        Test Execution: {trialResponse.sentCount ?? 0} turns
                        completed
                      </Typography>
                    </Box>
                    <ConversationHistory
                      conversationSummary={trialResponse.conversation}
                      project={activeProject || undefined}
                      projectName={activeProject?.name}
                      maxHeight="100%"
                    />
                  </Box>
                ) : (
                  <Box>
                    <Typography
                      variant="body2"
                      color="text.secondary"
                      sx={{ mb: 1 }}
                    >
                      No conversation data available. Raw response:
                    </Typography>
                    <Typography
                      variant="body2"
                      component="pre"
                      sx={{
                        whiteSpace: 'pre-wrap',
                        fontFamily: 'monospace',
                        p: 1,
                        bgcolor: 'action.hover',
                        borderRadius: theme.shape.sharp,
                        minHeight: '100px',
                        ...theme.typography.chartLabel,
                        overflow: 'auto',
                        maxHeight: '400px',
                      }}
                    >
                      {JSON.stringify(trialResponse.raw_response, null, 2)}
                    </Typography>
                  </Box>
                )}
              </Box>
            ) : (
              <Typography
                variant="body2"
                component="pre"
                sx={{
                  whiteSpace: 'pre-wrap',
                  fontFamily: 'monospace',
                  p: 1,
                  bgcolor: 'action.hover',
                  borderRadius: theme.shape.sharp,
                  minHeight: '100px',
                }}
              >
                {(() => {
                  if (!trialResponse.output) {
                    return 'No response received';
                  }

                  // If output is an object, stringify it
                  if (typeof trialResponse.output === 'object') {
                    return JSON.stringify(trialResponse.output, null, 2);
                  }

                  // Otherwise render as-is (string, number, boolean)
                  return String(trialResponse.output);
                })()}
              </Typography>
            )}
          </Box>
        </Paper>
      </Box>
    </BaseDrawer>
  );
}
