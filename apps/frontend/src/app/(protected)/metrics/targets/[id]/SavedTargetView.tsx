'use client';

import * as React from 'react';
import NextLink from 'next/link';
import { useRouter } from 'next/navigation';
import Alert from '@mui/material/Alert';
import AlertTitle from '@mui/material/AlertTitle';
import Box from '@mui/material/Box';
import Button from '@mui/material/Button';
import Dialog from '@mui/material/Dialog';
import DialogActions from '@mui/material/DialogActions';
import DialogContent from '@mui/material/DialogContent';
import DialogContentText from '@mui/material/DialogContentText';
import DialogTitle from '@mui/material/DialogTitle';
import Link from '@mui/material/Link';
import Skeleton from '@mui/material/Skeleton';
import Stack from '@mui/material/Stack';
import Table from '@mui/material/Table';
import TableBody from '@mui/material/TableBody';
import TableCell from '@mui/material/TableCell';
import TableHead from '@mui/material/TableHead';
import TableRow from '@mui/material/TableRow';
import TextField from '@mui/material/TextField';
import Typography from '@mui/material/Typography';
import DeleteOutlineIcon from '@mui/icons-material/DeleteOutline';
import { PageLayout } from '@/components/layout/PageLayout';
import EditableSectionCard from '@/components/common/EditableSection';
import { SectionCard } from '@/components/common/SectionCard';
import { Fab, FabGroup } from '@/components/common/Fab';
import { Can, useCan } from '@/components/common/Can';
import AccessDenied from '@/components/common/AccessDenied';
import { DeleteModal } from '@/components/common/DeleteModal';
import { useNotifications } from '@/components/common/NotificationContext';
import { Capability } from '@/constants/capabilities';
import { PAGE_HEADERS, directoryCrumb } from '@/constants/page-headers';
import { useMetricTargetOptions } from '@/hooks/useLookups';
import {
  TARGET_PREVIEW_TRACES,
  useMetricTargetPreview,
} from '@/hooks/useMetricTargetBuilder';
import {
  useRefreshSavedTargets,
  useSavedTarget,
  useSavedTargetUsages,
  useSavedTargetsProjectId,
} from '@/hooks/useSavedTargets';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import type { SavedTargetUsage } from '@/utils/api-client/interfaces/saved-target';
import { getApiErrorMessage } from '@/utils/error-utils';
import {
  draftFromTarget,
  draftProblem,
  targetFromDraft,
  targetDefinition,
  targetKey,
  type TargetDraft,
} from '@/utils/metric-target-draft';
import { METRIC_TARGET } from '@/utils/metric-targets';
import { backendLabel } from '@/app/(protected)/metrics/components/list';
import MetricTargetBuilder from '@/app/(protected)/metrics/components/MetricTargetBuilder';
import TargetPreviewPanel from '@/app/(protected)/metrics/components/TargetPreviewPanel';
import TargetSummaryText from '@/app/(protected)/metrics/components/TargetSummaryText';
import { unitNoun } from '@/app/(protected)/metrics/components/TargetChoiceField';
import { NAME_MAX_LENGTH } from '@/app/(protected)/metrics/components/SaveTargetDrawer';
import {
  METRICS_HREF,
  metricCount,
  metricHref,
  savedTargetHref,
  TargetDefinition,
} from '@/app/(protected)/metrics/components/SavedTargetParts';
import { tracesHrefForTarget } from '@/app/(protected)/traces/components/target-filters';
import { BORDER_RADIUS } from '@/styles/theme-constants';

const NO_CHOICES: never[] = [];
const NO_USAGES: SavedTargetUsage[] = [];

/** "Refund follows policy, Refund within order total and Refund tool succeeds". */
function MetricLinks({ metrics }: { metrics: SavedTargetUsage[] }) {
  return (
    <>
      {metrics.map((m, i) => (
        <React.Fragment key={m.id}>
          {i > 0 && (i === metrics.length - 1 ? ' and ' : ', ')}
          <Link
            component={NextLink}
            href={metricHref(String(m.id))}
            color="inherit"
          >
            {m.name}
          </Link>
        </React.Fragment>
      ))}
    </>
  );
}

/**
 * The warning while a saved target is edited: every metric using it judges
 * the new spans from its next run.
 */
function EditWarning({ metrics }: { metrics: SavedTargetUsage[] }) {
  if (!metrics.length) {
    return (
      <Alert severity="info" data-testid="saved-target-edit-warning">
        No metric uses this target yet, so an edit changes no results.
      </Alert>
    );
  }
  return (
    <Alert severity="warning" data-testid="saved-target-edit-warning">
      <AlertTitle>
        {metricCount(metrics.length)}{' '}
        {metrics.length === 1 ? 'judges' : 'judge'} these spans;{' '}
        {metrics.length === 1 ? 'its' : 'their'} next results will change.
      </AlertTitle>
      Saving changes what <MetricLinks metrics={metrics} />{' '}
      {metrics.length === 1 ? 'judges from its' : 'judge from their'} next run.
      Results already stored stay as they are.
    </Alert>
  );
}

