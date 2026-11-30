'use client';

import * as React from 'react';
import { useRouter } from 'next/navigation';
import {
  Box,
  Checkbox,
  FormControl,
  FormControlLabel,
  FormHelperText,
  MenuItem,
  Stack,
  TextField,
} from '@mui/material';
import BaseDrawer from '@/components/common/BaseDrawer';
import StepNav from '@/components/common/StepNav';
import DetailTabPanel from '@/components/common/DetailTabPanel';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import type { Endpoint } from '@/utils/api-client/interfaces/endpoint';
import type { ReportResultRule } from '@/utils/api-client/interfaces/report';
import { RESULT_RULES } from '@/components/reports/resultRules';
import RunsStep, {
  RunSourceSelect,
  runsWithTag,
  type RunSource,
} from '@/components/reports/picker/RunsStep';
import RequirementsStep from '@/components/reports/picker/RequirementsStep';
import {
  useEndpointRuns,
  useRequirementOptions,
} from '@/components/reports/picker/useReportPickerData';

const STEPS = [
  { key: 'setup', label: 'Setup' },
  { key: 'runs', label: 'Runs' },
  { key: 'requirements', label: 'Requirements' },
];
const PAGE_LIMIT = 100;

interface ReportCreateDrawerProps {
  open: boolean;
  onClose: () => void;
}

