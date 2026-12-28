'use client';

import React, { useState, useCallback, useEffect, useMemo } from 'react';
import {
  Box,
  Card,
  CardHeader,
  CardContent,
  Typography,
  TextField,
  IconButton,
  Button,
  Chip,
  Paper,
  CircularProgress,
  Tooltip,
  Skeleton,
} from '@mui/material';
import ArrowBackIcon from '@mui/icons-material/ArrowBack';
import SendIcon from '@mui/icons-material/Send';
import VisibilityIcon from '@mui/icons-material/Visibility';
import DescriptionIcon from '@mui/icons-material/Description';
import AutoFixHighIcon from '@mui/icons-material/AutoFixHigh';
import InfoOutlinedIcon from '@mui/icons-material/InfoOutlined';
import EndpointsIcon from '@/components/EndpointsIcon';
import SwapHorizIcon from '@mui/icons-material/SwapHoriz';
import RefreshIcon from '@mui/icons-material/Refresh';
import CloseIcon from '@mui/icons-material/Close';
import FolderIcon from '@mui/icons-material/Folder';
import { BORDER_RADIUS, ELEVATION } from '@/styles/theme';
import type { Theme } from '@mui/material/styles';
import { ConfigChips, TestSample, ChatMessage } from './shared/types';
import { SourceData } from '@/utils/api-client/interfaces/test-set';
import { sentMessageCount, turnsOfResult } from '@/utils/test-output';
import ChipGroup from './shared/ChipGroup';
import TestSampleCard from './shared/TestSampleCard';
import ActionBar from '@/components/common/ActionBar';
import BaseDrawer from '@/components/common/BaseDrawer';
import { isImeComposing } from '@/utils/keyboard';
import EndpointSelector from './shared/EndpointSelector';
import { useSession } from 'next-auth/react';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import { useEndpoint, useProject } from '@/hooks/useEndpoints';
import {
  GENERATION_SIMULATIONS_LABELS,
  GenerationSimulations,
} from '@/constants/generation-simulations';
import { isAuthenticated } from '@/hooks/useIsAuthenticated';
import type { UUID } from 'crypto';

/**
 * Runs a sample as the test it is, without judging it, and returns its conversation.
 * Throws when the run failed before any message was sent.
 */
async function runSample(sample: TestSample, endpointId: string) {
  const result = await new ApiClientFactory().getTestsClient().executeTest({
    endpoint_id: endpointId as UUID,
    ...sample.spec,
    requirement: sample.requirement,
    topic: sample.topic,
    evaluate_metrics: false,
  });
  if (result.status === 'Error' && sentMessageCount(result.test_output) === 0) {
    throw new Error(result.test_output?.error?.message || RUN_FAILED);
  }
  return turnsOfResult({
    ...result,
    test_spec: { ...sample.spec, metrics: [] },
  });
}

const RUN_FAILED = 'Failed to run the test';

/** The sample with its run state reset, ready to run again. */
function clearedRun(sample: TestSample): TestSample {
  const cleared = { ...sample };
  delete cleared.conversation;
  delete cleared.runError;
  delete cleared.isRunning;
  return cleared;
}

interface TestGenerationInterfaceProps {
  simulations: GenerationSimulations;
  configChips: ConfigChips;
  testSamples: TestSample[];
  chatMessages: ChatMessage[];
  description: string;
  selectedSources: SourceData[];
  selectedEndpointId: string | null;
  onChipToggle: (category: keyof ConfigChips, chipId: string) => void;
  onSendMessage: (message: string) => void;
  onRateSample: (sampleId: string, rating: number) => void;
  onSampleFeedbackChange: (sampleId: string, feedback: string) => void;
  onLoadMoreSamples: () => void;
  onRegenerateSamples: () => void;
  onRegenerate: (sampleId: string, feedback: string) => void;
  onBack: () => void;
  onNext: () => void;
  onEndpointChange: (endpointId: string | null) => void;
  onSourceRemove: (sourceId: string) => void;
  isGenerating: boolean;
  isLoadingConfig: boolean;
  isLoadingSamples: boolean;
  isLoadingMore: boolean;
  regeneratingSampleId: string | null;
  onSamplesUpdate?: (samples: TestSample[]) => void;
}