interface Details {
  name: string;
  description: string;
}

export default function SavedTargetView({ id }: { id: string }) {
  const canRead = useCan(Capability.Metric.READ);
  const canUpdate = useCan(Capability.Metric.UPDATE);
  const router = useRouter();
  const notifications = useNotifications();
  const refresh = useRefreshSavedTargets();
  const projectId = useSavedTargetsProjectId();
  const { data: saved, error, isPending } = useSavedTarget(id);
  const { data: usages = NO_USAGES } = useSavedTargetUsages(id);
  const { data: options } = useMetricTargetOptions();
  const registry = options?.targets ?? NO_CHOICES;
  const operators = options?.operators ?? [];
  const preview = useMetricTargetPreview(
    projectId || null,
    saved?.target ?? null
  );
  const [deleteOpen, setDeleteOpen] = React.useState(false);
  const [deleting, setDeleting] = React.useState(false);
  const [refusal, setRefusal] = React.useState<string | null>(null);
  useDocumentTitle(saved?.name ?? 'Saved target');

  const savedKey = targetKey(saved?.target);
  const initialDraft = React.useMemo(
    () => draftFromTarget(saved?.target, METRIC_TARGET.TURN),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- savedKey stands for the target
    [savedKey]
  );
  const initialDetails = React.useMemo<Details>(
    () => ({ name: saved?.name ?? '', description: saved?.description ?? '' }),
    [saved?.name, saved?.description]
  );
  const client = () =>
    new ApiClientFactory(
      undefined,
      projectId || undefined
    ).getSavedTargetsClient();

  if (!canRead) return <AccessDenied resource="metrics" />;
  if (error) {
    return (
      <PageLayout title="Saved target">
        <Alert severity="error">
          {getApiErrorMessage(error, 'This saved target could not be loaded')}
        </Alert>
      </PageLayout>
    );
  }
  if (isPending || !saved) {
    return (
      <PageLayout title="Loading...">
        <Skeleton
          variant="rounded"
          sx={{ height: theme => theme.spacing(40) }}
        />
      </PageLayout>
    );
  }

  const saveDefinition = async (draft: TargetDraft) => {
    const problem = draftProblem(draft, registry, operators);
    if (problem) {
      notifications.show(problem, { severity: 'error' });
      return false;
    }
    try {
      const result = await client().updateSavedTarget(saved.id, {
        target: targetDefinition(targetFromDraft(draft, registry, operators)),
      });
      await refresh();
      const changed = result.metrics_updated ?? [];
      notifications.show(
        changed.length
          ? `Target updated. ${changed.join(', ')} judge the new spans from their next run.`
          : 'Target updated',
        { severity: 'success', autoHideDuration: 6000 }
      );
      return true;
    } catch (e) {
      notifications.show(getApiErrorMessage(e, 'Failed to update the target'), {
        severity: 'error',
      });
      return false;
    }
  };

  const saveDetails = async (details: Details) => {
    if (!details.name.trim()) {
      notifications.show('Give the target a name.', { severity: 'error' });
      return false;
    }
    try {
      await client().updateSavedTarget(saved.id, {
        name: details.name.trim(),
        description: details.description.trim() || null,
      });
      await refresh();
      notifications.show('Target updated', { severity: 'success' });
      return true;
    } catch (e) {
      notifications.show(getApiErrorMessage(e, 'Failed to update the target'), {
        severity: 'error',
      });
      return false;
    }
  };

  const remove = async () => {
    setDeleting(true);
    try {
      await client().deleteSavedTarget(saved.id);
      await refresh();
      notifications.show(`Deleted “${saved.name}”`, { severity: 'success' });
      router.push(METRICS_HREF);
    } catch (e) {
      // Another metric may have started using it since the page loaded.
      setRefusal(getApiErrorMessage(e, 'Failed to delete the target'));
    } finally {
      setDeleting(false);
      setDeleteOpen(false);
    }
  };

  return (
    <PageLayout
      title={saved.name}
      breadcrumbs={[
        directoryCrumb(PAGE_HEADERS.metrics),
        { label: saved.name, href: savedTargetHref(String(saved.id)) },
      ]}
      actions={
        <FabGroup>
          <Can capability={Capability.Metric.DELETE}>
            <Fab
              icon={<DeleteOutlineIcon />}
              tooltip="Delete target"
              aria-label="Delete target"
              onClick={() =>
                usages.length ? setRefusal('') : setDeleteOpen(true)
              }
            />
          </Can>
        </FabGroup>
      }
    >
      <Stack data-testid="saved-target-page">
        <EditableSectionCard
          title="Definition"
          subtitle="The spans every metric that uses this target judges. Each metric keeps its own pass rule."
          editable={canUpdate && registry.length > 0}
          initialValue={initialDraft}
          onSave={saveDefinition}
          isDirty={(draft, initial) =>
            targetKey(targetFromDraft(draft, registry, operators)) !==
              targetKey(targetFromDraft(initial, registry, operators)) ||
            draftProblem(draft, registry, operators) !== null
          }
        >
          {({ draft, setDraft, isEditing }) =>
            isEditing ? (
              <Box sx={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
                <EditWarning metrics={usages} />
                <MetricTargetBuilder
                  choices={registry}
                  value={draft}
                  onChange={setDraft}
                  savedTarget={saved.target}
                  savedSummary={saved.target_summary}
                  definitionOnly
                />
              </Box>
            ) : (
              <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
                <Box
                  sx={{
                    p: 2,
                    bgcolor: 'action.hover',
                    borderRadius: BORDER_RADIUS.sm,
                  }}
                  data-testid="saved-target-summary"
                >
                  <Typography variant="body1">
                    {saved.target_summary ? (
                      <>
                        Judges{' '}
                        <TargetSummaryText summary={saved.target_summary} />.
                      </>
                    ) : (
                      'Judges the spans its conditions pick.'
                    )}
                  </Typography>
                </Box>
                <TargetDefinition draft={initialDraft} registry={registry} />
                <Link
                  component={NextLink}
                  href={tracesHrefForTarget(saved.target)}
                  underline="hover"
                  variant="body2"
                >
                  Show the spans it picks
                </Link>
              </Box>
            )
          }
        </EditableSectionCard>

        <EditableSectionCard
          title="Details"
          editable={canUpdate}
          initialValue={initialDetails}
          onSave={saveDetails}
        >
          {({ draft, setDraft, isEditing }) =>
            isEditing ? (
              <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
                <TextField
                  label="Name"
                  required
                  value={draft.name}
                  onChange={e => setDraft({ ...draft, name: e.target.value })}
                  helperText="Names are unique in this project."
                  slotProps={{ htmlInput: { maxLength: NAME_MAX_LENGTH } }}
                />
                <TextField
                  label="Description"
                  multiline
                  minRows={2}
                  value={draft.description}
                  onChange={e =>
                    setDraft({ ...draft, description: e.target.value })
                  }
                />
              </Box>
            ) : (
              <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1 }}>
                <Typography variant="body1">
                  {saved.description || 'No description.'}
                </Typography>
                {saved.updated_at && (
                  <Typography variant="body2" color="text.secondary">
                    Updated {new Date(saved.updated_at).toLocaleString()}
                  </Typography>
                )}
              </Box>
            )
          }
        </EditableSectionCard>

        <SectionCard
          title={`Metrics using it (${usages.length})`}
          subtitle="Each one keeps its own pass rule and judge."
        >
          {usages.length ? (
            <Table size="small" aria-label="Metrics using this target">
              <TableHead>
                <TableRow>
                  <TableCell>Metric</TableCell>
                  <TableCell>Backend</TableCell>
                  <TableCell>Pass rule</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {usages.map(m => (
                  <TableRow key={m.id}>
                    <TableCell>
                      <Link
                        component={NextLink}
                        href={metricHref(String(m.id))}
                      >
                        {m.name}
                      </Link>
                    </TableCell>
                    <TableCell>
                      {m.backend_type ? backendLabel(m.backend_type) : '-'}
                    </TableCell>
                    <TableCell>{m.pass_rule_summary ?? '-'}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          ) : (
            <Typography variant="body2" color="text.secondary">
              No metric uses it yet. Pick it in a metric&apos;s Target section
              with &ldquo;Use a saved target&rdquo;.
            </Typography>
          )}
        </SectionCard>

        <SectionCard
          title="Matches"
          subtitle={`What it picks in the last ${TARGET_PREVIEW_TRACES} traces.`}
        >
          <TargetPreviewPanel
            preview={preview.data}
            stale={preview.targetStale}
            loading={preview.isLoading}
            error={preview.error}
            blocked={null}
            noProject={!projectId}
            traces={TARGET_PREVIEW_TRACES}
            unitNoun={unitNoun(registry.find(c => c.on === saved.target.on))}
          />
        </SectionCard>
      </Stack>

      <DeleteModal
        open={deleteOpen}
        onClose={() => setDeleteOpen(false)}
        onConfirm={remove}
        isLoading={deleting}
        itemType="saved target"
        itemName={saved.name}
      />
      <Dialog
        open={refusal !== null}
        onClose={() => setRefusal(null)}
        aria-labelledby="saved-target-in-use-title"
      >
        <DialogTitle id="saved-target-in-use-title">
          This target is in use
        </DialogTitle>
        <DialogContent>
          <DialogContentText component="div">
            {refusal || (
              <>
                {metricCount(usages.length)}{' '}
                {usages.length === 1 ? 'uses' : 'use'} “{saved.name}”:{' '}
                <MetricLinks metrics={usages} />. Detach it in each of them, or
                give them another target, then delete it.
              </>
            )}
          </DialogContentText>
        </DialogContent>
        <DialogActions sx={{ px: 3, pb: 2 }}>
          <Button variant="contained" onClick={() => setRefusal(null)}>
            OK
          </Button>
        </DialogActions>
      </Dialog>
    </PageLayout>
  );
}
