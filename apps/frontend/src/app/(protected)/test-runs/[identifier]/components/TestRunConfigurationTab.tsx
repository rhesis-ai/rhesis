'use client';

import React from 'react';
import { Box, Chip, Grid, Paper, Switch, Typography } from '@mui/material';
import type { Theme } from '@mui/material/styles';
import Link from 'next/link';
import OpenInNewIcon from '@mui/icons-material/OpenInNew';
import FormSectionDivider from '@/components/common/FormSectionDivider';
import ViewField from '@/components/common/ViewField';
import { executionModeLabel, repeatsLabel } from '@/constants/test-runs';
import { BORDER_RADIUS, ELEVATION } from '@/styles/theme';
import {
  getMetricsSourceLabel,
  type ExecutionMetric,
} from '@/utils/api-client/interfaces/test-configuration';
import { TestRunDetail } from '@/utils/api-client/interfaces/test-run';
import { JsonPreview } from '@/app/(protected)/endpoints/components/JsonPreview';
import { testPreviewSx } from '@/app/(protected)/endpoints/components/endpoint-styles';
import { asVersionInfo, versionInfoSourceLabel } from '@/utils/version-info';
import { runTestsTagged } from '@/utils/test-run-utils';
import { useMetricTargets } from '@/hooks/useLookups';
import { formatMetricTarget } from '@/utils/metric-targets';
import { rem, SECTION_SPACING } from '@/styles/theme-constants';

interface TestRunConfigurationTabProps {
  testRun: TestRunDetail;
}

const combinedCardSx = {
  p: '30px',
  borderRadius: BORDER_RADIUS.md,
  boxShadow: (theme: Theme) =>
    theme.palette.mode === 'light' ? ELEVATION.xs : 'none',
  bgcolor: (theme: Theme) =>
    theme.palette.mode === 'light'
      ? '#ffffff'
      : theme.palette.greyscale.surface1,
  border: (theme: Theme) => `1px solid ${theme.palette.greyscale.border}`,
  display: 'flex',
  flexDirection: 'column',
  gap: SECTION_SPACING.betweenFields,
} as const;

const sectionSx = {
  display: 'flex',
  flexDirection: 'column',
  gap: '20px',
} as const;

/** Horizontal inset that lines content up with ViewField's label and helper text. */
const FIELD_INSET = '14px';

const captionSx = {
  px: FIELD_INSET,
  pt: '3px',
} as const;

const listLabelSx = {
  fontSize: rem(14),
  lineHeight: rem(22),
  color: (theme: Theme) => theme.palette.greyscale.subtitle,
  px: FIELD_INSET,
  mb: 0.75,
} as const;

const fieldsSx = {
  display: 'flex',
  flexDirection: 'column',
  gap: SECTION_SPACING.betweenFields,
  width: '100%',
} as const;

/** Narrow to a plain object, so a non-object value falls through to the next source
 *  rather than winning the ?? and rendering an empty configuration. */
function asRecord(value: unknown): Record<string, unknown> | undefined {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : undefined;
}

