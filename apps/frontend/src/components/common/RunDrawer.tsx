'use client';

import React, {
  useState,
  useEffect,
  useMemo,
  useCallback,
  useRef,
} from 'react';
import { Alert, Box, CircularProgress, Typography } from '@mui/material';
import { useSession } from 'next-auth/react';
import BaseDrawer from '@/components/common/BaseDrawer';
import BaseTag from '@/components/common/BaseTag';
import {
  drawerOutlinedFieldSx,
  drawerTagFieldSx,
} from '@/components/common/drawerFormFieldSx';
import ModelSelector from '@/components/common/ModelSelector';
import { PreflightPanel } from '@/components/common/preflight/PreflightPanel';
import type { PreflightOutcome } from '@/components/common/preflight/types';
import type { PreflightCheckInfo } from '@/utils/api-client/preflight-client';
import SelectExperimentsDrawer from '@/components/common/SelectExperimentsDrawer';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import { safeRandomUUID } from '@/utils/uuid';
import { useEndpoints } from '@/hooks/useEndpoints';
import type {
  TestSetMetric,
  LastTestRunSummary,
  TestSet,
  TestSetTestTag,
} from '@/utils/api-client/interfaces/test-set';
import type { ExperimentDetail } from '@/utils/api-client/interfaces/parameters';
import { useNotifications } from '@/components/common/NotificationContext';
import { getApiErrorMessage } from '@/utils/error-utils';
import { getApiErrorStatus } from '@/utils/api-client/is-not-found-error';
import {
  executeBatchedTestRuns,
  assignTagsToRuns,
  MAX_BATCH_RUNS,
  type BatchRunOutcome,
  type SelectedExperiment,
} from '@/utils/test-run-batch';
import tagStyles from '@/styles/BaseTag.module.css';
import type { UUID } from 'crypto';
import { readActiveProjectId } from '@/utils/active-project';
import { isAuthenticated } from '@/hooks/useIsAuthenticated';
import { QuotaResource } from '@/constants/quota';
import { useQuotaErrorHandler, useQuotaGate } from '@/hooks/useQuotaGate';
import { useRunTestCount } from '@/hooks/useRunTestCount';
import { Capability } from '@/constants/capabilities';
import { useCan } from '@/components/common/Can';
import RunDrawerSection from '@/components/common/run-drawer/RunDrawerSection';
import RunDrawerSubSection from '@/components/common/run-drawer/RunDrawerSubSection';
import TestsTaggedField from '@/components/common/run-drawer/TestsTaggedField';
import {
  RunTargetToggle,
  TestSetTagField,
} from '@/components/common/run-drawer/SetTagFields';
import { tagsOnEntityFilter } from '@/utils/api-client/tags-client';
import { EntityType } from '@/utils/api-client/interfaces/tag';
import { anyTagFilter, idsFilter } from '@/utils/odata-filter';
import {
  plural,
  requestMetric,
  runsAfterEmptySets,
  summaryOf,
  unjudgeableNotes,
} from '@/components/common/run-drawer/run-drawer-format';
import { useEndpointReport } from '@/hooks/useEndpointReport';
import WhenField from '@/components/common/run-drawer/WhenField';
import {
  EndpointField,
  FixedField,
  TestSetField,
  TestSetsField,
  type EndpointOption,
} from '@/components/common/run-drawer/TargetFields';
import {
  ExperimentPicker,
  ExperimentVersionPicker,
} from '@/components/common/run-drawer/ExperimentFields';
import {
  MetricsField,
  ScoringTargetField,
} from '@/components/common/run-drawer/ScoringFields';
import {
  ExecutionModeField,
  RepeatsField,
  PreflightField,
} from '@/components/common/run-drawer/OptionFields';
import {
  EXECUTION_MODE,
  METRIC_MODE,
  RUN_TARGET,
  TAG_MATCH,
  type TagMatch,
  RUN_WHEN,
  RUN_WHEN_LABEL,
  SCORING_TARGET,
  type MetricMode,
  type RunTarget,
  type RunWhen,
  type ScoringTarget,
  type SelectedMetric,
} from '@/components/common/run-drawer/run-drawer-types';
import { repeatsLabel } from '@/constants/test-runs';
import {
  changedFields,
  defaultScheduleForm,
  formatRunTime,
  fromSchedule,
  toScheduleSpec,
  type ScheduleForm,
} from '@/components/common/run-drawer/schedule-form';
import type {
  TestRunScheduleDetail,
  TestRunScheduleUpdate,
} from '@/utils/api-client/interfaces/test-run-schedule';
import {
  MetricsSource,
  type ExecutionMetric,
} from '@/utils/api-client/interfaces/test-configuration';
import type { MetricTarget } from '@/utils/api-client/interfaces/metric';
import type { SelectedMetricChoice } from '@/components/common/SelectMetricsDialog';
import { useQueryClient } from '@tanstack/react-query';
import { scheduleKeys } from '@/constants/query-keys';

// ---------------------------------------------------------------------------
// Rerun config (mirrors the old RerunTestRunDrawer's props)
// ---------------------------------------------------------------------------

type OriginalMetric = ExecutionMetric;

export interface RerunConfig {
  testSetId: string;
  testSetName: string;
  testSetType?: string;
  endpointId: string;
  endpointName: string;
  projectId?: string;
  projectName: string;
  testRunId: string;
  originalAttributes?: {
    metrics?: OriginalMetric[];
    parameters_ref?: {
      experiment_id?: string;
      version?: string;
      label?: string;
    };
    tests_tagged?: string[];
    tests_tagged_match?: string;
    repeats?: number;
    [key: string]: unknown;
  };
}

// ---------------------------------------------------------------------------
// Mode-specific data discriminated union
// ---------------------------------------------------------------------------

type RunDrawerModeProps =
  | {
      mode: 'executeTestSet';
      data: {
        /** Empty when editing a schedule for a set tag. */
        testSetId: string;
        /** The caller's name for it, used as-is like the re-run mode's, so the
         *  drawer doesn't open on "Loading…" while the set is fetched. */
        testSetName?: string;
        /** Edit this schedule's settings instead of starting or scheduling a run. */
        schedule?: TestRunScheduleDetail;
      };
    }
  | { mode: 'newTestRun'; data?: undefined }
  | {
      mode: 'runExperiment';
      data: {
        experiment: ExperimentDetail;
        /** Optional pre-seed: hashes selected in the Versions grid. When omitted the latest version is preselected inside the drawer. */
        initialVersionHashes?: Set<string>;
      };
    }
  | { mode: 'rerunTestRun'; data: RerunConfig }
  | { mode: 'createFromGrid'; data: { selectedTestSetIds: string[] } };

type RunDrawerProps = {
  open: boolean;
  onClose: () => void;
  onSuccess?: () => void;
  /** Fired synchronously with the raw execution outcome, before onSuccess/
   *  onClose -- callers that need to redirect to the run this created (e.g.
   *  resolving its id via pollForTestRun) hook in here rather than every
   *  mode picking up router logic that most callers don't want. */
  onExecuted?: (outcome: BatchRunOutcome) => void;
  /** Open with "When" set to a schedule instead of "Now". */
  initialSchedule?: boolean;
  /** Schedule fields to start from, e.g. carried over from the compact create drawer. */
  scheduleSeed?: ScheduleForm;
  /** Endpoint to preselect, e.g. carried over from the compact create drawer. */
  endpointSeed?: string;
  /** Open on "Sets with a tag" with this tag chosen, e.g. from a list filtered to it. */
  testSetTagSeed?: string;
} & RunDrawerModeProps;

// ---------------------------------------------------------------------------
// Per-mode static config
// ---------------------------------------------------------------------------

interface ModeConfig {
  title: string;
  saveButtonText: string;
  /** Endpoints load and the active project filters them. */
  projectEditable: boolean;
  endpointEditable: boolean;
  /** `fixed`: the caller chose the test set; `single`: pick one here; `multi`: pick several. */
  testSetMode: 'fixed' | 'single' | 'multi';
  experimentsEditable: boolean;
}

const MODE_CONFIGS: Record<RunDrawerProps['mode'], ModeConfig> = {
  executeTestSet: {
    title: 'Execute Test Set',
    saveButtonText: 'Execute Test Set',
    projectEditable: true,
    endpointEditable: true,
    testSetMode: 'fixed',
    experimentsEditable: true,
  },
  newTestRun: {
    title: 'Test Run Configuration',
    saveButtonText: 'Execute Now',
    projectEditable: true,
    endpointEditable: true,
    testSetMode: 'single',
    experimentsEditable: true,
  },
  runExperiment: {
    title: 'Run Experiment',
    saveButtonText: 'Run Experiment',
    projectEditable: false,
    endpointEditable: true,
    testSetMode: 'single',
    experimentsEditable: false,
  },
  rerunTestRun: {
    title: 'Re-run Tests',
    saveButtonText: 'Re-run Tests',
    projectEditable: false,
    endpointEditable: false,
    testSetMode: 'fixed',
    experimentsEditable: true,
  },
  createFromGrid: {
    title: 'Execute Test Sets',
    saveButtonText: 'Run Test Sets',
    projectEditable: true,
    endpointEditable: true,
    testSetMode: 'multi',
    experimentsEditable: true,
  },
};