/** Same shape as the endpoint create drawer: steps on top, the drawer's own footer below. */
function ReportCreateForm({ onClose }: { onClose: () => void }) {
  const router = useRouter();
  const [step, setStep] = React.useState(0);
  const [title, setTitle] = React.useState('');
  const [endpointId, setEndpointId] = React.useState('');
  const [endpoints, setEndpoints] = React.useState<Endpoint[]>([]);
  const [isRelease, setIsRelease] = React.useState(true);
  const [source, setSource] = React.useState<RunSource>('manual');
  const [runIds, setRunIds] = React.useState<string[]>([]);
  const [rule, setRule] = React.useState<ReportResultRule>('latest');
  const [tag, setTag] = React.useState('');
  const [requirementIds, setRequirementIds] = React.useState<string[]>([]);
  const [pickedForRuns, setPickedForRuns] = React.useState<string | null>(null);
  // Once the user has ticked or unticked a requirement, new runs only add to it.
  const [requirementsTouched, setRequirementsTouched] = React.useState(false);
  const lastTested = React.useRef<ReadonlySet<string>>(new Set());
  const [saving, setSaving] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);

  React.useEffect(() => {
    new ApiClientFactory()
      .getEndpointsClient()
      .getEndpoints({ skip: 0, limit: PAGE_LIMIT })
      .then(page => setEndpoints(page.data))
      .catch(() => setError('Failed to load endpoints'));
  }, []);

  // A new endpoint means none of the picked runs belong to it any more.
  React.useEffect(() => {
    setRunIds([]);
    setRequirementsTouched(false);
  }, [endpointId]);

  const runsData = useEndpointRuns(endpointId);
  const {
    requirements,
    tested,
    loading: requirementsLoading,
    failed: requirementsFailed,
    truncated: requirementsTruncated,
    ready: requirementsReady,
  } = useRequirementOptions(
    source === 'tag' ? runsWithTag(runsData.runs, tag) : runIds,
    step === 2
  );

  // Reaching the last step with a new set of runs picks what those runs tested. After
  // the user changed the pick, only requirements the new runs newly tested are added.
  const runKey = [
    source,
    ...(source === 'tag' ? runsWithTag(runsData.runs, tag) : runIds).sort(),
  ].join(',');
  React.useEffect(() => {
    if (step !== 2 || !requirementsReady || pickedForRuns === runKey) return;
    if (requirementsTouched) {
      const added = [...tested].filter(id => !lastTested.current.has(id));
      setRequirementIds(current => [...new Set([...current, ...added])]);
    } else {
      setRequirementIds([...tested]);
    }
    lastTested.current = tested;
    setPickedForRuns(runKey);
  }, [
    step,
    requirementsReady,
    tested,
    runKey,
    pickedForRuns,
    requirementsTouched,
  ]);

  const loadError =
    error ??
    (runsData.failed ? 'Failed to load test runs' : null) ??
    (requirementsFailed ? 'Failed to load requirements' : null);

  const stepValid = [
    title.trim().length > 0 && endpointId.length > 0,
    source === 'tag' ? tag.trim().length > 0 : runIds.length > 0,
    !requirementsLoading,
  ];
  const firstInvalid = stepValid.findIndex(valid => !valid);
  const maxReachable = firstInvalid === -1 ? STEPS.length - 1 : firstInvalid;
  const isFirst = step === 0;
  const isLast = step === STEPS.length - 1;

  const create = async () => {
    setSaving(true);
    setError(null);
    try {
      const report = await new ApiClientFactory()
        .getReportsClient()
        .createReport({
          title: title.trim(),
          endpoint_id: endpointId,
          result_rule: rule,
          is_release: isRelease,
          run_tag: source === 'tag' ? tag.trim() : null,
          test_run_ids: source === 'manual' ? runIds : [],
          requirement_ids: requirementIds,
        });
      router.push(`/reports/${report.id}`);
    } catch {
      setError('Failed to create the report');
      setSaving(false);
    }
  };

  return (
    <BaseDrawer
      open
      onClose={onClose}
      title="Create report"
      width="75%"
      resizable
      onSave={isLast ? create : () => setStep(step + 1)}
      saveButtonText={isLast ? 'Create draft' : 'Next'}
      saveDisabled={!stepValid[step]}
      closeButtonText={isFirst ? 'Cancel' : ''}
      onBack={isFirst ? undefined : () => setStep(step - 1)}
      loading={saving}
      error={loadError ?? undefined}
    >
      <Box
        sx={{
          display: 'flex',
          flexDirection: 'column',
          flex: 1,
          minHeight: 0,
        }}
      >
        <Box>
          <StepNav
            steps={STEPS}
            activeIndex={step}
            maxReachableIndex={maxReachable}
            onChange={setStep}
            aria-label="Report creation steps"
          />
        </Box>
        <Box
          sx={{
            flex: 1,
            minHeight: 0,
            overflow: 'auto',
            display: 'flex',
            flexDirection: 'column',
          }}
        >
          <DetailTabPanel value={step} index={0} prefix="report">
            <Stack spacing={3}>
              <TextField
                label="Title"
                placeholder="Release 2.4"
                value={title}
                onChange={e => setTitle(e.target.value)}
                required
                fullWidth
                inputProps={{ maxLength: 200 }}
              />
              <TextField
                select
                label="Endpoint"
                value={endpointId}
                onChange={e => setEndpointId(e.target.value)}
                required
                fullWidth
                helperText="One endpoint per report. Its config is saved when you publish."
              >
                {endpoints.map(endpoint => (
                  <MenuItem key={endpoint.id} value={endpoint.id}>
                    {endpoint.name}
                  </MenuItem>
                ))}
              </TextField>
              <RunSourceSelect value={source} onChange={setSource} />
              <TextField
                select
                label="Counting"
                value={rule}
                onChange={e => setRule(e.target.value as ReportResultRule)}
                helperText={RESULT_RULES[rule].description}
                fullWidth
              >
                {Object.entries(RESULT_RULES).map(([value, { label }]) => (
                  <MenuItem key={value} value={value}>
                    {label}
                  </MenuItem>
                ))}
              </TextField>
              <FormControl>
                <FormControlLabel
                  control={
                    <Checkbox
                      checked={isRelease}
                      onChange={e => setIsRelease(e.target.checked)}
                    />
                  }
                  label="This is a release report"
                />
                <FormHelperText>
                  {isRelease
                    ? 'It ends with a recommendation: ready to ship or not.'
                    : 'A plain report across runs, e.g. experiments. No ship recommendation.'}
                </FormHelperText>
              </FormControl>
            </Stack>
          </DetailTabPanel>
          <DetailTabPanel value={step} index={1} prefix="report">
            <RunsStep
              source={source}
              runs={runsData.runs}
              loading={runsData.loading}
              selected={runIds}
              onChange={setRunIds}
              tag={tag}
              onTagChange={setTag}
              truncated={runsData.truncated}
            />
          </DetailTabPanel>
          <DetailTabPanel value={step} index={2} prefix="report">
            <RequirementsStep
              requirements={requirements}
              loading={requirementsLoading}
              tested={tested}
              selected={requirementIds}
              onChange={ids => {
                setRequirementsTouched(true);
                setRequirementIds(ids);
              }}
              truncated={requirementsTruncated}
            />
          </DetailTabPanel>
        </Box>
      </Box>
    </BaseDrawer>
  );
}

export default function ReportCreateDrawer({
  open,
  onClose,
}: ReportCreateDrawerProps) {
  // Mounted only while open, so each opening starts from a clean form.
  return open ? <ReportCreateForm onClose={onClose} /> : null;
}