export default function TestRunConfigurationTab({
  testRun,
}: TestRunConfigurationTabProps) {
  const config = testRun.test_configuration;
  // Prefer the snapshot frozen onto the run when it was created. A TestConfiguration row is
  // mutable and re-executable, so reading it live let a later edit rewrite what this run
  // claims it executed. Runs created before the snapshot existed have none, and fall back to
  // the live join, which is exactly what they have always shown.
  const attrs =
    asRecord(testRun.attributes?.run_config) ?? asRecord(config?.attributes);
  const execMetrics = (attrs?.metrics as ExecutionMetric[] | undefined) ?? [];
  const { data: targetChoices } = useMetricTargets(
    execMetrics.some(m => m.target)
  );
  const metricsSource = attrs?.metrics_source as string | undefined;
  const leftOut = testRun.attributes?.left_out_metrics ?? [];
  const executionMode = executionModeLabel(
    attrs?.execution_mode as string | undefined
  );
  const scoringTarget =
    (attrs?.is_rescore as boolean | undefined) === true
      ? 'Reuse Outputs'
      : 'Fresh Outputs';
  const evaluationModel =
    (attrs?.evaluation_model_name as string | undefined) ||
    (attrs?.evaluation_model_id as string | undefined) ||
    'Default Model';
  const preflightEnabled =
    (attrs?.run_preflight_checks as boolean | undefined) ?? true;
  const testsTagged = runTestsTagged(testRun);
  const preflightLabelId = React.useId();
  const leftOutLabelId = React.useId();

  // Deliberately the run's own snapshot, not config.endpoint.version_info: the endpoint may
  // have been edited since, and a finished run must keep reporting what it actually tested.
  const versionInfo = asVersionInfo(testRun.attributes?.version_info);
  const versionInfoSource = versionInfoSourceLabel(
    testRun.attributes?.version_info_source
  );

  return (
    <Paper elevation={0} sx={combinedCardSx}>
      <Box sx={sectionSx}>
        <FormSectionDivider headline="Execution Target" />
        <Box sx={fieldsSx}>
          <Grid
            container
            rowSpacing={SECTION_SPACING.betweenFields}
            columnSpacing={SECTION_SPACING.betweenColumns}
          >
            <Grid size={{ xs: 12, sm: 6 }}>
              {config?.test_set?.id ? (
                <ViewField label="Test Set">
                  <Link
                    href={`/test-sets/${config.test_set.id}`}
                    target="_blank"
                    rel="noopener noreferrer"
                    style={{ textDecoration: 'none' }}
                  >
                    <Box
                      sx={{
                        display: 'flex',
                        alignItems: 'center',
                        gap: 0.5,
                        '&:hover .field-link-text': {
                          color: 'primary.main',
                          textDecoration: 'underline',
                        },
                      }}
                    >
                      <Typography
                        className="field-link-text"
                        sx={{
                          fontSize: rem(16),
                          lineHeight: rem(24),
                          color: theme => theme.palette.greyscale.body,
                          transition: 'color 0.2s',
                        }}
                      >
                        {config.test_set.name || '—'}
                      </Typography>
                      <OpenInNewIcon
                        sx={{ fontSize: rem(14), color: 'text.disabled' }}
                      />
                    </Box>
                  </Link>
                </ViewField>
              ) : (
                <ViewField label="Test Set" value={config?.test_set?.name} />
              )}
            </Grid>
            <Grid size={{ xs: 12, sm: 6 }}>
              <ViewField
                label="Project"
                value={config?.endpoint?.project?.name}
              />
            </Grid>
            {typeof testRun.attributes?.batch_set_tag === 'string' && (
              <Grid size={{ xs: 12 }}>
                <ViewField
                  label="Test set tag"
                  value={`Started with every set tagged ${testRun.attributes.batch_set_tag}`}
                />
              </Grid>
            )}
            <Grid size={{ xs: 12 }}>
              <ViewField
                label="Tests"
                value={
                  testsTagged.length > 0
                    ? `Only the tests tagged ${testsTagged.join(', ')}`
                    : 'All tests'
                }
              />
            </Grid>
            <Grid size={{ xs: 12 }}>
              {config?.endpoint?.id ? (
                <ViewField label="Endpoint">
                  <Link
                    href={`/endpoints/${config.endpoint.id}`}
                    target="_blank"
                    rel="noopener noreferrer"
                    style={{ textDecoration: 'none' }}
                  >
                    <Box
                      sx={{
                        display: 'flex',
                        alignItems: 'center',
                        gap: 0.5,
                        '&:hover .field-link-text': {
                          color: 'primary.main',
                          textDecoration: 'underline',
                        },
                      }}
                    >
                      <Typography
                        className="field-link-text"
                        sx={{
                          fontSize: rem(16),
                          lineHeight: rem(24),
                          color: theme => theme.palette.greyscale.body,
                          transition: 'color 0.2s',
                        }}
                      >
                        {config.endpoint.name || '—'}
                      </Typography>
                      <OpenInNewIcon
                        sx={{ fontSize: rem(14), color: 'text.disabled' }}
                      />
                    </Box>
                  </Link>
                </ViewField>
              ) : (
                <ViewField label="Endpoint" value={config?.endpoint?.name} />
              )}
            </Grid>
          </Grid>
        </Box>
      </Box>

      <Box sx={sectionSx}>
        <FormSectionDivider headline="Configuration Options" />
        <Box sx={fieldsSx}>
          <Grid
            container
            rowSpacing={SECTION_SPACING.betweenFields}
            columnSpacing={SECTION_SPACING.betweenColumns}
          >
            <Grid size={{ xs: 12, sm: 6 }}>
              <ViewField label="Execution Mode" value={executionMode} />
            </Grid>
            <Grid size={{ xs: 12, sm: 6 }}>
              <ViewField label="Scoring Target" value={scoringTarget} />
            </Grid>
            <Grid size={{ xs: 12, sm: 6 }}>
              <ViewField
                label="Each Test Plays"
                value={repeatsLabel(testRun.attributes?.repeats)}
              />
            </Grid>
          </Grid>
        </Box>
      </Box>

      <Box sx={sectionSx}>
        <FormSectionDivider headline="Test Run Metrics" />
        <Box sx={fieldsSx}>
          <ViewField
            label="Metric Source"
            value={
              metricsSource ? getMetricsSourceLabel(metricsSource) : undefined
            }
          />
          {execMetrics.length > 0 && (
            <Box>
              <Typography sx={listLabelSx}>Metrics</Typography>
              <Box
                sx={{
                  display: 'flex',
                  flexWrap: 'wrap',
                  gap: 1,
                  px: FIELD_INSET,
                }}
              >
                {execMetrics.map(m => (
                  <Chip
                    key={m.id}
                    label={
                      m.target
                        ? `${m.name}: judged on ${formatMetricTarget(m.target, targetChoices)} in this run`
                        : m.name
                    }
                    size="small"
                    variant="outlined"
                  />
                ))}
              </Box>
            </Box>
          )}
          {leftOut.length > 0 && (
            <Box>
              <Typography id={leftOutLabelId} sx={listLabelSx}>
                Left out
              </Typography>
              <Box
                component="ul"
                role="list"
                aria-labelledby={leftOutLabelId}
                sx={{
                  m: 0,
                  px: FIELD_INSET,
                  listStyle: 'none',
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 0.5,
                }}
              >
                {leftOut.map(m => (
                  <Typography
                    key={m.id ?? m.name}
                    component="li"
                    variant="body2"
                    color="text.secondary"
                  >
                    <Box
                      component="span"
                      sx={{ fontWeight: 600, color: 'text.primary' }}
                    >
                      {m.name}
                    </Box>
                    {`: ${m.reason}`}
                  </Typography>
                ))}
              </Box>
            </Box>
          )}
        </Box>
      </Box>

      <Box sx={sectionSx}>
        <FormSectionDivider headline="Model Settings" />
        <Box sx={fieldsSx}>
          <ViewField label="Evaluation Model" value={evaluationModel} />
          <Box sx={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
            <Switch
              checked={preflightEnabled}
              disabled
              size="small"
              // slotProps.input replaces MUI's own input props, role included.
              slotProps={{
                input: { role: 'switch', 'aria-labelledby': preflightLabelId },
              }}
            />
            <Typography
              id={preflightLabelId}
              sx={{
                fontSize: rem(16),
                lineHeight: rem(24),
                color: theme => theme.palette.greyscale.title,
              }}
            >
              Run Preflight Checks
            </Typography>
          </Box>
        </Box>
      </Box>

      <Box sx={sectionSx}>
        <FormSectionDivider headline="Version Information" />
        <Box sx={fieldsSx}>
          {versionInfo ? (
            <Box>
              <Box component="pre" sx={testPreviewSx}>
                <JsonPreview value={versionInfo} />
              </Box>
              <Typography variant="caption" component="p" sx={captionSx}>
                {versionInfoSource}
              </Typography>
            </Box>
          ) : (
            <Typography
              variant="body1"
              sx={{
                color: theme => theme.palette.greyscale.body,
                px: FIELD_INSET,
              }}
            >
              No version information recorded
            </Typography>
          )}
        </Box>
      </Box>
    </Paper>
  );
}