/** Modes that can schedule; re-run and experiment runs stay "now" only. */
const SCHEDULABLE_MODES = new Set<RunDrawerProps['mode']>([
  'executeTestSet',
  'newTestRun',
  'createFromGrid',
]);

/** Modes where the drawer works the endpoint out for itself, by filtering the
 * list to the chosen project and taking the only one left. `runExperiment`
 * filters to the experiment's project instead and `rerunTestRun` is handed its
 * endpoint, so neither has a decision to wait for. */
const ENDPOINT_PICKING_MODES = new Set<RunDrawerProps['mode']>([
  'executeTestSet',
  'newTestRun',
  'createFromGrid',
]);

const METRIC_MODE_SUMMARY: Record<MetricMode, string> = {
  [METRIC_MODE.TEST_SET]: 'Test set metrics',
  [METRIC_MODE.REQUIREMENT]: 'Requirement metrics',
  [METRIC_MODE.CUSTOM]: 'Custom metrics',
};

/** Shown in "What to run" when the fixed test set's name can't be loaded. */
const UNKNOWN_TEST_SET_NAME = 'Selected test set';

const whenFor = (form: ScheduleForm): RunWhen =>
  form.repeat ? RUN_WHEN.REPEAT : RUN_WHEN.ONCE;

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

export default function RunDrawer(props: RunDrawerProps) {
  const { open, onClose, onSuccess, onExecuted, mode } = props;
  const cfg = MODE_CONFIGS[mode];
  const notifications = useNotifications();
  const { status } = useSession();

  // ---- Core state ----
  const [executing, setExecuting] = useState(false);
  // Bumped by the reset on open, so sections mount with that opening's state.
  const [session, setSession] = useState(0);
  const [error, setError] = useState<React.ReactNode>();

  // The reactive 402 path; the preflight gate sits below, once the drawer
  // knows which test sets and experiments a click would run.
  const asQuotaError = useQuotaErrorHandler();

  // ---- Endpoint ----
  // `isFetching`, not `isLoading`: a query with something cached reports
  // isLoading false while it refetches, and the list it hands over meanwhile is
  // the old one. Deciding which endpoint to pick from that is deciding early.
  const {
    data: rawEndpoints,
    isLoading: endpointsLoading,
    isFetching: endpointsFetching,
  } = useEndpoints(
    { sort_by: 'name', sort_order: 'asc', limit: 100 },
    open && (cfg.projectEditable || mode === 'runExperiment')
  );
  const endpoints = useMemo<EndpointOption[]>(
    () =>
      (rawEndpoints ?? [])
        .filter(e => e.id && e.name && e.name.trim() !== '')
        .map(e => ({
          id: e.id as UUID,
          name: e.name,
          environment: e.environment,
          project_id: e.project_id,
          organization_id: e.organization_id,
          connection_type: e.connection_type,
        })),
    [rawEndpoints]
  );
  const [filteredEndpoints, setFilteredEndpoints] = useState<EndpointOption[]>(
    []
  );
  const [selectedProject, setSelectedProject] = useState<UUID | null>(null);
  const [selectedEndpoint, setSelectedEndpoint] = useState<UUID | null>(null);
  // The project has exactly one endpoint, so it was picked for the user.
  const [endpointAutoPicked, setEndpointAutoPicked] = useState(false);
  // Which opening of the drawer the pick above was worked out for. The effect
  // that does it also runs while the drawer is shut, so a plain flag is already
  // true by the time it opens and says nothing about this opening.
  const [endpointDecidedFor, setEndpointDecidedFor] = useState(-1);

  // ---- Test set (single-select for newTestRun / runExperiment) ----
  const [testSets, setTestSets] = useState<TestSet[]>([]);
  const [selectedTestSet, setSelectedTestSet] = useState<TestSet | null>(null);
  // Several sets run as one batch: picked here, or seeded from the list's selection
  // and then still editable, so a set can be dropped without closing the drawer.
  const [selectedTestSets, setSelectedTestSets] = useState<TestSet[]>([]);
  const [seedingTestSets, setSeedingTestSets] = useState(false);

  // ---- Test set info (for metrics/multi-turn) ----
  const [testSetName, setTestSetName] = useState<string | null>(null);
  const [testSetType, setTestSetType] = useState<string | null>(null);
  const [testSetMetrics, setTestSetMetrics] = useState<TestSetMetric[]>([]);

  // ---- Execution mode ----
  const [executionMode, setExecutionMode] = useState<string>(
    EXECUTION_MODE.PARALLEL
  );

  // ---- How often each test plays ----
  const [repeats, setRepeats] = useState(1);

  // ---- When: now, or a schedule ----
  const canSchedule =
    useCan(Capability.TestRun.EXECUTE) && SCHEDULABLE_MODES.has(mode);
  const [when, setWhen] = useState<RunWhen>(RUN_WHEN.NOW);
  const scheduleMode = when !== RUN_WHEN.NOW;
  const [scheduleForm, setScheduleForm] = useState<ScheduleForm>(() =>
    defaultScheduleForm()
  );
  const [schedulePreviewError, setSchedulePreviewError] = useState<
    string | null
  >(null);
  useEffect(() => {
    if (!open) return;
    const editing = mode === 'executeTestSet' ? props.data.schedule : null;
    const form = editing
      ? fromSchedule(editing)
      : (props.scheduleSeed ?? defaultScheduleForm());
    setScheduleForm(form);
    setWhen(
      editing || (props.initialSchedule && canSchedule)
        ? whenFor(form)
        : RUN_WHEN.NOW
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps -- reset only when the drawer opens
  }, [open]);

  const [reuseDropped, setReuseDropped] = useState(false);

  // ---- Scoring target ----
  const [scoringTarget, setScoringTarget] = useState<ScoringTarget>(
    SCORING_TARGET.FRESH
  );
  const [lastTestRun, setLastTestRun] = useState<LastTestRunSummary | null>(
    null
  );

  // ---- Metrics ----
  const [metricMode, setMetricMode] = useState<MetricMode>(
    METRIC_MODE.REQUIREMENT
  );
  const [selectedMetrics, setSelectedMetrics] = useState<SelectedMetric[]>([]);

  // ---- Models ----
  const [selectedExecutionModelId, setSelectedExecutionModelId] = useState('');
  const [selectedEvaluationModelId, setSelectedEvaluationModelId] =
    useState('');

  // ---- Experiments ----
  const [selectedExperiments, setSelectedExperiments] = useState<
    SelectedExperiment[]
  >([]);
  const [experimentsDrawerOpen, setExperimentsDrawerOpen] = useState(false);

  // ---- runExperiment internal version selection ----
  const [internalVersionHashes, setInternalVersionHashes] = useState<
    Set<string>
  >(new Set());

  // ---- Tags ----
  const [tags, setTags] = useState<string[]>([]);

  // Run only the tests carrying any of these tags; empty runs every test.
  const [testsTagged, setTestsTagged] = useState<string[]>([]);
  const [testsTaggedMatch, setTestsTaggedMatch] = useState<TagMatch>(
    TAG_MATCH.ANY
  );

  // A new run can cover every test set carrying a tag, resolved again when it starts.
  const [runTarget, setRunTarget] = useState<RunTarget>(RUN_TARGET.SETS);
  const [testSetTag, setTestSetTag] = useState<string | null>(null);
  const [setTagOptions, setSetTagOptions] = useState<string[]>([]);
  const [taggedSets, setTaggedSets] = useState<
    { id: string; name: string }[] | null
  >(null);
  const [testTagOptions, setTestTagOptions] = useState<TestSetTestTag[]>([]);

  // ---- Preflight ----
  const [preflightEnabled, setPreflightEnabled] = useState(true);
  // Set once Run is pressed; the checks then run inside the drawer.
  const [preflightStarted, setPreflightStarted] = useState(false);
  const [preflightOutcome, setPreflightOutcome] =
    useState<PreflightOutcome | null>(null);
  // Set when the request answers, whatever it answers with. Gating the view on
  // the check list being non-empty would strand the drawer on the form if it
  // ever came back with none.
  const [preflightAnswered, setPreflightAnswered] = useState(false);
  const [preflightCorrelationId, setPreflightCorrelationId] = useState('');
  // Known before the checks come back, so the panel can lay itself out up front.
  const [preflightTestSetCount, setPreflightTestSetCount] = useState(1);
  const [preflightChecks, setPreflightChecks] = useState<PreflightCheckInfo[]>(
    []
  );

  const apiFactory = useMemo(() => new ApiClientFactory(), []);
  const queryClient = useQueryClient();

  // -----------------------------------------------------------------------
  // Derived helpers
  // -----------------------------------------------------------------------

  const rerunConfig = mode === 'rerunTestRun' ? props.data : null;
  const experimentData = mode === 'runExperiment' ? props.data : null;
  const executeTestSetId =
    mode === 'executeTestSet' ? props.data.testSetId || null : null;
  const executeTestSetName =
    mode === 'executeTestSet' ? props.data.testSetName : undefined;
  const editingSchedule =
    mode === 'executeTestSet' ? (props.data.schedule ?? null) : null;
  // A schedule for a set tag runs every set carrying it; its tag can't change here.
  const editingTag = editingSchedule?.test_set_tag ?? null;
  const gridTestSetIds =
    mode === 'createFromGrid' ? props.data.selectedTestSetIds : null;

  const effectiveProjectId = useMemo(() => {
    if (rerunConfig?.projectId) return rerunConfig.projectId as UUID;
    if (experimentData?.experiment.project_id)
      return experimentData.experiment.project_id as UUID;
    return selectedProject;
  }, [rerunConfig, experimentData, selectedProject]);

  // -----------------------------------------------------------------------
  // Reset state on open
  // -----------------------------------------------------------------------

  useEffect(() => {
    if (!open) return;
    setSession(prev => prev + 1);
    setError(undefined);
    setExecuting(false);
    setTestSetName(null);
    setTestSetMetrics([]);
    setRequirementMetrics([]);
    setReuseDropped(false);
    setTags([]);
    setTestsTagged([]);
    setTestsTaggedMatch(TAG_MATCH.ANY);
    setTestTagOptions([]);
    setRunTarget(
      editingTag || props.testSetTagSeed ? RUN_TARGET.TAG : RUN_TARGET.SETS
    );
    setTestSetTag(editingTag ?? props.testSetTagSeed ?? null);
    setTaggedSets(null);
    setExecutionMode(EXECUTION_MODE.PARALLEL);
    setRepeats(1);
    setScoringTarget(SCORING_TARGET.FRESH);
    setLastTestRun(null);
    setSelectedMetrics([]);
    setMetricMode(METRIC_MODE.REQUIREMENT);
    setSelectedExecutionModelId('');
    setSelectedEvaluationModelId('');
    setSelectedExperiments([]);
    setSelectedTestSet(null);
    setSelectedTestSets([]);
    setPreflightEnabled(true);
    resetPreflight();
    setPreflightCorrelationId('');

    if (cfg.projectEditable) {
      // The session's active project filters the endpoints.
      const activeId = readActiveProjectId();
      setSelectedProject(activeId ? (activeId as UUID) : null);
      setSelectedEndpoint(null);
    } else if (experimentData) {
      setSelectedProject(experimentData.experiment.project_id as UUID);
      setSelectedEndpoint(null);
      // Initialise internal version selection: use pre-seed from grid checkboxes,
      // falling back to the latest version if none are provided.
      const preseed = experimentData.initialVersionHashes;
      if (preseed && preseed.size > 0) {
        setInternalVersionHashes(new Set(preseed));
      } else {
        const versions = experimentData.experiment.versions;
        const latest = versions[versions.length - 1];
        setInternalVersionHashes(
          latest ? new Set([latest.version]) : new Set()
        );
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  // `runExperiment` mode filters endpoints to the experiment's project as
  // soon as the shared endpoints list resolves (the general
  // "filter endpoints when project changes" effect below skips this mode).
  useEffect(() => {
    if (mode !== 'runExperiment' || !experimentData) return;
    setFilteredEndpoints(
      endpoints.filter(
        e => e.project_id === experimentData.experiment.project_id
      )
    );
  }, [mode, experimentData, endpoints]);

  // -----------------------------------------------------------------------
  // Load test sets (newTestRun & runExperiment modes)
  // -----------------------------------------------------------------------

  useEffect(() => {
    if (!open || !isAuthenticated(status)) return;
    if (cfg.testSetMode === 'fixed') return;
    let mounted = true;
    const load = async () => {
      try {
        const res = await apiFactory
          .getTestSetsClient()
          .getTestSets({ limit: 100 });
        if (mounted) setTestSets(Array.isArray(res?.data) ? res.data : []);
      } catch {
        if (mounted) setTestSets([]);
      }
    };
    load();
    return () => {
      mounted = false;
    };
  }, [open, status, cfg.testSetMode, apiFactory]);

  // -----------------------------------------------------------------------
  // Test set info + metrics (executeTestSet & rerunTestRun)
  // -----------------------------------------------------------------------

  useEffect(() => {
    if (!open) return;
    const testSetId = executeTestSetId ?? rerunConfig?.testSetId ?? null;
    if (!testSetId) return;

    let mounted = true;
    const load = async () => {
      try {
        const client = apiFactory.getTestSetsClient();
        const testSet = await client.getTestSet(testSetId);
        if (!mounted) return;
        setTestSetName(testSet?.name ?? null);
        setTestSetType(testSet?.test_set_type?.type_value || null);

        const metrics = await client.getTestSetMetrics(testSetId);
        if (!mounted) return;
        setTestSetMetrics(metrics || []);

        if (mode === 'executeTestSet' && !editingSchedule) {
          setMetricMode(
            metrics?.length > 0 ? METRIC_MODE.TEST_SET : METRIC_MODE.REQUIREMENT
          );
        }
      } catch {
        if (mounted) {
          setTestSetName(UNKNOWN_TEST_SET_NAME);
          setTestSetType(null);
          setTestSetMetrics([]);
          setMetricMode(METRIC_MODE.REQUIREMENT);
        }
      }
    };
    load();
    return () => {
      mounted = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- editingSchedule is fixed while open
  }, [open, executeTestSetId, rerunConfig?.testSetId, mode, apiFactory]);

  // The list hands over ids only, and its rows may sit past the first page of
  // options, so the chosen sets are fetched by id rather than looked up locally.
  const gridTestSetIdsKey = (gridTestSetIds ?? []).join(',');
  useEffect(() => {
    if (!open || !gridTestSetIds || gridTestSetIds.length === 0) return;
    let mounted = true;
    setSeedingTestSets(true);
    apiFactory
      .getTestSetsClient()
      .getTestSets({
        limit: gridTestSetIds.length,
        $filter: idsFilter(gridTestSetIds),
      })
      .then(page => {
        if (!mounted) return;
        // Keep the list's order, so the chips read the way the rows did.
        const byId = new Map(page.data.map(set => [String(set.id), set]));
        setSelectedTestSets(
          gridTestSetIds
            .map(id => byId.get(id))
            .filter((set): set is TestSet => !!set)
        );
      })
      .catch(() => {
        if (mounted) setSelectedTestSets([]);
      })
      .finally(() => {
        if (mounted) setSeedingTestSets(false);
      });
    return () => {
      mounted = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- keyed on the ids, not the array
  }, [open, gridTestSetIdsKey, apiFactory]);

  // One set picked in the test sets list: name it in "What to run".
  const singleGridTestSetId =
    gridTestSetIds && gridTestSetIds.length === 1 ? gridTestSetIds[0] : null;
  useEffect(() => {
    if (!open || !singleGridTestSetId) return;
    let mounted = true;
    apiFactory
      .getTestSetsClient()
      .getTestSet(singleGridTestSetId)
      .then(testSet => {
        if (mounted) setTestSetName(testSet?.name ?? null);
      })
      .catch(() => {
        if (mounted) setTestSetName(UNKNOWN_TEST_SET_NAME);
      });
    return () => {
      mounted = false;
    };
  }, [open, singleGridTestSetId, apiFactory]);

  // Editing a schedule: start from what its runs use now.
  useEffect(() => {
    if (!open || !editingSchedule) return;
    const settings = editingSchedule.run_settings;
    setTestsTagged(settings.tests_tagged ?? []);
    setTestsTaggedMatch(
      settings.tests_tagged_match === TAG_MATCH.ALL
        ? TAG_MATCH.ALL
        : TAG_MATCH.ANY
    );
    setExecutionMode(settings.execution_mode ?? EXECUTION_MODE.PARALLEL);
    setRepeats(settings.repeats ?? 1);
    setSelectedExecutionModelId(settings.execution_model_id ?? '');
    setSelectedEvaluationModelId(settings.evaluation_model_id ?? '');
    if (
      settings.metrics_source === MetricsSource.EXECUTION_TIME &&
      settings.metrics.length > 0
    ) {
      setMetricMode(METRIC_MODE.CUSTOM);
      setSelectedMetrics(
        settings.metrics.map(m => ({ id: m.id as UUID, name: m.name }))
      );
    } else {
      setMetricMode(
        settings.metrics_source === MetricsSource.TEST_SET ||
          settings.metrics_source === MetricsSource.TEST_SET_AND_REQUIREMENT
          ? METRIC_MODE.TEST_SET
          : METRIC_MODE.REQUIREMENT
      );
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- fill once per open
  }, [open]);

  // Pick the schedule's endpoint once the endpoint list has it.
  const endpointSeeded = useRef(false);
  useEffect(() => {
    if (!open) {
      endpointSeeded.current = false;
      return;
    }
    const id = editingSchedule?.endpoint?.id ?? props.endpointSeed;
    if (!id || endpointSeeded.current) return;
    if (filteredEndpoints.some(e => e.id === id)) {
      endpointSeeded.current = true;
      setSelectedEndpoint(id as UUID);
    }
  }, [open, editingSchedule, filteredEndpoints, props.endpointSeed]);

  // Rerun: pre-fill metrics from original attributes. Models are NOT
  // carried forward so the rerun picks up the user's current defaults
  // instead of the model that happened to be active on the original run.
  useEffect(() => {
    if (!open || mode !== 'rerunTestRun' || !rerunConfig) return;
    setRepeats(rerunConfig.originalAttributes?.repeats ?? 1);
    setTestsTagged(rerunConfig.originalAttributes?.tests_tagged ?? []);
    setTestsTaggedMatch(
      rerunConfig.originalAttributes?.tests_tagged_match === TAG_MATCH.ALL
        ? TAG_MATCH.ALL
        : TAG_MATCH.ANY
    );
    const origMetrics = rerunConfig.originalAttributes?.metrics;
    if (origMetrics && origMetrics.length > 0) {
      setMetricMode(METRIC_MODE.CUSTOM);
      setSelectedMetrics(
        origMetrics.map(m => ({
          id: m.id as UUID,
          name: m.name,
          target: m.target,
        }))
      );
    }
    setSelectedExecutionModelId('');
    setSelectedEvaluationModelId('');
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, mode]);

  // Rerun: pre-fill experiment from original run
  useEffect(() => {
    if (!open || mode !== 'rerunTestRun') return;
    const origRef = rerunConfig?.originalAttributes?.parameters_ref;
    const origExpId = origRef?.experiment_id;
    if (!origExpId) {
      setSelectedExperiments([]);
      return;
    }

    let cancelled = false;
    const load = async () => {
      try {
        const exp = await apiFactory
          .getParametersClient()
          .getExperiment(origExpId);
        if (cancelled) return;
        const version = origRef?.version || exp.latest_version;
        if (!version) {
          setSelectedExperiments([]);
          return;
        }
        setSelectedExperiments([
          {
            experiment_id: exp.id,
            experiment_name: exp.name,
            version,
          },
        ]);
      } catch {
        if (!cancelled) setSelectedExperiments([]);
      }
    };
    load();
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, mode]);

  // -----------------------------------------------------------------------
  // Filter endpoints when project changes
  // -----------------------------------------------------------------------

  useEffect(() => {
    if (!ENDPOINT_PICKING_MODES.has(mode)) return;
    // When a project is selected filter to its endpoints; otherwise show all
    const filtered = selectedProject
      ? endpoints.filter(e => e.project_id === selectedProject)
      : endpoints;
    setFilteredEndpoints(filtered);
    // Keep a selection that is still listed; otherwise pick the only endpoint, if there is one.
    const onlyEndpoint =
      filtered.length === 1 ? (filtered[0].id as UUID) : null;
    setSelectedEndpoint(prev =>
      prev && filtered.some(e => e.id === prev) ? prev : onlyEndpoint
    );
    setEndpointAutoPicked(onlyEndpoint !== null);
    // Only once the list has actually been fetched. Disabled and in-flight
    // queries both hand over nothing, and an empty list is a real answer only
    // when it came from the server.
    if (open && rawEndpoints !== undefined) setEndpointDecidedFor(session);
    // `open` re-runs this on every open, after the open reset cleared the endpoint.
  }, [open, selectedProject, endpoints, mode, rawEndpoints, session]);

  // Clear experiments on project switch (project-scoped)
  useEffect(() => {
    if (cfg.experimentsEditable) setSelectedExperiments([]);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedProject]);

  // -----------------------------------------------------------------------
  // Scoring target: fetch last test run (executeTestSet)
  // -----------------------------------------------------------------------

  useEffect(() => {
    if (
      mode !== 'executeTestSet' ||
      !executeTestSetId ||
      !selectedEndpoint ||
      !open
    ) {
      if (mode === 'executeTestSet') {
        setLastTestRun(null);
        setScoringTarget(SCORING_TARGET.FRESH);
      }
      return;
    }
    let mounted = true;
    const load = async () => {
      try {
        const result = await apiFactory
          .getTestSetsClient()
          .getLastTestRun(executeTestSetId, selectedEndpoint);
        if (mounted) {
          setLastTestRun(result);
          setScoringTarget(SCORING_TARGET.FRESH);
        }
      } catch {
        if (mounted) {
          setLastTestRun(null);
          setScoringTarget(SCORING_TARGET.FRESH);
        }
      }
    };
    load();
    return () => {
      mounted = false;
    };
  }, [mode, selectedEndpoint, executeTestSetId, open, apiFactory]);

  // -----------------------------------------------------------------------
  // Field handlers
  // -----------------------------------------------------------------------

  const handleMetricModeChange = (next: MetricMode) => {
    setMetricMode(next);
    if (next !== METRIC_MODE.CUSTOM) setSelectedMetrics([]);
  };

  const handleAddMetric = (metric: SelectedMetricChoice) => {
    setSelectedMetrics(prev =>
      prev.some(m => m.id === metric.id) ? prev : [...prev, { ...metric }]
    );
  };

  const handleMetricTargetChange = (
    metricId: UUID,
    target: MetricTarget | undefined
  ) => {
    setSelectedMetrics(prev =>
      prev.map(m => (m.id === metricId ? { ...m, target } : m))
    );
  };

  const runTargets = scoringTarget === SCORING_TARGET.REUSE;

  const handleRemoveMetric = (metricId: UUID) => {
    setSelectedMetrics(prev => prev.filter(m => m.id !== metricId));
  };

  const handleToggleVersion = (version: string) => {
    setInternalVersionHashes(prev => {
      const next = new Set(prev);
      if (next.has(version)) {
        next.delete(version);
      } else {
        next.add(version);
      }
      return next;
    });
  };

  const handleWhenChange = (next: RunWhen) => {
    setWhen(next);
    if (next === RUN_WHEN.NOW) {
      setReuseDropped(false);
      return;
    }
    // Scheduled runs always call the endpoint, so reusing outputs is off.
    if (scoringTarget === SCORING_TARGET.REUSE) {
      setScoringTarget(SCORING_TARGET.FRESH);
      setReuseDropped(true);
    }
    setScheduleForm(prev => ({ ...prev, repeat: next === RUN_WHEN.REPEAT }));
  };

  // -----------------------------------------------------------------------
  // Resolve test set IDs + endpoint ID for execution
  // -----------------------------------------------------------------------

  const byTag =
    Boolean(editingTag) ||
    (mode === 'newTestRun' && runTarget === RUN_TARGET.TAG);

  /** Sets picked by hand, each becoming its own run. One or several. */
  const bySeveralSets =
    mode === 'createFromGrid' ||
    (mode === 'newTestRun' && runTarget === RUN_TARGET.SETS);

  const handleRunTargetChange = (next: RunTarget) => {
    setRunTarget(next);
    setTestsTagged([]);
  };

  useEffect(() => {
    if (!open || !byTag) return;
    let mounted = true;
    apiFactory
      .getTagsClient()
      .getTags({
        limit: 100,
        sort_by: 'name',
        sort_order: 'asc',
        $filter: tagsOnEntityFilter(EntityType.TEST_SET),
      })
      .then(tags => {
        // A name can have a tag row per project; sets match by name.
        if (mounted) setSetTagOptions([...new Set(tags.map(tag => tag.name))]);
      })
      .catch(() => {
        if (mounted) setSetTagOptions([]);
      });
    return () => {
      mounted = false;
    };
  }, [open, byTag, apiFactory]);

  useEffect(() => {
    setTaggedSets(null);
    if (!open || !byTag || !testSetTag) return;
    let mounted = true;
    apiFactory
      .getTestSetsClient()
      .getTestSets({
        limit: 100,
        sort_by: 'name',
        sort_order: 'asc',
        $filter: anyTagFilter([testSetTag]),
      })
      .then(page => {
        if (mounted)
          setTaggedSets(
            page.data.map(set => ({ id: String(set.id), name: set.name }))
          );
      })
      .catch(() => {
        if (mounted) setTaggedSets([]);
      });
    return () => {
      mounted = false;
    };
  }, [open, byTag, testSetTag, apiFactory]);

  const resolveTestSetIds = (): string[] => {
    switch (mode) {
      case 'executeTestSet':
        if (byTag) return (taggedSets ?? []).map(set => set.id);
        return [props.data.testSetId];
      case 'newTestRun':
        if (byTag) return (taggedSets ?? []).map(set => set.id);
        return selectedTestSets.map(set => String(set.id));
      case 'runExperiment':
        return selectedTestSet ? [selectedTestSet.id as string] : [];
      case 'rerunTestRun':
        return [props.data.testSetId];
      case 'createFromGrid':
        return selectedTestSets.map(set => String(set.id));
    }
  };

  // Outputs belong to one set's run, so the server refuses to reuse them unless
  // exactly one set runs. Read from what will run, not from which control picked
  // it: one set chosen under "These test sets" can reuse, a second one cannot.
  const severalSetsWillRun = byTag || resolveTestSetIds().length > 1;
  // Whether anything has been picked yet, so wording about "these sets" has
  // something to point at.
  const someSetChosen = byTag
    ? Boolean(testSetTag)
    : resolveTestSetIds().length > 0;
  useEffect(() => {
    if (severalSetsWillRun) setScoringTarget(SCORING_TARGET.FRESH);
  }, [severalSetsWillRun]);

  // The tags on the chosen sets' tests, for "Tags on the tests". Every tag any
  // chosen set carries: a set left with nothing to run is left out of the batch
  // and named before it starts, so narrowing this to the tags they all share
  // would hide choices the batch handles perfectly well.
  const testSetIdsKey = resolveTestSetIds().join(',');
  useEffect(() => {
    if (!open || !testSetIdsKey) {
      setTestTagOptions([]);
      return;
    }
    let mounted = true;
    const client = apiFactory.getTestSetsClient();
    Promise.all(
      testSetIdsKey.split(',').map(id => client.getTestSetTestTags(id))
    )
      .then(perSet => {
        if (!mounted) return;
        const counts = new Map<string, number>();
        perSet.flat().forEach(tag => {
          counts.set(tag.name, (counts.get(tag.name) ?? 0) + tag.test_count);
        });
        setTestTagOptions(
          [...counts]
            .map(([name, test_count]) => ({ name, test_count }))
            .sort((a, b) => a.name.localeCompare(b.name))
        );
      })
      .catch(() => {
        if (mounted) setTestTagOptions([]);
      });
    return () => {
      mounted = false;
    };
  }, [open, testSetIdsKey, apiFactory]);

  const resolveEndpointId = (): string | null => {
    if (mode === 'rerunTestRun') return props.data.endpointId;
    return selectedEndpoint;
  };

  // The requirement metrics a run of one test set judges, read when they are the source.
  const singleTestSetId = executeTestSetId ?? rerunConfig?.testSetId ?? null;
  const [requirementMetrics, setRequirementMetrics] = useState<TestSetMetric[]>(
    []
  );
  useEffect(() => {
    if (!open || metricMode !== METRIC_MODE.REQUIREMENT || !singleTestSetId) {
      return;
    }
    let mounted = true;
    setRequirementMetrics([]);
    apiFactory
      .getTestSetsClient()
      .getTestSetMetrics(singleTestSetId, 'requirements')
      .then(metrics => mounted && setRequirementMetrics(metrics ?? []))
      .catch(() => mounted && setRequirementMetrics([]));
    return () => {
      mounted = false;
    };
  }, [open, metricMode, singleTestSetId, apiFactory]);

  // The metrics the run will judge, from whichever source is chosen.
  const runMetrics = useMemo((): SelectedMetric[] => {
    if (metricMode === METRIC_MODE.CUSTOM) return selectedMetrics;
    if (!singleTestSetId) return [];
    const source =
      metricMode === METRIC_MODE.TEST_SET ? testSetMetrics : requirementMetrics;
    return source.map(metric => ({
      id: metric.id,
      name: metric.name,
      savedTarget: metric.config?.target?.on ?? null,
    }));
  }, [
    metricMode,
    selectedMetrics,
    testSetMetrics,
    requirementMetrics,
    singleTestSetId,
  ]);

  // Metrics the endpoint can't give anything to judge, said under each one.
  const reportEndpointId = resolveEndpointId() ?? '';
  const wantsReport = open && runMetrics.length > 0;
  const { data: endpointReport } = useEndpointReport(
    reportEndpointId,
    undefined,
    wantsReport
  );
  const unjudgeable = useMemo(
    () =>
      wantsReport
        ? unjudgeableNotes(
            runMetrics,
            endpointReport,
            endpoints.find(e => e.id === reportEndpointId)?.name
          )
        : {},
    [wantsReport, runMetrics, endpointReport, endpoints, reportEndpointId]
  );

  const resolveExperiments = (): SelectedExperiment[] => {
    if (mode === 'runExperiment') {
      return Array.from(internalVersionHashes).map(hash => ({
        experiment_id: props.data.experiment.id,
        experiment_name: props.data.experiment.name,
        version: hash,
      }));
    }
    return selectedExperiments;
  };

  // -----------------------------------------------------------------------
  // Execute
  // -----------------------------------------------------------------------

  const preflightRequestRef = useRef<{
    testSetIds: string[];
    endpointId: string;
    correlationId: string;
  } | null>(null);

  // A second complete event for the same run must not queue the run twice.
  const preflightSettledRef = useRef<string | null>(null);

  const resetPreflight = useCallback(() => {
    preflightSettledRef.current = null;
    setPreflightStarted(false);
    setPreflightAnswered(false);
    setPreflightOutcome(null);
    setPreflightChecks([]);
  }, []);

  const startPreflight = () => {
    setError(undefined);
    const testSetIds = resolveTestSetIds();
    const endpointId = resolveEndpointId();
    if (!endpointId || testSetIds.length === 0) return;

    const correlationId = safeRandomUUID();
    setPreflightCorrelationId(correlationId);
    setPreflightTestSetCount(testSetIds.length);

    preflightRequestRef.current = {
      testSetIds,
      endpointId,
      correlationId,
    };

    preflightSettledRef.current = null;
    setPreflightChecks([]);
    setPreflightAnswered(false);
    setPreflightOutcome(null);
    setPreflightStarted(true);
  };

  const firePreflightPost = useCallback(async () => {
    const req = preflightRequestRef.current;
    if (!req) return;

    try {
      const preflightClient = apiFactory.getPreflightClient();
      const response = await preflightClient.runPreflightChecks({
        test_set_ids: req.testSetIds,
        endpoint_id: req.endpointId,
        correlation_id: req.correlationId,
        scoring_target: scoringTarget,
        metric_mode: metricMode,
        selected_metrics:
          metricMode === METRIC_MODE.CUSTOM
            ? selectedMetrics.map(m =>
                requestMetric(m, scoringTarget === SCORING_TARGET.REUSE)
              )
            : undefined,
        execution_model_id: selectedExecutionModelId || undefined,
        evaluation_model_id: selectedEvaluationModelId || undefined,
        mode: 'async',
      });

      setPreflightChecks(response.checks);
      setPreflightAnswered(true);
    } catch (err) {
      setError(getApiErrorMessage(err, 'Failed to start preflight checks'));
      setPreflightStarted(false);
    }
  }, [
    apiFactory,
    scoringTarget,
    metricMode,
    selectedMetrics,
    selectedExecutionModelId,
    selectedEvaluationModelId,
  ]);

  const customMetricsPayload = () =>
    metricMode === METRIC_MODE.CUSTOM && selectedMetrics.length > 0
      ? selectedMetrics.map(m => requestMetric(m, runTargets))
      : null;

  // Stored replies are scored once: playing them again would read the same reply.
  const reusesOutputs = scoringTarget === SCORING_TARGET.REUSE;
  const timesEach = reusesOutputs ? 1 : repeats;

  const doExecute = async () => {
    const testSetIds = resolveTestSetIds();
    const endpointId = resolveEndpointId();
    if (!endpointId || testSetIds.length === 0) return;

    setExecuting(true);
    try {
      const experiments = resolveExperiments();

      const baseAttributes: Record<string, unknown> = {
        execution_mode: executionMode,
        // Recorded so the run's Configuration tab reports the choice that was actually
        // made. It used to be honoured here and then dropped, leaving the tab to
        // default it to "on" for every run, including ones where it was turned off.
        run_preflight_checks: preflightEnabled,
        ...(timesEach > 1 ? { repeats: timesEach } : {}),
      };

      const metrics = customMetricsPayload();
      if (metrics) baseAttributes.metrics = metrics;

      if (selectedExecutionModelId) {
        baseAttributes.execution_model_id = selectedExecutionModelId;
      }
      if (selectedEvaluationModelId) {
        baseAttributes.evaluation_model_id = selectedEvaluationModelId;
      }

      if (testsTagged.length > 0) {
        baseAttributes.tests_tagged = testsTagged;
        baseAttributes.tests_tagged_match = testsTaggedMatch;
      }

      if (scoringTarget === SCORING_TARGET.REUSE) {
        if (mode === 'rerunTestRun' && rerunConfig?.testRunId) {
          baseAttributes.reference_test_run_id = rerunConfig.testRunId;
        } else if (lastTestRun) {
          baseAttributes.reference_test_run_id = lastTestRun.id;
        }
      }

      const outcome = await executeBatchedTestRuns({
        testRunsClient: apiFactory.getTestRunsClient(),
        ...(byTag && testSetTag ? { testSetTag } : { testSetIds }),
        endpointId,
        selectedExperiments: experiments,
        baseAttributes,
      });

      if (tags.length > 0) {
        try {
          let organizationId: string;
          if (mode === 'rerunTestRun') {
            const ep = await apiFactory
              .getEndpointsClient()
              .getEndpoint(endpointId);
            organizationId = ep.organization_id as string;
          } else {
            const epObj =
              filteredEndpoints.find(e => e.id === endpointId) ??
              endpoints.find(e => e.id === endpointId);
            if (epObj?.organization_id) {
              organizationId = epObj.organization_id;
            } else {
              const ep = await apiFactory
                .getEndpointsClient()
                .getEndpoint(endpointId);
              organizationId = ep.organization_id as string;
            }
          }

          await assignTagsToRuns({
            outcome,
            tags,
            organizationId,
          });
        } catch (tagError) {
          console.error('Failed to assign tags to test run(s):', tagError);
        }
      }

      const runCount = outcome.members.length;
      notifications.show(
        runCount > 1
          ? `Queued a batch of ${plural(runCount, 'test run')}`
          : 'Test execution queued successfully',
        { severity: 'success', autoHideDuration: 5000 }
      );

      onExecuted?.(outcome);
      onSuccess?.();
      onClose();
    } catch (err) {
      setError(
        asQuotaError(err)?.notice ??
          getApiErrorMessage(err, 'Failed to execute')
      );
    } finally {
      setExecuting(false);
    }
  };

  const saveScheduleSettings = async (
    schedule: TestRunScheduleDetail,
    endpointId: string,
    runSettings: NonNullable<TestRunScheduleUpdate['run_settings']>
  ) => {
    // Send only the timing that changed: changing it clears moved and skipped runs.
    const spec = changedFields(
      toScheduleSpec(fromSchedule(schedule)),
      toScheduleSpec(scheduleForm)
    );
    await apiFactory.getTestRunSchedulesClient().update(schedule.id, {
      ...spec,
      ...(endpointId !== schedule.endpoint?.id
        ? { endpoint_id: endpointId }
        : {}),
      run_settings: runSettings,
    });
    await queryClient.invalidateQueries({ queryKey: scheduleKeys.all() });
    notifications.show(`Saved ${schedule.name}`, { severity: 'success' });
    onSuccess?.();
    onClose();
  };

  const doSchedule = async () => {
    const testSetIds = resolveTestSetIds();
    const endpointId = resolveEndpointId();
    if (!endpointId || (!byTag && testSetIds.length === 0)) return;
    if (byTag && !testSetTag) return;
    setExecuting(true);
    try {
      const metrics = customMetricsPayload();
      const runSettings = {
        execution_options: {
          execution_mode: executionMode,
          run_preflight_checks: preflightEnabled,
          ...(timesEach > 1 ? { repeats: timesEach } : {}),
        },
        ...(metrics ? { metrics } : {}),
        // The selectors use '' for "default model"; the API wants null.
        execution_model_id: selectedExecutionModelId || null,
        evaluation_model_id: selectedEvaluationModelId || null,
        // Always sent: saving a schedule replaces all its run settings.
        tests_tagged: testsTagged,
        tests_tagged_match: testsTaggedMatch,
      };
      if (editingSchedule) {
        await saveScheduleSettings(editingSchedule, endpointId, runSettings);
        return;
      }
      const created = await apiFactory.getTestRunSchedulesClient().create({
        ...(byTag && testSetTag
          ? { test_set_tag: testSetTag }
          : testSetIds.length > 1
            ? { test_set_ids: testSetIds }
            : { test_set_id: testSetIds[0] }),
        endpoint_id: endpointId,
        schedule: toScheduleSpec(scheduleForm),
        run_settings: runSettings,
      });
      const first = created[0];
      notifications.show(
        created.length > 1
          ? `Created ${created.length} schedules`
          : first?.next_run_at
            ? `Scheduled ${first.name}. Next run ${formatRunTime(first.next_run_at, first.timezone)}.`
            : 'Schedule created',
        { severity: 'success', autoHideDuration: 6000 }
      );
      await queryClient.invalidateQueries({ queryKey: scheduleKeys.all() });
      onSuccess?.();
      onClose();
    } catch (err) {
      if (getApiErrorStatus(err) === 403) {
        setError(
          editingSchedule
            ? "You don't have permission to change this schedule."
            : "You don't have permission to schedule runs in this project."
        );
        return;
      }
      setError(
        getApiErrorMessage(
          err,
          editingSchedule
            ? 'Could not save the schedule'
            : 'Failed to schedule the run'
        )
      );
    } finally {
      setExecuting(false);
    }
  };

  const handlePreflightOutcome = (outcome: PreflightOutcome) => {
    if (preflightSettledRef.current === preflightCorrelationId) return;
    preflightSettledRef.current = preflightCorrelationId;
    setPreflightOutcome(outcome);
    // Nothing to tell the user about, so the Run they already pressed goes through.
    if (outcome.kind === 'passed') doExecute();
  };

  const handleExecute = async () => {
    if (scheduleMode) {
      await doSchedule();
      return;
    }
    if (!preflightEnabled) {
      await doExecute();
      return;
    }
    // The checks have had their say, so this press is the run: warnings are the
    // user's call, and a pass that got here means the automatic run failed and is
    // being retried. Only a failure or a timeout sends the checks round again.
    if (
      preflightOutcome?.kind === 'warning' ||
      preflightOutcome?.kind === 'passed'
    ) {
      await doExecute();
      return;
    }
    startPreflight();
  };

  // What the checks were run against. Any change to it makes the result stale, so
  // the drawer drops it and the Run button goes back to running the checks.
  const preflightSignature = JSON.stringify({
    testSetIds: resolveTestSetIds(),
    endpointId: resolveEndpointId(),
    scoringTarget,
    metricMode,
    metrics: selectedMetrics.map(m => [m.id, m.target ?? null]),
    executionModelId: selectedExecutionModelId,
    evaluationModelId: selectedEvaluationModelId,
  });
  useEffect(() => {
    resetPreflight();
  }, [preflightSignature, resetPreflight]);

  // -----------------------------------------------------------------------
  // Form validity
  // -----------------------------------------------------------------------

  // Proactive quota gate: mirrors the backend's TEST_EXECUTIONS check on the
  // execute endpoints, which refuses a run whose tests don't fit in what's
  // left, so the button is disabled before a request goes out at all rather
  // than only after it comes back 402. Not a replacement for that check --
  // usage can change between render and submit, and only the backend sees
  // runs still in flight -- so the server-side gate is still authoritative.
  // Until the test count loads it counts one test, which fails open.
  //
  // Compares against `ceiling`, not `limit`: on a soft tier those differ by
  // the overage tolerance, and gating on `limit` would disable the button
  // for an org the backend would still happily accept -- erasing exactly the
  // grace band the tier grants.
  const runsPerSet = Math.max(resolveExperiments().length, 1);
  const runTestCount = useRunTestCount(
    resolveTestSetIds(),
    Math.max(resolveExperiments().length, 1),
    open,
    testsTagged,
    testsTaggedMatch
  );
  const executionQuota = useQuotaGate(
    QuotaResource.TEST_EXECUTIONS,
    (runTestCount?.total ?? 1) * timesEach
  );

  // A set with nothing matching is left out by the server rather than refusing the
  // whole batch, so the drawer names those sets before the run rather than after.
  const emptySetNames = useMemo(() => {
    if (!runTestCount) return [];
    return resolveTestSetIds()
      .filter(id => runTestCount.perSet[id] === 0)
      .map(
        id =>
          taggedSets?.find(s => s.id === id)?.name ??
          selectedTestSets.find(s => String(s.id) === id)?.name ??
          testSetName ??
          id
      );
    // eslint-disable-next-line react-hooks/exhaustive-deps -- resolveTestSetIds reads current state
  }, [runTestCount, taggedSets, selectedTestSets, testSetName]);
  const { sets: runningSetCount, runs: runningRunCount } = runsAfterEmptySets(
    resolveTestSetIds().length,
    emptySetNames.length,
    runsPerSet
  );

  const canExecute = useMemo(() => {
    const endpointId = resolveEndpointId();
    const testSetIds = resolveTestSetIds();
    if (!endpointId || testSetIds.length === 0) return false;
    // The server refuses a larger batch; the field says so, so don't send it.
    if (testSetIds.length > MAX_BATCH_RUNS) return false;
    // Every set left out is a batch the server refuses outright. The drawer has
    // already named them, so don't offer a Run that cannot start anything. A
    // schedule resolves its sets at each run time, so this can't be read now.
    if (
      !scheduleMode &&
      runTestCount &&
      testSetIds.length > 0 &&
      runningSetCount === 0
    ) {
      return false;
    }
    if (mode === 'runExperiment' && internalVersionHashes.size === 0)
      return false;
    if (executionQuota.exhausted) return false;
    return true;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    mode,
    selectedEndpoint,
    selectedTestSet,
    runTarget,
    testSetTag,
    taggedSets,
    internalVersionHashes,
    executionQuota.exhausted,
    scheduleMode,
    runTestCount,
    runningSetCount,
    selectedTestSets,
  ]);

  const quotaExhaustedMessage = scheduleMode ? null : executionQuota.notice;
  const selectedEndpointIsSdk =
    filteredEndpoints.find(e => e.id === resolveEndpointId())
      ?.connection_type === 'SDK';
  // Scheduling spends nothing yet, so only the targets and the schedule itself gate it.
  const canSave = scheduleMode
    ? Boolean(resolveEndpointId()) &&
      resolveTestSetIds().length > 0 &&
      !schedulePreviewError
    : canExecute;

  // Effective test set type for multi-turn detection
  const effectiveTestSetType = useMemo(() => {
    if (testSetType) return testSetType;
    if (mode === 'rerunTestRun') return rerunConfig?.testSetType ?? null;
    // Read from the multi picker, which is what `newTestRun` fills in now. Only
    // one set gives a type to go on: several may disagree, and which sets a tag
    // matches is not known until the run starts.
    if (selectedTestSets.length === 1) {
      return selectedTestSets[0].test_set_type?.type_value || null;
    }
    return null;
  }, [testSetType, mode, selectedTestSets, rerunConfig]);

  // Single-turn test sets leave out conversation metrics in the picker.
  const metricTestType = effectiveTestSetType ?? undefined;

  // -----------------------------------------------------------------------
  // Section summaries (shown while a section is folded)
  // -----------------------------------------------------------------------

  // One picked set is named; otherwise it is the count, which is also the run count.
  const severalSetsSummary =
    selectedTestSets.length === 0
      ? 'Choose test sets'
      : selectedTestSets.length === 1
        ? (selectedTestSets[0].name ?? UNKNOWN_TEST_SET_NAME)
        : plural(selectedTestSets.length, 'test set');

  const setNameSummary = byTag
    ? testSetTag
      ? summaryOf(
          `Sets tagged ${testSetTag}`,
          taggedSets && plural(taggedSets.length, 'test set')
        )
      : 'Choose a test set tag'
    : bySeveralSets
      ? severalSetsSummary
      : (rerunConfig?.testSetName ??
        executeTestSetName ??
        selectedTestSet?.name ??
        testSetName ??
        (cfg.testSetMode === 'fixed' ? 'Loading…' : 'Choose a test set'));
  const testSetSummary = summaryOf(
    setNameSummary,
    testsTagged.length > 0 && `tests tagged ${testsTagged.join(', ')}`
  );

  const endpointName =
    rerunConfig?.endpointName ??
    filteredEndpoints.find(e => e.id === selectedEndpoint)?.name;
  const experimentCount = resolveExperiments().length;
  // Waiting is only for the modes that decide the endpoint themselves. In the
  // other two the effect that records the decision never runs, so reading its
  // flag there would hold the section shut and its summary blank for good.
  const endpointPending =
    ENDPOINT_PICKING_MODES.has(mode) &&
    (!open ||
      endpointsLoading ||
      endpointsFetching ||
      endpointDecidedFor !== session);
  const targetSummary = summaryOf(
    endpointPending ? '' : (endpointName ?? 'Choose an endpoint'),
    !scheduleMode &&
      experimentCount > 0 &&
      plural(experimentCount, 'experiment')
  );

  const scoringSummary = summaryOf(
    metricMode === METRIC_MODE.CUSTOM
      ? `Custom metrics (${selectedMetrics.length})`
      : METRIC_MODE_SUMMARY[metricMode],
    selectedEvaluationModelId && 'chosen evaluation model',
    scoringTarget === SCORING_TARGET.REUSE ? 'reused outputs' : 'fresh outputs'
  );

  const whenSummary = RUN_WHEN_LABEL[when];

  const optionsSummary = summaryOf(
    `Each test ${repeatsLabel(timesEach).toLowerCase()}`,
    executionMode,
    preflightEnabled ? 'preflight on' : 'preflight off',
    !scheduleMode && tags.length > 0 && plural(tags.length, 'label')
  );

  const footerSummary = scheduleMode
    ? editingSchedule
      ? null
      : byTag
        ? 'Creates 1 schedule for the tag'
        : resolveTestSetIds().length > 1
          ? `Creates ${plural(resolveTestSetIds().length, 'schedule')}`
          : 'Creates 1 schedule'
    : runningRunCount > 0
      ? summaryOf(
          plural(runningRunCount, 'run'),
          runTestCount ? plural(runTestCount.total, 'test') : false,
          timesEach > 1 && `${repeatsLabel(timesEach)} each`
        )
      : null;

  // -----------------------------------------------------------------------
  // Sections
  // -----------------------------------------------------------------------

  const renderTestSetsField = () => (
    <TestSetsField
      testSets={testSets}
      value={selectedTestSets}
      onChange={next => {
        setSelectedTestSets(next);
        setTestsTagged([]);
      }}
      maxSets={MAX_BATCH_RUNS}
      loading={seedingTestSets}
    />
  );

  const renderTestSetField = () => {
    if (mode === 'newTestRun') {
      return (
        <>
          <RunTargetToggle value={runTarget} onChange={handleRunTargetChange} />
          {byTag ? (
            <TestSetTagField
              tags={setTagOptions}
              value={testSetTag}
              onChange={tag => {
                setTestSetTag(tag);
                setTestsTagged([]);
              }}
              setNames={(taggedSets ?? []).map(set => set.name)}
              loading={Boolean(testSetTag) && taggedSets === null}
            />
          ) : (
            renderTestSetsField()
          )}
        </>
      );
    }
    if (cfg.testSetMode === 'single') {
      return (
        <TestSetField
          testSets={testSets}
          value={selectedTestSet}
          onChange={testSet => {
            setSelectedTestSet(testSet);
            setTestsTagged([]);
          }}
        />
      );
    }
    if (cfg.testSetMode === 'multi') return renderTestSetsField();
    if (editingTag) {
      return <FixedField label="Test sets" value={setNameSummary} />;
    }
    return <FixedField label="Test Set" value={setNameSummary} />;
  };

  const renderEndpointField = () =>
    cfg.endpointEditable ? (
      <EndpointField
        endpoints={filteredEndpoints}
        value={selectedEndpoint}
        onChange={setSelectedEndpoint}
        loading={endpointsLoading}
      />
    ) : (
      <FixedField label="Endpoint" value={rerunConfig?.endpointName ?? ''} />
    );

  const renderExperiments = () => {
    if (experimentData) {
      return (
        <ExperimentVersionPicker
          experiment={experimentData.experiment}
          selected={internalVersionHashes}
          onToggle={handleToggleVersion}
        />
      );
    }
    if (!cfg.experimentsEditable || !effectiveProjectId) return null;
    if (scheduleMode) {
      return (
        <Typography variant="body2" color="text.secondary">
          Scheduled runs run without an experiment.
        </Typography>
      );
    }
    return (
      <ExperimentPicker
        selected={selectedExperiments}
        onChange={setSelectedExperiments}
        onAdd={() => setExperimentsDrawerOpen(true)}
      />
    );
  };

  const reuseCaption = scheduleMode
    ? 'Scheduled runs always call the endpoint'
    : mode === 'rerunTestRun'
      ? 'Re-score outputs from this test run'
      : lastTestRun
        ? 'Re-score outputs from the latest test run'
        : 'No previous test run available';

  // With more than one set there is no single type to read, and any of them may
  // be multi-turn, so offer the field rather than hide it on a guess.
  const showExecutionModel =
    effectiveTestSetType === 'Multi-Turn' ||
    mode === 'createFromGrid' ||
    severalSetsWillRun;

  // -----------------------------------------------------------------------
  // Title and save button
  // -----------------------------------------------------------------------

  const title = editingSchedule
    ? `Edit ${editingSchedule.name}`
    : scheduleMode
      ? resolveTestSetIds().length > 1
        ? 'Schedule Test Sets'
        : 'Schedule Test Set'
      : mode === 'createFromGrid'
        ? selectedTestSets.length === 1
          ? 'Execute Test Set'
          : 'Execute Test Sets'
        : cfg.title;

  const baseSaveButtonText = editingSchedule
    ? 'Save'
    : scheduleMode
      ? 'Schedule Run'
      : mode === 'createFromGrid'
        ? selectedTestSets.length === 1
          ? 'Run Test Set'
          : 'Run Test Sets'
        : cfg.saveButtonText;

  const preflightRunning = preflightStarted && !preflightOutcome;
  // The panel mounts with Run, because it is what subscribes and fires the
  // request, but it only takes the drawer over once the request answers with
  // the checks it will run. Showing it earlier meant guessing how many rows to
  // hold space for, and being one out whenever a multi-turn set was in the run.
  const showChecks = preflightStarted && preflightAnswered;
  const saveButtonText = scheduleMode
    ? baseSaveButtonText
    : preflightRunning
      ? 'Checking…'
      : preflightOutcome?.kind === 'warning'
        ? 'Execute Anyway'
        : preflightOutcome?.kind === 'passed'
          ? 'Execute'
          : preflightOutcome?.kind === 'failed' ||
              preflightOutcome?.kind === 'timeout'
            ? 'Run Checks Again'
            : baseSaveButtonText;

  // -----------------------------------------------------------------------
  // Render
  // -----------------------------------------------------------------------

  return (
    <BaseDrawer
      open={open}
      onClose={onClose}
      title={showChecks ? 'Preflight checks' : title}
      onBack={showChecks ? resetPreflight : undefined}
      loading={endpointsLoading || executing}
      error={error ?? quotaExhaustedMessage}
      onSave={handleExecute}
      saveDisabled={!canSave || preflightRunning}
      saveButtonText={saveButtonText}
      loadingText={
        editingSchedule
          ? 'Saving...'
          : scheduleMode
            ? 'Scheduling...'
            : undefined
      }
      footerSummary={footerSummary}
    >
      {endpointsLoading ? (
        <Box sx={{ display: 'flex', justifyContent: 'center', p: 3 }}>
          <CircularProgress />
        </Box>
      ) : (
        // Keyed per opening so each section starts from that opening's default fold.
        // Hidden rather than unmounted while the checks are up: Back comes straight
        // back to the filled-in form, and its pending requests are not restarted.
        <Box
          key={session}
          sx={{
            display: showChecks ? 'none' : 'flex',
            flexDirection: 'column',
            gap: 2,
          }}
        >
          <RunDrawerSection title="What to run" summary={testSetSummary}>
            {renderTestSetField()}
            {/* Always here, never only once its tags have loaded: appearing
                after the sets were picked moved everything below it. With no
                tags chosen the row reads "All tests", which is true before the
                tags arrive and after. */}
            <RunDrawerSubSection
              title="Tests to run"
              summary={
                testsTagged.length > 0
                  ? `Tagged ${testsTagged.join(', ')}`
                  : 'All tests'
              }
              defaultExpanded={testsTagged.length > 0}
            >
              {testTagOptions.length > 0 || testsTagged.length > 0 ? (
                <TestsTaggedField
                  tags={testTagOptions}
                  value={testsTagged}
                  onChange={setTestsTagged}
                  match={testsTaggedMatch}
                  onMatchChange={setTestsTaggedMatch}
                />
              ) : (
                <Typography variant="body2" color="text.secondary">
                  {someSetChosen
                    ? 'The tests in these sets carry no tags, so every test runs.'
                    : 'Pick a test set first. Any tags its tests carry show up here.'}
                </Typography>
              )}
            </RunDrawerSubSection>
            {emptySetNames.length > 0 && (
              <Alert severity="info">
                {emptySetNames.length === 1
                  ? `${emptySetNames[0]} has nothing to run and will be left out.`
                  : `${emptySetNames.length} test sets have nothing to run and will be left out: ${emptySetNames.join(', ')}.`}
              </Alert>
            )}
          </RunDrawerSection>

          <RunDrawerSection
            title="Run against"
            summary={targetSummary}
            // Not until one is picked, or not. Waiting only for the list to
            // load left a gap where the endpoints were in but nothing had been
            // chosen from them, and the section used it to open and then fold
            // itself again a frame later.
            pending={endpointPending}
            collapse={endpointAutoPicked}
          >
            {renderEndpointField()}
            {renderExperiments()}
          </RunDrawerSection>

          <RunDrawerSection
            title="Scoring"
            summary={scoringSummary}
            defaultExpanded={
              mode === 'rerunTestRun' || metricMode === METRIC_MODE.CUSTOM
            }
          >
            <MetricsField
              metricMode={metricMode}
              onMetricModeChange={handleMetricModeChange}
              testSetMetricCount={testSetMetrics.length}
              selectedMetrics={selectedMetrics}
              onAddMetric={handleAddMetric}
              onRemoveMetric={handleRemoveMetric}
              testType={metricTestType}
              onTargetChange={runTargets ? handleMetricTargetChange : undefined}
              unjudgeable={unjudgeable}
            />
            <ModelSelector
              value={selectedEvaluationModelId}
              onChange={setSelectedEvaluationModelId}
              label="Evaluation Model"
              purpose="evaluation"
              hideHelperText
              compact
              fieldSx={drawerOutlinedFieldSx}
              enabled={open}
            />
            <ScoringTargetField
              value={scoringTarget}
              onChange={setScoringTarget}
              reuseCaption={reuseCaption}
              // Only a re-run or the set's last run has outputs to reuse.
              reuseDisabled={
                scheduleMode ||
                severalSetsWillRun ||
                (mode !== 'rerunTestRun' && !lastTestRun)
              }
              reusedRun={mode === 'executeTestSet' ? lastTestRun : null}
              reusingThisRun={mode === 'rerunTestRun'}
            />
          </RunDrawerSection>

          {(canSchedule || editingSchedule) && (
            <RunDrawerSection title="When" summary={whenSummary}>
              <WhenField
                when={when}
                onWhenChange={handleWhenChange}
                allowNow={!editingSchedule}
                form={scheduleForm}
                onFormChange={setScheduleForm}
                onPreviewError={setSchedulePreviewError}
                sdkEndpoint={selectedEndpointIsSdk}
                testSetCount={byTag ? 1 : resolveTestSetIds().length}
                initialForm={
                  editingSchedule ? fromSchedule(editingSchedule) : undefined
                }
                reuseDropped={reuseDropped}
              />
            </RunDrawerSection>
          )}

          <RunDrawerSection
            title="More options"
            summary={optionsSummary}
            // Nothing in here is part of describing the run, so it stays shut
            // until someone goes looking.
            defaultExpanded={false}
          >
            {!reusesOutputs && (
              <RepeatsField value={repeats} onChange={setRepeats} />
            )}
            <ExecutionModeField
              value={executionMode}
              onChange={setExecutionMode}
            />
            {showExecutionModel && (
              <ModelSelector
                value={selectedExecutionModelId}
                onChange={setSelectedExecutionModelId}
                label="Execution Model"
                purpose="execution"
                hideHelperText
                compact
                fieldSx={drawerOutlinedFieldSx}
                enabled={open}
              />
            )}
            <PreflightField
              checked={preflightEnabled}
              onChange={setPreflightEnabled}
            />
            {scheduleMode ? (
              <Typography variant="body2" color="text.secondary">
                Schedules don&apos;t keep labels.
              </Typography>
            ) : (
              <BaseTag
                value={tags}
                onChange={setTags}
                label="Labels on this run"
                placeholder="Add labels (press Enter or comma to add)"
                chipColor="default"
                addOnBlur
                delimiters={[',', 'Enter']}
                size="small"
                margin="none"
                fullWidth
                chipClassName={tagStyles.modalTag}
                sx={drawerTagFieldSx}
              />
            )}
          </RunDrawerSection>
        </Box>
      )}
      {preflightStarted && (
        <Box sx={{ display: showChecks ? 'block' : 'none' }}>
          <PreflightPanel
            correlationId={preflightCorrelationId}
            initialChecks={preflightChecks}
            testSetCount={preflightTestSetCount}
            outcome={preflightOutcome}
            onStart={firePreflightPost}
            onOutcome={handlePreflightOutcome}
          />
        </Box>
      )}
      {cfg.experimentsEditable && effectiveProjectId && (
        <SelectExperimentsDrawer
          open={experimentsDrawerOpen}
          onClose={() => setExperimentsDrawerOpen(false)}
          onConfirm={setSelectedExperiments}
          projectId={effectiveProjectId}
          initialSelection={selectedExperiments}
          title={`Experiments for this ${mode === 'rerunTestRun' ? 're-run' : 'run'}`}
          subtitle="Selecting multiple experiments queues one run per experiment."
        />
      )}
    </BaseDrawer>
  );
}
