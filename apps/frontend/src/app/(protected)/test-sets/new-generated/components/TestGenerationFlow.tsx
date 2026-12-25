'use client';

import React, { useState, useCallback, useEffect } from 'react';
import { useRouter } from 'next/navigation';
import { Box, Typography, CircularProgress } from '@mui/material';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import { ServicesClient } from '@/utils/api-client/services-client';
import { useNotifications } from '@/components/common/NotificationContext';
import {
  FlowStep,
  GenerationMode,
  ConfigChips,
  TestSample,
  ChatMessage,
  ChipConfig,
  ChipState,
} from './shared/types';
import { generatedTestToSample, sampleText } from './shared/samples';
import { hasSimulation } from '@/utils/test-spec';
import { Project } from '@/utils/api-client/interfaces/project';
import { readActiveProjectId } from '@/utils/active-project';
import {
  GenerateTestsRequest,
  GenerationConfig,
  SourceData,
  TestPipelineEvent,
} from '@/utils/api-client/interfaces/test-set';
import { Model } from '@/utils/api-client/interfaces/model';
import { Source } from '@/utils/api-client/interfaces/source';
import {
  GENERATION_SIMULATIONS_STORAGE_KEY,
  normalizeGenerationSimulations,
  GenerationSimulations,
} from '@/constants/generation-simulations';
import TestInputScreen from './TestInputScreen';
import TestGenerationInterface from './TestGenerationInterface';
import GenerationConfirmation from './GenerationConfirmation';
import { TEMPLATES } from '@/config/test-templates';
import { getApiErrorMessage } from '@/utils/error-utils';
import { scaledVh } from '@/styles/viewport-scaling';
import { QuotaResource } from '@/constants/quota';
import { useQuotaErrorHandler, useQuotaGate } from '@/hooks/useQuotaGate';

// Initial empty chip configurations
const createEmptyChips = (): ConfigChips => {
  return {
    requirement: [],
    topics: [],
  };
};

interface SampleRequest {
  simulations: GenerationSimulations;
  activeRequirements: string[];
  activeTopics: string[];
  description: string;
  projectName: string;
  sources: SourceData[];
  numTests: number;
  modelId?: string | null;
  ratedSamples?: Array<{
    prompt: string;
    response: string;
    rating: number;
    feedback: string;
  }>;
}

const requestSamples = async (
  servicesClient: ServicesClient,
  request: SampleRequest
): Promise<TestSample[]> => {
  const response = await servicesClient.generateTests({
    config: {
      generation_prompt: request.description || 'general testing',
      requirements: request.activeRequirements,
      topics: request.activeTopics,
      additional_context: JSON.stringify({
        project_context: request.projectName || 'General',
        ...(request.ratedSamples
          ? { rated_samples: request.ratedSamples }
          : {}),
      }),
    },
    num_tests: request.numTests,
    sources: request.sources,
    simulations: request.simulations,
    ...(request.modelId ? { model_id: request.modelId } : {}),
  });

  const stamp = Date.now();
  return (response.tests ?? []).map((test, index) =>
    generatedTestToSample(test, `sample-${stamp}-${index}`)
  );
};

const chipKeyForGroup = (group: string): keyof ConfigChips | null => {
  switch (group) {
    case 'requirements':
      return 'requirement';
    case 'topics':
      return 'topics';
    default:
      return null;
  }
};

const groupColorVariant: Record<
  string,
  'blue' | 'purple' | 'orange' | 'green'
> = {
  requirements: 'blue',
  topics: 'green',
};

interface TestGenerationFlowProps {
  /** Server-fetched data -- when present, skips the initial client fetch. */
  initialModels?: Model[];
  initialSources?: Source[];
}

/**
 * TestGenerationFlow Component
 * Main orchestrator for the test generation flow
 */