/**
 * TestGenerationInterface Component
 * 2-panel interface with configuration on left and preview on right
 */
export default function TestGenerationInterface({
  simulations,
  configChips,
  testSamples,
  chatMessages: _chatMessages,
  description: _description,
  selectedSources,
  selectedEndpointId,
  onChipToggle,
  onSendMessage,
  onRateSample,
  onSampleFeedbackChange,
  onLoadMoreSamples,
  onRegenerateSamples,
  onRegenerate,
  onBack,
  onNext,
  onEndpointChange,
  onSourceRemove,
  isGenerating,
  isLoadingConfig,
  isLoadingSamples,
  isLoadingMore,
  regeneratingSampleId,
  onSamplesUpdate,
}: TestGenerationInterfaceProps) {
  const [inputMessage, setInputMessage] = useState('');
  const [localTestSamples, setLocalTestSamples] =
    useState<TestSample[]>(testSamples);
  const [isRunning, setIsRunning] = useState(false);
  const [processedSampleIds, setProcessedSampleIds] = useState<Set<string>>(
    new Set()
  );
  const [runTrigger, setRunTrigger] = useState(0);
  const [showEndpointModal, setShowEndpointModal] = useState(false);
  const { status } = useSession();
  const { data: selectedEndpoint } = useEndpoint(
    selectedEndpointId ?? '',
    !!selectedEndpointId
  );
  const { data: selectedEndpointProject } = useProject(
    selectedEndpoint?.project_id ?? '',
    !!selectedEndpoint?.project_id
  );

  // Sync local samples with prop changes, keeping each one's run, rating and feedback
  useEffect(() => {
    if (testSamples.length === 0) {
      setLocalTestSamples([]);
      setProcessedSampleIds(new Set());
      return;
    }

    // Check if sample IDs have changed (samples were regenerated)
    const existingSampleIds = new Set(localTestSamples.map(s => s.id));
    const sampleIdsChanged =
      testSamples.length !== localTestSamples.length ||
      testSamples.some(s => !existingSampleIds.has(s.id));

    if (sampleIdsChanged) {
      setProcessedSampleIds(new Set());
    }

    const existingSamplesMap = new Map(
      localTestSamples.map(sample => [sample.id, sample])
    );

    const mergedSamples = testSamples.map(newSample => {
      const existingSample = existingSamplesMap.get(newSample.id);

      // If sample exists, merge it to preserve local state
      if (existingSample) {
        const merged = {
          ...newSample,
          // Preserve rating and feedback from both sources (prefer existing if set)
          rating: existingSample.rating ?? newSample.rating,
          feedback: existingSample.feedback || newSample.feedback,
        };

        // Keep the run against the endpoint
        if (existingSample.conversation) {
          merged.conversation = existingSample.conversation;
        }
        if (existingSample.isRunning) {
          merged.isRunning = existingSample.isRunning;
        }
        if (existingSample.runError) {
          merged.runError = existingSample.runError;
        }

        return merged;
      }

      // Otherwise use the new sample from props
      return newSample;
    });

    setLocalTestSamples(mergedSamples);
    // localTestSamples intentionally excluded - adding would cause infinite loop (effect sets it)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [testSamples]);

  // Notify parent whenever local samples change
  useEffect(() => {
    if (onSamplesUpdate) onSamplesUpdate(localTestSamples);
    // onSamplesUpdate intentionally excluded to avoid re-triggering on callback identity change
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [localTestSamples]);

  const endpointInfo = useMemo(() => {
    if (!selectedEndpoint) return null;
    return {
      name: selectedEndpoint.name,
      projectName: selectedEndpointProject?.name ?? 'Unknown Project',
      environment: selectedEndpoint.environment,
      projectIcon: selectedEndpointProject?.icon,
    };
  }, [selectedEndpoint, selectedEndpointProject]);

  // Clear every run when the endpoint changes
  useEffect(() => {
    setProcessedSampleIds(new Set());
    setLocalTestSamples(prev => prev.map(clearedRun));
  }, [selectedEndpointId]);

  // Run one sample and record its conversation or error on its card.
  const runAndRecord = useCallback(
    async (sample: TestSample, endpointId: string): Promise<boolean> => {
      try {
        const conversation = await runSample(sample, endpointId);
        setLocalTestSamples(prev =>
          prev.map(s =>
            s.id === sample.id
              ? { ...clearedRun(s), conversation, isRunning: false }
              : s
          )
        );
        return true;
      } catch (error) {
        const runError = error instanceof Error ? error.message : RUN_FAILED;
        setLocalTestSamples(prev =>
          prev.map(s =>
            s.id === sample.id
              ? { ...clearedRun(s), runError, isRunning: false }
              : s
          )
        );
        return false;
      }
    },
    []
  );

  // Run every sample not yet run against the endpoint (in parallel).
  // Only triggered explicitly via runTrigger (the drawer's "Run Samples" button).
  useEffect(() => {
    if (runTrigger === 0) return;

    const runSamples = async () => {
      if (
        !selectedEndpointId ||
        !isAuthenticated(status) ||
        localTestSamples.length === 0 ||
        isRunning
      ) {
        return;
      }

      const toRun = localTestSamples.filter(
        sample =>
          !processedSampleIds.has(sample.id) &&
          !sample.conversation &&
          !sample.isRunning
      );

      if (toRun.length === 0) {
        return;
      }

      setIsRunning(true);
      const toRunIds = new Set(toRun.map(s => s.id));
      setLocalTestSamples(prev =>
        prev.map(sample =>
          toRunIds.has(sample.id)
            ? { ...clearedRun(sample), isRunning: true }
            : sample
        )
      );

      // Run in parallel; a failed sample stays unprocessed so it can run again
      const ran = await Promise.all(
        toRun.map(sample => runAndRecord(sample, selectedEndpointId))
      );
      const newProcessedIds = new Set(processedSampleIds);
      toRun.forEach((sample, i) => {
        if (ran[i]) newProcessedIds.add(sample.id);
      });
      setProcessedSampleIds(newProcessedIds);

      setIsRunning(false);
    };

    runSamples();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [runTrigger]);

  const handleSendMessage = useCallback(() => {
    if (inputMessage.trim()) {
      onSendMessage(inputMessage);
      setInputMessage('');
    }
  }, [inputMessage, onSendMessage]);

  const handleKeyDown = useCallback(
    (e: React.KeyboardEvent) => {
      if (e.key === 'Enter' && !e.shiftKey && !isImeComposing(e)) {
        e.preventDefault();
        handleSendMessage();
      }
    },
    [handleSendMessage]
  );

  // Wrapper for onRateSample that also updates local state
  const handleRateSample = useCallback(
    (sampleId: string, rating: number) => {
      // Update local state
      setLocalTestSamples(prev =>
        prev.map(sample =>
          sample.id === sampleId ? { ...sample, rating } : sample
        )
      );
      // Call parent callback
      onRateSample(sampleId, rating);
    },
    [onRateSample]
  );

  // Wrapper for onSampleFeedbackChange that also updates local state
  const handleSampleFeedbackChange = useCallback(
    (sampleId: string, feedback: string) => {
      // Update local state
      setLocalTestSamples(prev =>
        prev.map(sample =>
          sample.id === sampleId ? { ...sample, feedback } : sample
        )
      );
      // Call parent callback
      onSampleFeedbackChange(sampleId, feedback);
    },
    [onSampleFeedbackChange]
  );

  // Manual run of a single sample (its "Run" button)
  const handleRunSample = useCallback(
    async (sampleId: string) => {
      if (!selectedEndpointId || !isAuthenticated(status)) return;

      const sample = localTestSamples.find(s => s.id === sampleId);
      if (!sample || processedSampleIds.has(sampleId) || sample.isRunning)
        return;

      setLocalTestSamples(prev =>
        prev.map(s =>
          s.id === sampleId ? { ...clearedRun(s), isRunning: true } : s
        )
      );
      if (await runAndRecord(sample, selectedEndpointId)) {
        setProcessedSampleIds(prev => new Set(prev).add(sampleId));
      }
    },
    [
      selectedEndpointId,
      localTestSamples,
      processedSampleIds,
      status,
      runAndRecord,
    ]
  );

  return (
    <Box
      sx={{
        display: 'flex',
        flexDirection: 'column',
        flex: 1,
        minHeight: 0,
        overflow: 'hidden',
      }}
    >
      {/* 2 Panel Layout – grows to fill all available space above the ActionBar */}
      <Box sx={{ flex: 1, minHeight: 0, mb: 2 }}>
        <Paper
          elevation={0}
          sx={{
            display: 'flex',
            height: '100%',
            overflow: 'hidden',
            borderRadius: BORDER_RADIUS.md,
            border: (theme: Theme) =>
              `1px solid ${theme.palette.greyscale.border}`,
            boxShadow: (theme: Theme) =>
              theme.palette.mode === 'light' ? ELEVATION.xs : 'none',
            bgcolor: (theme: Theme) =>
              theme.palette.mode === 'light'
                ? '#ffffff'
                : theme.palette.greyscale.surface1,
          }}
        >
          {/* LEFT PANEL - Configuration */}
          <Box
            sx={{
              width: '33%',
              borderRight: 1,
              borderColor: 'divider',
              display: 'flex',
              flexDirection: 'column',
            }}
          >
            <Card
              elevation={0}
              sx={{
                height: '100%',
                borderRadius: 0, // Intentional: flush with panel edges
                border: 0,
                display: 'flex',
                flexDirection: 'column',
              }}
            >
              {/* Header */}
              <CardHeader
                sx={{
                  borderBottom: 1,
                  borderColor: 'divider',
                  minHeight: 64,
                  alignItems: 'center',
                }}
                title={
                  <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
                    <Typography variant="h6" fontWeight="bold">
                      Test Set Configuration
                    </Typography>
                    <Tooltip
                      title="Configure test parameters to guide AI generation."
                      arrow
                      placement="top"
                    >
                      <InfoOutlinedIcon
                        sx={{
                          fontSize: theme => theme.iconSizes.small,
                          color: 'text.secondary',
                          cursor: 'help',
                        }}
                      />
                    </Tooltip>
                  </Box>
                }
              />

              {/* Scrollable Configuration Area */}
              <Box
                sx={{
                  flex: 1,
                  overflow: 'auto',
                  p: 3,
                  position: 'relative',
                }}
              >
                {/* Requirement Testing */}
                <Box sx={{ mb: 4 }}>
                  <Box
                    sx={{
                      display: 'flex',
                      alignItems: 'center',
                      gap: 1,
                      mb: 2,
                    }}
                  >
                    <Box
                      sx={{
                        width: 8,
                        height: 8,
                        borderRadius: theme => theme.shape.circular,
                        bgcolor: 'primary.main',
                      }}
                    />
                    <Typography variant="subtitle2" fontWeight="bold">
                      Requirements
                    </Typography>
                  </Box>
                  <ChipGroup
                    chips={configChips.requirement}
                    onToggle={chipId => onChipToggle('requirement', chipId)}
                  />
                  {isLoadingConfig && configChips.requirement.length === 0 && (
                    <Box sx={{ display: 'flex', gap: 0.75, flexWrap: 'wrap' }}>
                      <Skeleton
                        variant="rounded"
                        width="30%"
                        height={28}
                        sx={{ borderRadius: theme => theme.shape.borderRadius }}
                      />
                      <Skeleton
                        variant="rounded"
                        width="22%"
                        height={28}
                        sx={{ borderRadius: theme => theme.shape.borderRadius }}
                      />
                      <Skeleton
                        variant="rounded"
                        width="35%"
                        height={28}
                        sx={{ borderRadius: theme => theme.shape.borderRadius }}
                      />
                    </Box>
                  )}
                </Box>

                {/* Topics */}
                <Box sx={{ mb: 4 }}>
                  <Box
                    sx={{
                      display: 'flex',
                      alignItems: 'center',
                      gap: 1,
                      mb: 2,
                    }}
                  >
                    <Box
                      sx={{
                        width: 8,
                        height: 8,
                        borderRadius: theme => theme.shape.circular,
                        bgcolor: 'success.main',
                      }}
                    />
                    <Typography variant="subtitle2" fontWeight="bold">
                      Topics
                    </Typography>
                  </Box>
                  <ChipGroup
                    chips={configChips.topics}
                    onToggle={chipId => onChipToggle('topics', chipId)}
                  />
                  {isLoadingConfig && configChips.topics.length === 0 && (
                    <Box sx={{ display: 'flex', gap: 0.75, flexWrap: 'wrap' }}>
                      <Skeleton
                        variant="rounded"
                        width="25%"
                        height={28}
                        sx={{ borderRadius: theme => theme.shape.borderRadius }}
                      />
                      <Skeleton
                        variant="rounded"
                        width="20%"
                        height={28}
                        sx={{ borderRadius: theme => theme.shape.borderRadius }}
                      />
                      <Skeleton
                        variant="rounded"
                        width="28%"
                        height={28}
                        sx={{ borderRadius: theme => theme.shape.borderRadius }}
                      />
                    </Box>
                  )}
                </Box>
              </Box>

              {/* Selected Sources Section */}
              {selectedSources.length > 0 && (
                <Box
                  sx={{
                    p: 2,
                    borderTop: 1,
                    borderColor: 'divider',
                    bgcolor: 'background.paper',
                  }}
                >
                  <Typography
                    variant="body2"
                    color="text.secondary"
                    gutterBottom
                    sx={{ mb: 1 }}
                  >
                    Selected sources
                  </Typography>
                  <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap' }}>
                    {selectedSources.map(source => (
                      <Chip
                        key={source.id}
                        icon={<DescriptionIcon />}
                        label={source.name || source.id}
                        size="small"
                        variant="outlined"
                        onDelete={() => onSourceRemove(source.id)}
                      />
                    ))}
                  </Box>
                </Box>
              )}

              {/* Chat Input */}
              <Box
                sx={{
                  p: 2,
                  borderTop: 1,
                  borderColor: 'divider',
                  bgcolor: 'background.default',
                }}
              >
                <Paper
                  elevation={1}
                  sx={{
                    borderRadius: theme => theme.shape.borderRadius * 0.75,
                    border: 1,
                    borderColor: 'primary.light',
                    display: 'flex',
                    alignItems: 'center',
                    p: 0.5,
                  }}
                >
                  <TextField
                    fullWidth
                    placeholder="Further refine test generation..."
                    value={inputMessage}
                    onChange={e => setInputMessage(e.target.value)}
                    onKeyDown={handleKeyDown}
                    variant="standard"
                    size="small"
                    InputProps={{
                      disableUnderline: true,
                    }}
                    sx={{ mx: 1 }}
                  />
                  <IconButton
                    aria-label="Send message"
                    size="small"
                    onClick={handleSendMessage}
                    disabled={!inputMessage.trim()}
                    sx={{
                      bgcolor: 'primary.main',
                      color: 'primary.contrastText',
                      '&:hover': {
                        bgcolor: 'primary.dark',
                      },
                      '&:disabled': {
                        bgcolor: 'action.disabledBackground',
                      },
                    }}
                  >
                    <SendIcon fontSize="small" />
                  </IconButton>
                </Paper>
              </Box>
            </Card>
          </Box>

          {/* RIGHT PANEL - Preview */}
          <Box
            sx={{
              width: '67%',
              display: 'flex',
              flexDirection: 'column',
            }}
          >
            <Card
              elevation={0}
              sx={{
                height: '100%',
                borderRadius: 0, // Intentional: flush with panel edges
                border: 0,
                display: 'flex',
                flexDirection: 'column',
              }}
            >
              {/* Header */}
              <CardHeader
                sx={{
                  borderBottom: 1,
                  borderColor: 'divider',
                  bgcolor: 'background.paper',
                  minHeight: 64,
                  alignItems: 'center',
                  '& .MuiCardHeader-action': { alignSelf: 'center', m: 0 },
                }}
                title={
                  <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
                    <Typography variant="h6" fontWeight="bold">
                      Review Samples
                    </Typography>
                    <Chip
                      label={GENERATION_SIMULATIONS_LABELS[simulations]}
                      size="small"
                      color="primary"
                      sx={{ ml: 1 }}
                    />
                    <Tooltip
                      title="Preview of generated test samples. Rate them to improve future generations."
                      arrow
                      placement="top"
                    >
                      <InfoOutlinedIcon
                        sx={{
                          fontSize: theme => theme.iconSizes.small,
                          color: 'text.secondary',
                          cursor: 'help',
                        }}
                      />
                    </Tooltip>
                  </Box>
                }
                action={
                  <Box sx={{ display: 'flex', gap: 1 }}>
                    <Button
                      variant="outlined"
                      size="small"
                      startIcon={<RefreshIcon />}
                      onClick={onRegenerateSamples}
                      disabled={isLoadingSamples}
                      sx={{ textTransform: 'none' }}
                    >
                      Regenerate Samples
                    </Button>
                    <Button
                      variant="outlined"
                      size="small"
                      startIcon={
                        endpointInfo ? <SwapHorizIcon /> : <EndpointsIcon />
                      }
                      endIcon={
                        endpointInfo ? (
                          <CloseIcon
                            fontSize="small"
                            onClick={e => {
                              e.stopPropagation();
                              onEndpointChange(null);
                            }}
                            sx={{
                              ml: 0.5,
                              '&:hover': {
                                color: 'error.main',
                              },
                            }}
                          />
                        ) : undefined
                      }
                      onClick={() => setShowEndpointModal(true)}
                      sx={{ textTransform: 'none' }}
                    >
                      {endpointInfo ? endpointInfo.name : 'Run Samples'}
                    </Button>
                  </Box>
                }
              />

              {/* Scrollable Samples Area */}
              <CardContent
                sx={{
                  flex: 1,
                  p: 0,
                  overflow: 'auto',
                  display: 'flex',
                  flexDirection: 'column',
                }}
              >
                {localTestSamples.length === 0 &&
                !isLoadingSamples &&
                !isGenerating ? (
                  <Box
                    sx={{
                      display: 'flex',
                      flexDirection: 'column',
                      alignItems: 'center',
                      justifyContent: 'center',
                      textAlign: 'center',
                      flex: 1,
                    }}
                  >
                    <VisibilityIcon
                      sx={{
                        fontSize: theme => theme.iconSizes.xlarge,
                        opacity: 0.3,
                        mb: 2,
                      }}
                    />
                    <Typography
                      variant="h6"
                      color="text.secondary"
                      gutterBottom
                    >
                      No samples generated yet
                    </Typography>
                    <Typography variant="body2" color="text.secondary">
                      Adjust the configuration to generate test samples
                    </Typography>
                  </Box>
                ) : (
                  <Box sx={{ p: 3 }}>
                    {localTestSamples.map(sample => (
                      <TestSampleCard
                        key={sample.id}
                        sample={sample}
                        onRate={handleRateSample}
                        onFeedbackChange={handleSampleFeedbackChange}
                        onRegenerate={onRegenerate}
                        isRegenerating={regeneratingSampleId === sample.id}
                        projectName={endpointInfo?.projectName}
                        projectIcon={endpointInfo?.projectIcon}
                        actionButton={
                          selectedEndpointId ? (
                            <Button
                              variant="contained"
                              size="small"
                              startIcon={<FolderIcon />}
                              onClick={() => handleRunSample(sample.id)}
                              sx={{ textTransform: 'none' }}
                            >
                              Run
                            </Button>
                          ) : undefined
                        }
                      />
                    ))}

                    {(isLoadingConfig || isLoadingSamples || isGenerating) && (
                      <Box>
                        {(localTestSamples.length === 0
                          ? ['initial-1', 'initial-2', 'initial-3']
                          : ['loading']
                        ).map(skeletonKey => (
                          <Card
                            key={`skeleton-${skeletonKey}`}
                            elevation={0}
                            sx={{
                              mb: 2,
                              borderRadius: BORDER_RADIUS.sm,
                              border: 1,
                              borderColor: 'divider',
                              bgcolor: 'background.paper',
                            }}
                          >
                            <CardContent
                              sx={{ p: 2, '&:last-child': { pb: 2 } }}
                            >
                              <Box sx={{ display: 'flex', gap: 0.5, mb: 1.5 }}>
                                <Skeleton
                                  variant="rounded"
                                  width="20%"
                                  height={24}
                                  sx={{ borderRadius: BORDER_RADIUS.xs }}
                                />
                                <Skeleton
                                  variant="rounded"
                                  width="15%"
                                  height={24}
                                  sx={{ borderRadius: BORDER_RADIUS.xs }}
                                />
                                <Skeleton
                                  variant="rounded"
                                  width="18%"
                                  height={24}
                                  sx={{ borderRadius: BORDER_RADIUS.xs }}
                                />
                              </Box>
                              <Skeleton
                                variant="rounded"
                                width="85%"
                                height={56}
                                sx={{
                                  borderRadius: BORDER_RADIUS.sm,
                                  mb: 1,
                                }}
                              />
                              <Skeleton variant="text" width="40%" />
                            </CardContent>
                          </Card>
                        ))}
                      </Box>
                    )}

                    {/* Load More Button */}
                    {!isLoadingSamples &&
                      !isGenerating &&
                      localTestSamples.length > 0 && (
                        <Box sx={{ textAlign: 'center', mt: 3 }}>
                          <Button
                            variant="outlined"
                            startIcon={
                              isLoadingMore ? (
                                <CircularProgress size={16} />
                              ) : (
                                <AutoFixHighIcon />
                              )
                            }
                            onClick={onLoadMoreSamples}
                            disabled={isLoadingMore}
                          >
                            {isLoadingMore ? 'Loading...' : 'Load More Samples'}
                          </Button>
                        </Box>
                      )}
                  </Box>
                )}
              </CardContent>
            </Card>
          </Box>
        </Paper>
      </Box>

      {/* Action Bar — position:relative overrides the default sticky so the
          flex column places it at the bottom of the fixed-height container */}
      <ActionBar
        sx={{ position: 'relative', flexShrink: 0 }}
        leftButton={{
          label: 'Back',
          onClick: onBack,
          variant: 'outlined',
          startIcon: <ArrowBackIcon />,
        }}
        rightButton={{
          label: 'Continue to Confirmation',
          onClick: onNext,
          endIcon: <AutoFixHighIcon />,
        }}
      />

      {/* Endpoint Selection Drawer */}
      <BaseDrawer
        open={showEndpointModal}
        onClose={() => setShowEndpointModal(false)}
        title="Run Samples"
        onSave={() => {
          setRunTrigger(prev => prev + 1);
          setShowEndpointModal(false);
        }}
        saveButtonText={isRunning ? 'Running...' : 'Run Samples'}
        saveDisabled={
          !selectedEndpointId ||
          localTestSamples.length === 0 ||
          isRunning ||
          isLoadingSamples
        }
        closeButtonText="Cancel"
        width={640}
      >
        <Box>
          <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
            Select an endpoint to run the samples against. Each runs as the test
            it is, without being scored.
          </Typography>
          <EndpointSelector
            selectedEndpointId={selectedEndpointId}
            onEndpointChange={onEndpointChange}
            enabled={showEndpointModal}
          />
        </Box>
      </BaseDrawer>
    </Box>
  );
}