export default function TestGenerationFlow({
  initialModels,
  initialSources,
}: TestGenerationFlowProps) {
  const router = useRouter();
  const { show } = useNotifications();

  // Check if template exists before initializing state
  const hasTemplate =
    typeof window !== 'undefined' &&
    sessionStorage.getItem('selectedTemplateId') !== null;

  const storedSimulations =
    typeof window !== 'undefined'
      ? sessionStorage.getItem(GENERATION_SIMULATIONS_STORAGE_KEY)
      : null;

  // Navigation State - start with null to prevent premature rendering
  const [currentScreen, setCurrentScreen] = useState<FlowStep | null>(
    hasTemplate ? null : 'input'
  );
  const [mode, setMode] = useState<GenerationMode | null>(
    hasTemplate ? 'template' : 'ai'
  );
  const [simulations, setSimulations] = useState<GenerationSimulations>(
    normalizeGenerationSimulations(storedSimulations)
  );

  // Data State
  const [description, setDescription] = useState('');
  const [selectedSourceIds, setSelectedSourceIds] = useState<string[]>([]); // Keep for display
  const [selectedSources, setSelectedSources] = useState<SourceData[]>([]); // Full source data
  // Project comes from the active-project context; not user-selectable in this flow.
  const selectedProjectId = readActiveProjectId();
  const [selectedEndpointId, setSelectedEndpointId] = useState<string | null>(
    null
  );
  const [configChips, setConfigChips] =
    useState<ConfigChips>(createEmptyChips());
  const [testSamples, setTestSamples] = useState<TestSample[]>([]);
  const [chatMessages, setChatMessages] = useState<ChatMessage[]>([]);
  const [project, setProject] = useState<Project | null>(null);
  const [testSetName, setTestSetName] = useState('');
  const [numTests, setNumTests] = useState<number>(50);
  const [selectedModelId, setSelectedModelId] = useState<string | null>(null);

  // UI State
  const [isGenerating, setIsGenerating] = useState(false);
  const [isLoadingConfig, setIsLoadingConfig] = useState(false);
  const [isLoadingSamples, setIsLoadingSamples] = useState(false);
  const [isLoadingMore, setIsLoadingMore] = useState(false);
  const [isFinishing, setIsFinishing] = useState(false);
  const [regeneratingSampleId, setRegeneratingSampleId] = useState<
    string | null
  >(null);

  // Prefetched dropdown data — server-fetched when available, otherwise
  // fetched eagerly on mount so selectors open instantly
  const [prefetchedModels, setPrefetchedModels] = useState<Model[]>(
    initialModels ?? []
  );
  const [prefetchedSources, setPrefetchedSources] = useState<Source[]>(
    initialSources ?? []
  );
  const [isLoadingModels, setIsLoadingModels] = useState(
    initialModels === undefined
  );
  const [isLoadingSources, setIsLoadingSources] = useState(
    initialSources === undefined
  );

  useEffect(() => {
    const factory = new ApiClientFactory();

    if (initialModels === undefined) {
      factory
        .getModelsClient()
        .getModels({ sort_by: 'name', sort_order: 'asc', skip: 0, limit: 100 })
        .then(res => setPrefetchedModels(res.data || []))
        .catch(() => setPrefetchedModels([]))
        .finally(() => setIsLoadingModels(false));
    }

    if (initialSources === undefined) {
      factory
        .getSourcesClient()
        .getSources({ limit: 100, skip: 0 })
        .then(res =>
          setPrefetchedSources(Array.isArray(res) ? res : res?.data || [])
        )
        .catch(() => setPrefetchedSources([]))
        .finally(() => setIsLoadingSources(false));
    }
  }, [initialModels, initialSources]);

  const handleSimulationsChange = useCallback(
    (nextSimulations: GenerationSimulations) => {
      setSimulations(nextSimulations);
      if (typeof window !== 'undefined') {
        sessionStorage.setItem(
          GENERATION_SIMULATIONS_STORAGE_KEY,
          nextSimulations
        );
      }
      // Reset flow so the user configures fresh for the new choice
      setCurrentScreen('input');
      setConfigChips(createEmptyChips());
      setTestSamples([]);
      setChatMessages([]);
      setDescription('');
    },
    []
  );

  const generationQuota = useQuotaGate(QuotaResource.TEST_GENERATION);
  const asQuotaError = useQuotaErrorHandler();

  const handlePipelineEvent = useCallback(
    (event: TestPipelineEvent) => {
      switch (event.type) {
        case 'config_item': {
          const group = event.category;
          const chipKey = chipKeyForGroup(group);
          if (!chipKey) break;
          const chip: ChipConfig = {
            id: event.name.toLowerCase().replace(/\s+/g, '-'),
            label: event.name,
            description: event.description,
            active: event.active,
            colorVariant: groupColorVariant[group] || 'blue',
          };
          setConfigChips(prev => ({
            ...prev,
            [chipKey]: [...prev[chipKey], chip],
          }));
          break;
        }
        case 'config_done':
          setIsLoadingConfig(false);
          break;
        case 'test': {
          const sample = generatedTestToSample(
            event.test,
            `sample-${Date.now()}-${event.index}`
          );
          setTestSamples(prev => [...prev, sample]);
          break;
        }
        case 'tests_done':
          setIsLoadingSamples(false);
          break;
        case 'error':
          show(`Generation error: ${event.message}`, {
            severity: 'error',
          });
          if (event.phase === 'config') setIsLoadingConfig(false);
          if (event.phase === 'tests') setIsLoadingSamples(false);
          break;
        case 'done':
          setIsLoadingConfig(false);
          setIsLoadingSamples(false);
          break;
      }
    },
    [show]
  );

  // Check for template on mount and stream config + tests via pipeline
  useEffect(() => {
    const initializeFromTemplate = async () => {
      const templateId = sessionStorage.getItem('selectedTemplateId');
      if (!templateId) return;

      // Preview generation streams through the same pipeline the final
      // submit gates on, but it never surfaces its own error: a hang or a
      // silently-swallowed failure mid-stream left the skeleton loaders
      // stuck forever with no toast. Blocking here, before the stream ever
      // opens, is the same check handleGenerate already makes.
      if (generationQuota.message) {
        sessionStorage.removeItem('selectedTemplateId');
        show(generationQuota.message, { severity: 'error' });
        return;
      }

      try {
        const template = TEMPLATES.find(t => t.id === templateId);
        if (!template) {
          throw new Error(`Template with ID ${templateId} not found`);
        }
        sessionStorage.removeItem('selectedTemplateId');

        setMode('template');
        setDescription(template.description);
        setCurrentScreen('interface');
        setConfigChips(createEmptyChips());
        setTestSamples([]);
        setIsLoadingConfig(true);
        setIsLoadingSamples(true);

        const apiFactory = new ApiClientFactory();
        const servicesClient = apiFactory.getServicesClient();

        await servicesClient.generateTestPipelineStream(
          {
            prompt: template.prompt,
            project_id: selectedProjectId || undefined,
            simulations,
            num_tests: 5,
            sources: selectedSources,
            ...(selectedModelId ? { model_id: selectedModelId } : {}),
          },
          { onEvent: handlePipelineEvent }
        );
      } catch (e) {
        setIsLoadingConfig(false);
        setIsLoadingSamples(false);
        // Backs up the preflight: usage can change between render and submit.
        show(
          asQuotaError(e)?.message ??
            getApiErrorMessage(e, 'Failed to load template'),
          {
            severity: 'error',
          }
        );
      }
    };

    initializeFromTemplate();
    // selectedProjectId, selectedSources, simulations, selectedModelId intentionally excluded - template init runs once on mount
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [show, handlePipelineEvent, asQuotaError, generationQuota.message]);

  // Input Screen Handler
  const handleContinueFromInput = useCallback(
    async (desc: string, sources: SourceData[]) => {
      // Same check handleGenerate makes before the final submit -- without
      // it, a user already over quota reaches the streaming pipeline, which
      // has no quota enforcement of its own and can hang with no error.
      if (generationQuota.message) {
        show(generationQuota.message, { severity: 'error' });
        return;
      }
      setDescription(desc);
      setSelectedSources(sources);
      setSelectedSourceIds(sources.map(s => s.id));
      setCurrentScreen('interface');
      setConfigChips(createEmptyChips());
      setTestSamples([]);
      setIsLoadingConfig(true);
      setIsLoadingSamples(true);

      let apiFactory: ApiClientFactory;
      try {
        apiFactory = new ApiClientFactory();
      } catch (_error) {
        setIsLoadingConfig(false);
        setIsLoadingSamples(false);
        show('Failed to initialize services', { severity: 'error' });
        return;
      }

      // Fetch project for display purposes
      if (selectedProjectId) {
        try {
          const projectsClient = apiFactory.getProjectsClient();
          const fetchedProject =
            await projectsClient.getProject(selectedProjectId);
          setProject(fetchedProject);
        } catch (_error) {
          show('Failed to load project', { severity: 'warning' });
        }
      } else {
        setProject(null);
      }

      try {
        const servicesClient = apiFactory.getServicesClient();
        await servicesClient.generateTestPipelineStream(
          {
            prompt: desc,
            project_id: selectedProjectId || undefined,
            simulations,
            num_tests: 5,
            sources: sources,
            ...(selectedModelId ? { model_id: selectedModelId } : {}),
          },
          { onEvent: handlePipelineEvent }
        );
      } catch (error) {
        // Backs up the preflight: usage can change between render and submit.
        show(
          asQuotaError(error)?.message ??
            getApiErrorMessage(error, 'Failed to generate configuration'),
          { severity: 'error' }
        );
        setIsLoadingConfig(false);
        setIsLoadingSamples(false);
      }
    },
    [
      show,
      simulations,
      selectedProjectId,
      selectedModelId,
      handlePipelineEvent,
      asQuotaError,
      generationQuota.message,
    ]
  );

  // Generate test samples
  const generateSamples = useCallback(async () => {
    if (generationQuota.message) {
      show(generationQuota.message, { severity: 'error' });
      return;
    }
    setTestSamples([]);
    setIsLoadingSamples(true);

    try {
      const apiFactory = new ApiClientFactory();
      const servicesClient = apiFactory.getServicesClient();

      const pipelineConfig = {
        requirements: configChips.requirement.map(c => ({
          name: c.label,
          description: c.description || '',
          active: c.active,
        })),
        topics: configChips.topics.map(c => ({
          name: c.label,
          description: c.description || '',
          active: c.active,
        })),
      };

      await servicesClient.generateTestPipelineStream(
        {
          prompt: description,
          project_id: selectedProjectId || undefined,
          simulations,
          num_tests: 5,
          sources: selectedSources.length > 0 ? selectedSources : undefined,
          model_id: selectedModelId || undefined,
          config: pipelineConfig,
        },
        { onEvent: handlePipelineEvent }
      );
    } catch (error) {
      // Backs up the preflight: usage can change between render and submit.
      show(
        asQuotaError(error)?.message ??
          getApiErrorMessage(error, 'Failed to regenerate samples'),
        { severity: 'error' }
      );
      setIsLoadingSamples(false);
    }
  }, [
    description,
    selectedProjectId,
    selectedSources,
    configChips,
    simulations,
    selectedModelId,
    handlePipelineEvent,
    show,
    asQuotaError,
    generationQuota.message,
  ]);

  // Regenerate sample with feedback
  const handleRegenerateSample = useCallback(
    async (sampleId: string, feedback: string) => {
      // Find the sample
      const sample = testSamples.find(s => s.id === sampleId);
      if (!sample) return;

      if (generationQuota.message) {
        show(generationQuota.message, { severity: 'error' });
        return;
      }

      setRegeneratingSampleId(sampleId);

      try {
        const apiFactory = new ApiClientFactory();
        const servicesClient = apiFactory.getServicesClient();

        // Build config from configuration with feedback
        const activeRequirements = configChips.requirement
          .filter(c => c.active)
          .map(c => c.label);
        const activeTopics = configChips.topics
          .filter(c => c.active)
          .map(c => c.label);

        // Regenerate one sample of the same simulations, guided by the rating.
        const newSamples = await requestSamples(servicesClient, {
          simulations: hasSimulation(sample.spec)
            ? GenerationSimulations.ALL
            : GenerationSimulations.NONE,
          activeRequirements,
          activeTopics,
          description: `${description}\n\nGenerate an improved test case based on this feedback: ${feedback}`,
          projectName: project?.name || 'General',
          sources: selectedSources,
          numTests: 1,
          modelId: selectedModelId,
          ratedSamples: [
            {
              prompt: sampleText(sample),
              response: sample.conversation?.at(-1)?.reply || '',
              rating: sample.rating || 1,
              feedback,
            },
          ],
        });

        if (newSamples.length > 0) {
          setTestSamples(prev =>
            prev.map(s => (s.id === sampleId ? newSamples[0] : s))
          );
        }

        show('Sample regenerated successfully', { severity: 'success' });
      } catch (error) {
        // Backs up the preflight: usage can change between render and submit.
        show(
          asQuotaError(error)?.message ??
            getApiErrorMessage(error, 'Failed to regenerate sample'),
          { severity: 'error' }
        );
      } finally {
        setRegeneratingSampleId(null);
      }
    },
    [
      description,
      configChips,
      selectedSources,
      selectedModelId,
      project,
      testSamples,
      show,
      asQuotaError,
      generationQuota.message,
    ]
  );

  // Interface Handlers
  const handleChipToggle = useCallback(
    (group: keyof ConfigChips, chipId: string) => {
      setConfigChips(prev => {
        const groupChips = prev[group];
        const chipToToggle = groupChips.find(c => c.id === chipId);

        // Prevent deselecting if this is the last active chip in the group
        if (chipToToggle?.active) {
          const activeCount = groupChips.filter(c => c.active).length;
          if (activeCount === 1) {
            // Don't allow deselecting the last active chip
            const groupNameSingular = group === 'topics' ? 'topic' : group;
            show(`At least one ${groupNameSingular} must be selected`, {
              severity: 'warning',
            });
            return prev;
          }
        }

        return {
          ...prev,
          [group]: groupChips.map(chip =>
            chip.id === chipId ? { ...chip, active: !chip.active } : chip
          ),
        };
      });
    },
    [show]
  );

  const handleSendMessage = useCallback(
    async (message: string) => {
      if (generationQuota.message) {
        show(generationQuota.message, { severity: 'error' });
        return;
      }
      const chipStates: ChipState[] = [
        ...configChips.requirement.map(chip => ({
          label: chip.label,
          description: chip.description || '',
          active: chip.active,
          category: 'requirement' as const,
        })),
        ...configChips.topics.map(chip => ({
          label: chip.label,
          description: chip.description || '',
          active: chip.active,
          category: 'topic' as const,
        })),
      ];

      const newMessage: ChatMessage = {
        id: `msg-${Date.now()}`,
        type: 'user',
        content: message,
        timestamp: new Date(),
        chip_states: chipStates,
      };
      setChatMessages(prev => [...prev, newMessage]);

      setIsGenerating(true);
      setConfigChips(createEmptyChips());
      setTestSamples([]);
      setIsLoadingConfig(true);
      setIsLoadingSamples(true);

      try {
        const apiFactory = new ApiClientFactory();
        const servicesClient = apiFactory.getServicesClient();

        const previousMessages = chatMessages
          .filter(msg => msg.type === 'user')
          .map(msg => ({
            content: msg.content,
            timestamp: msg.timestamp.toISOString(),
            chip_states: msg.chip_states,
          }));

        await servicesClient.generateTestPipelineStream(
          {
            prompt: description,
            project_id: selectedProjectId || undefined,
            previous_messages: [
              ...previousMessages,
              {
                content: message,
                timestamp: newMessage.timestamp.toISOString(),
                chip_states: chipStates,
              },
            ],
            simulations,
            num_tests: 5,
            sources: selectedSources.length > 0 ? selectedSources : undefined,
            model_id: selectedModelId || undefined,
          },
          { onEvent: handlePipelineEvent }
        );

        const assistantMessage: ChatMessage = {
          id: `msg-${Date.now()}-assistant`,
          type: 'assistant',
          content:
            'Configuration and samples updated based on your refinement.',
          timestamp: new Date(),
        };
        setChatMessages(prev => [...prev, assistantMessage]);
      } catch (error) {
        // Backs up the preflight: usage can change between render and submit.
        show(
          asQuotaError(error)?.message ??
            getApiErrorMessage(error, 'Failed to refine test generation'),
          { severity: 'error' }
        );
      } finally {
        setIsGenerating(false);
        setIsLoadingConfig(false);
        setIsLoadingSamples(false);
      }
    },
    [
      description,
      selectedProjectId,
      selectedSources,
      selectedModelId,
      show,
      configChips,
      chatMessages,
      simulations,
      handlePipelineEvent,
      asQuotaError,
      generationQuota.message,
    ]
  );

  const handleRateSample = useCallback((sampleId: string, rating: number) => {
    setTestSamples(prev =>
      prev.map(sample =>
        sample.id === sampleId ? { ...sample, rating } : sample
      )
    );
  }, []);

  const handleSampleFeedbackChange = useCallback(
    (sampleId: string, feedback: string) => {
      setTestSamples(prev =>
        prev.map(sample =>
          sample.id === sampleId ? { ...sample, feedback } : sample
        )
      );
    },
    []
  );

  const handleLoadMoreSamples = useCallback(async () => {
    if (generationQuota.message) {
      show(generationQuota.message, { severity: 'error' });
      return;
    }

    setIsLoadingMore(true);
    try {
      const apiFactory = new ApiClientFactory();
      const servicesClient = apiFactory.getServicesClient();

      const activeRequirements = configChips.requirement
        .filter(c => c.active)
        .map(c => c.label);
      const activeTopics = configChips.topics
        .filter(c => c.active)
        .map(c => c.label);

      const newSamples = await requestSamples(servicesClient, {
        simulations,
        activeRequirements,
        activeTopics,
        description,
        projectName: project?.name || 'General',
        sources: selectedSources,
        numTests: 5,
        modelId: selectedModelId,
      });

      setTestSamples(prev => [...prev, ...newSamples]);
    } catch (error) {
      // Backs up the preflight: usage can change between render and submit.
      show(
        asQuotaError(error)?.message ??
          getApiErrorMessage(error, 'Failed to load more samples'),
        { severity: 'error' }
      );
    } finally {
      setIsLoadingMore(false);
    }
  }, [
    description,
    configChips,
    selectedSources,
    selectedModelId,
    project,
    simulations,
    show,
    asQuotaError,
    generationQuota.message,
  ]);

  // Final generation
  const handleGenerate = useCallback(async () => {
    if (!selectedProjectId) {
      show('A project must be selected before generating a test set.', {
        severity: 'error',
      });
      return;
    }
    // Toast rather than an inline notice: this is a full-page flow with no
    // drawer error slot. Sentence and recourse joined, no link -- a snackbar
    // auto-dismisses, so a link in one is a trap.
    if (generationQuota.message) {
      show(generationQuota.message, { severity: 'error' });
      return;
    }
    setIsFinishing(true);
    try {
      const apiFactory = new ApiClientFactory();
      const testSetsClient = apiFactory.getTestSetsClient();

      const activeRequirements = configChips.requirement
        .filter(c => c.active)
        .map(c => c.label);
      const activeTopics = configChips.topics
        .filter(c => c.active)
        .map(c => c.label);

      const clampedNumTests = Math.min(Math.max(numTests, 1), 200);
      const testCoverage =
        clampedNumTests <= 60
          ? 'focused'
          : clampedNumTests >= 150
            ? 'comprehensive'
            : 'standard';

      // Build additional context with samples and metadata
      const additionalContext = {
        project_name: project?.name,
        requirements: activeRequirements,
        purposes: activeTopics,
        simulations,
        response_generation: 'prompt_only',
        test_coverage: testCoverage,
        samples: testSamples.map(sample => ({
          text: sampleText(sample),
          requirement: sample.requirement,
          topic: sample.topic,
          rating: sample.rating,
          feedback: sample.feedback,
        })),
      };

      // Build new unified GenerationConfig
      const config: GenerationConfig = {
        generation_prompt: description,
        requirements: activeRequirements,
        topics: activeTopics,
        additional_context: JSON.stringify(additionalContext),
      };

      // Build unified request
      const request: GenerateTestsRequest = {
        config,
        num_tests: clampedNumTests,
        batch_size: 20,
        sources: selectedSources,
        name: testSetName.trim(),
        simulations,
        project_id: selectedProjectId,
        ...(selectedModelId ? { model_id: selectedModelId } : {}),
      };

      const response = await testSetsClient.generateTestSet(request);

      // Clean up sessionStorage
      if (typeof window !== 'undefined') {
        sessionStorage.removeItem(GENERATION_SIMULATIONS_STORAGE_KEY);
        sessionStorage.removeItem('selectedTemplateId');
      }

      // Redirect to the newly created test set's detail page
      router.push(`/test-sets/${response.test_set_id}`);
    } catch (error) {
      // Backs up the preflight: usage can change between render and submit.
      show(
        asQuotaError(error)?.message ??
          'Failed to start test generation. Please try again.',
        { severity: 'error' }
      );
    } finally {
      setIsFinishing(false);
    }
  }, [
    asQuotaError,
    generationQuota.message,
    configChips.requirement,
    configChips.topics,
    description,
    testSamples,
    numTests,
    testSetName,
    selectedSources,
    selectedModelId,
    selectedProjectId,
    project,
    simulations,
    router,
    show,
  ]);

  // Navigation handlers
  const handleBackToTests = useCallback(() => {
    // Clean up sessionStorage when navigating away
    if (typeof window !== 'undefined') {
      sessionStorage.removeItem(GENERATION_SIMULATIONS_STORAGE_KEY);
      sessionStorage.removeItem('selectedTemplateId');
    }
    router.push('/test-sets');
  }, [router]);

  const handleBackToInput = useCallback(() => {
    // If user came from template selection, go back to landing screen
    if (mode === 'template') {
      router.push('/test-sets');
    } else {
      setCurrentScreen('input');
    }
  }, [mode, router]);

  const handleBackToInterface = useCallback(() => {
    setCurrentScreen('interface');
  }, []);

  const handleNextToConfirmation = useCallback(() => {
    setCurrentScreen('confirmation');
  }, []);

  const handleSourceRemove = useCallback((sourceId: string) => {
    setSelectedSources(prev => prev.filter(s => s.id !== sourceId));
    setSelectedSourceIds(prev => prev.filter(id => id !== sourceId));
  }, []);

  // Render current screen
  const renderCurrentScreen = () => {
    // Show loading state while initializing from template
    if (currentScreen === null) {
      return (
        <Box
          sx={{
            display: 'flex',
            flexDirection: 'column',
            alignItems: 'center',
            justifyContent: 'center',
            height: scaledVh(),
            bgcolor: 'background.default',
          }}
        >
          <CircularProgress sx={{ mb: 2 }} />
          <Typography variant="body1">Loading template...</Typography>
        </Box>
      );
    }

    switch (currentScreen) {
      case 'input':
        return (
          <TestInputScreen
            simulations={simulations}
            onSimulationsChange={handleSimulationsChange}
            onContinue={handleContinueFromInput}
            initialDescription={description}
            selectedSourceIds={selectedSourceIds}
            onSourcesChange={(sources: SourceData[]) => {
              setSelectedSources(sources);
              setSelectedSourceIds(sources.map(s => s.id));
            }}
            selectedModelId={selectedModelId}
            onModelChange={setSelectedModelId}
            isLoading={isGenerating}
            onBack={handleBackToTests}
            prefetchedModels={prefetchedModels}
            isLoadingModels={isLoadingModels}
            prefetchedSources={prefetchedSources}
            isLoadingSources={isLoadingSources}
          />
        );

      case 'interface':
        return (
          <TestGenerationInterface
            simulations={simulations}
            configChips={configChips}
            testSamples={testSamples}
            chatMessages={chatMessages}
            description={description}
            selectedSources={selectedSources}
            selectedEndpointId={selectedEndpointId}
            onChipToggle={handleChipToggle}
            onSendMessage={handleSendMessage}
            onRateSample={handleRateSample}
            onSampleFeedbackChange={handleSampleFeedbackChange}
            onLoadMoreSamples={handleLoadMoreSamples}
            onRegenerateSamples={generateSamples}
            onRegenerate={handleRegenerateSample}
            onBack={handleBackToInput}
            onNext={handleNextToConfirmation}
            onEndpointChange={setSelectedEndpointId}
            onSourceRemove={handleSourceRemove}
            isGenerating={isGenerating}
            isLoadingConfig={isLoadingConfig}
            isLoadingSamples={isLoadingSamples}
            isLoadingMore={isLoadingMore}
            regeneratingSampleId={regeneratingSampleId}
          />
        );

      case 'confirmation':
        return (
          <GenerationConfirmation
            simulations={simulations}
            configChips={configChips}
            testSetName={testSetName}
            numTests={numTests}
            sources={selectedSources}
            onBack={handleBackToInterface}
            onGenerate={handleGenerate}
            onTestSetNameChange={setTestSetName}
            onNumTestsChange={setNumTests}
            isGenerating={isFinishing}
          />
        );

      default:
        return null;
    }
  };

  return <>{renderCurrentScreen()}</>;
}
