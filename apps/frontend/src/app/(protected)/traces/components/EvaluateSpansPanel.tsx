'use client';

import * as React from 'react';
import NextLink from 'next/link';
import { useRouter } from 'next/navigation';
import { useQuery } from '@tanstack/react-query';
import { savedTargetKeys } from '@/constants/query-keys';
import Alert from '@mui/material/Alert';
import Box from '@mui/material/Box';
import Button from '@mui/material/Button';
import Checkbox from '@mui/material/Checkbox';
import Divider from '@mui/material/Divider';
import FormControlLabel from '@mui/material/FormControlLabel';
import IconButton from '@mui/material/IconButton';
import Link from '@mui/material/Link';
import MenuItem from '@mui/material/MenuItem';
import MenuList from '@mui/material/MenuList';
import Popover from '@mui/material/Popover';
import Skeleton from '@mui/material/Skeleton';
import Typography from '@mui/material/Typography';
import AddIcon from '@mui/icons-material/Add';
import BookmarkAddOutlinedIcon from '@mui/icons-material/BookmarkAddOutlined';
import CloseIcon from '@mui/icons-material/Close';
import ExpandMoreIcon from '@mui/icons-material/ExpandMore';
import { useMetricTargetOptions } from '@/hooks/useLookups';
import { useDebouncedSearch } from '@/hooks/useDebouncedSearch';
import { SearchPill } from '@/components/common/SearchPill';
import {
  TARGET_PREVIEW_TRACES,
  useMetricTargetPreview,
} from '@/hooks/useMetricTargetBuilder';
import {
  useRefreshSavedTargets,
  useSavedTargets,
  useSavedTargetsProjectId,
  useSpanTargetProposal,
} from '@/hooks/useSavedTargets';
import { useCan } from '@/components/common/Can';
import { Capability } from '@/constants/capabilities';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import type {
  MetricDetail,
  MetricTarget,
  MetricTargetCondition,
} from '@/utils/api-client/interfaces/metric';
import {
  PROPOSED_PART,
  type ProposedCondition,
} from '@/utils/api-client/interfaces/saved-target';
import type { SpanNode } from '@/utils/api-client/interfaces/telemetry';
import { getApiErrorMessage } from '@/utils/error-utils';
import { definitionKey } from '@/utils/metric-target-draft';
import {
  CONDITION_OP,
  METRIC_TARGET,
  SPECIAL_FIELD,
} from '@/utils/metric-targets';
import { BORDER_RADIUS } from '@/styles/theme-constants';
import TargetPreviewPanel from '@/app/(protected)/metrics/components/TargetPreviewPanel';
import TargetSummaryText from '@/app/(protected)/metrics/components/TargetSummaryText';
import { unitNoun } from '@/app/(protected)/metrics/components/TargetChoiceField';
import SaveTargetDrawer from '@/app/(protected)/metrics/components/SaveTargetDrawer';
import {
  metricCount,
  metricHref,
  savedTargetHref,
} from '@/app/(protected)/metrics/components/SavedTargetParts';
import {
  PRIMARY_ON_GREY,
  TARGET_BUTTON_SX,
} from '@/app/(protected)/metrics/components/target-button-sx';
import { newMetricHref } from '@/app/(protected)/metrics/new/components/new-metric-target';

/** How many of the project's metrics "Add to a metric" offers. */
const METRICS_OFFERED = 50;
const METRIC_SEARCH_LABEL = 'Search metrics';

/**
 * The target the ticked conditions make, as the API composes the proposed one:
 * with the kind, its preset narrowed by name and agent; without it, a span
 * target whose conditions include the name.
 */
export function composeTarget(
  preset: string | null | undefined,
  conditions: ProposedCondition[],
  ticked: Set<number>
): MetricTarget | null {
  const on = conditions.filter((_c, i) => ticked.has(i));
  const part = (p: string) => on.find(c => c.part === p);
  const where: MetricTargetCondition[] = on
    .filter(c => c.part === PROPOSED_PART.WHERE && c.field && c.op)
    .map(c => ({
      field: c.field as string,
      op: c.op as string,
      value: c.value as MetricTargetCondition['value'],
    }));
  const name = part(PROPOSED_PART.NAME)?.value;
  const within = part(PROPOSED_PART.WITHIN)?.value;
  const target: MetricTarget = { on: METRIC_TARGET.SPAN };
  if (part(PROPOSED_PART.KIND) && preset) {
    target.on = preset;
    if (name !== undefined && name !== null) target.name = String(name);
  } else if (name !== undefined && name !== null) {
    where.unshift({
      field: SPECIAL_FIELD.NAME,
      op: CONDITION_OP.EQ,
      value: String(name),
    });
  }
  if (within !== undefined && within !== null) target.within = String(within);
  if (where.length) target.where = where;
  // A span target needs a condition to pick anything.
  if (target.on === METRIC_TARGET.SPAN && !where.length) return null;
  return target;
}

/** `target` with the pass rule `metric` keeps. */
function withPassRule(
  target: MetricTarget,
  metric: MetricDetail
): MetricTarget {
  const stored = metric.config?.target;
  return {
    ...target,
    ...(stored?.aggregate !== undefined ? { aggregate: stored.aggregate } : {}),
    ...(stored?.min_share !== undefined ? { min_share: stored.min_share } : {}),
  };
}

/** The metric's config without its target note, which described the target being replaced. */
function withoutNote(
  config: MetricDetail['config']
): NonNullable<MetricDetail['config']> {
  const { target_note: _note, ...rest } = config ?? {};
  return rest;
}

interface Replaced {
  metric: MetricDetail;
}

/**
 * "Evaluate spans like this": conditions proposed from the span's kind, name
 * and agent, other common attributes offered off, and the values different on
 * every call left out. Shows what the ticked ones pick, and adds them to a
 * metric or saves them as a target.
 */
export default function EvaluateSpansPanel({
  id: panelId,
  span,
  onClose,
}: {
  /** The id its button's aria-controls names. */
  id?: string;
  span: SpanNode;
  onClose: () => void;
}) {
  const id = React.useId();
  const router = useRouter();
  const projectId = useSavedTargetsProjectId();
  const canUpdate = useCan(Capability.Metric.UPDATE);
  const canCreate = useCan(Capability.Metric.CREATE);
  const proposal = useSpanTargetProposal(span.id ?? null);
  const { data: options } = useMetricTargetOptions();
  const { data: savedTargets } = useSavedTargets();
  const conditions = React.useMemo(
    () => proposal.data?.conditions ?? [],
    [proposal.data]
  );
  const [ticked, setTicked] = React.useState<Set<number> | null>(null);
  const shown =
    ticked ?? new Set(conditions.flatMap((c, i) => (c.checked ? [i] : [])));
  const target = proposal.data
    ? composeTarget(proposal.data.preset, conditions, shown)
    : null;
  const preview = useMetricTargetPreview(projectId || null, target);
  const choice = options?.targets.find(c => c.on === target?.on);
  const key = definitionKey(target);
  const match = target
    ? savedTargets.find(t => definitionKey(t.target) === key)
    : undefined;
  const summary = preview.targetStale ? null : preview.data?.target_summary;

  const [menu, setMenu] = React.useState<HTMLElement | null>(null);
  const [metricSearch, setMetricSearch] = React.useState('');
  const searchTerm = useDebouncedSearch(metricSearch);
  const targetOn = target?.on ?? '';
  const metrics = useQuery({
    queryKey: savedTargetKeys.metricChoices(projectId, targetOn, searchTerm),
    queryFn: () =>
      new ApiClientFactory(undefined, projectId || undefined)
        .getMetricsClient()
        .getMetricsForTarget({
          on: targetOn,
          search: searchTerm || undefined,
          limit: METRICS_OFFERED,
        }),
    enabled: canUpdate && !!projectId && !!targetOn && !!menu,
    placeholderData: previous => previous,
  });
  const offered = metrics.data ?? [];
  const searchRef = React.useRef<HTMLDivElement>(null);
  const listRef = React.useRef<HTMLUListElement>(null);
  const [saveOpen, setSaveOpen] = React.useState(false);
  const [replaced, setReplaced] = React.useState<Replaced | null>(null);
  const [failure, setFailure] = React.useState<string | null>(null);
  const [undone, setUndone] = React.useState(false);
  const addRef = React.useRef<HTMLButtonElement>(null);
  const openSavedRef = React.useRef<HTMLAnchorElement>(null);
  // Saving swaps "Save as a target" for "Open saved target"; focus follows it.
  const [justSaved, setJustSaved] = React.useState(false);
  const refreshSavedTargets = useRefreshSavedTargets();

  React.useEffect(() => {
    if (!justSaved || !match) return;
    openSavedRef.current?.focus();
    setJustSaved(false);
  }, [justSaved, match]);

  const toggle = (index: number) =>
    setTicked(() => {
      const next = new Set(shown);
      if (next.has(index)) next.delete(index);
      else next.add(index);
      return next;
    });

  const takes = (metric: MetricDetail) =>
    !target ||
    !metric.supported_targets ||
    metric.supported_targets.includes(target.on);

  const closeMenu = () => {
    setMenu(null);
    setMetricSearch('');
  };

  const replaceTarget = async (metric: MetricDetail) => {
    closeMenu();
    if (!target) return;
    setFailure(null);
    try {
      await new ApiClientFactory(undefined, projectId || undefined)
        .getMetricsClient()
        .updateMetric(metric.id, {
          config: {
            ...withoutNote(metric.config),
            target: withPassRule(target, metric),
          },
          ...(match
            ? { saved_target_id: match.id }
            : metric.saved_target_id
              ? { saved_target_id: null }
              : {}),
        });
      setReplaced({ metric });
      setUndone(false);
      await refreshSavedTargets();
    } catch (e) {
      setFailure(
        getApiErrorMessage(e, 'The metric could not take this target')
      );
    }
  };

  const undoReplace = async () => {
    if (!replaced) return;
    const { metric } = replaced;
    try {
      await new ApiClientFactory(undefined, projectId || undefined)
        .getMetricsClient()
        .updateMetric(metric.id, {
          config: metric.config ?? {},
          saved_target_id: metric.saved_target_id ?? null,
        });
      setReplaced(null);
      setUndone(true);
      await refreshSavedTargets();
      // The Undo button went with the note.
      addRef.current?.focus();
    } catch (e) {
      setFailure(getApiErrorMessage(e, 'The change could not be undone'));
    }
  };

  const loading = proposal.isPending;

  return (
    <Box
      component="section"
      id={panelId}
      aria-labelledby={`${id}-title`}
      data-testid="evaluate-spans-panel"
      sx={{
        border: theme =>
          `${theme.spacing(0.1875)} solid ${theme.palette.primary.main}`,
        borderRadius: 1,
        overflow: 'hidden',
      }}
    >
      <Box
        sx={{
          bgcolor: 'action.hover',
          px: 2,
          py: 1,
          display: 'flex',
          alignItems: 'center',
          gap: 1,
        }}
      >
        <Typography
          id={`${id}-title`}
          variant="subtitle2"
          component="h3"
          sx={{ flex: 1, color: PRIMARY_ON_GREY }}
        >
          Evaluate spans like this
        </Typography>
        <IconButton
          size="small"
          aria-label="Close Evaluate spans like this"
          onClick={onClose}
        >
          <CloseIcon fontSize="small" />
        </IconButton>
      </Box>
      <Box sx={{ p: 2, display: 'flex', flexDirection: 'column', gap: 2 }}>
        {proposal.error ? (
          <Alert severity="error">
            {getApiErrorMessage(
              proposal.error,
              'No conditions could be proposed'
            )}
          </Alert>
        ) : loading ? (
          <Skeleton
            variant="rounded"
            sx={{ height: theme => theme.spacing(20) }}
          />
        ) : (
          <>
            <Typography id={`${id}-intro`} variant="body2">
              Tick what a span must share with this call to be judged.
            </Typography>
            <Box
              role="group"
              aria-labelledby={`${id}-intro`}
              data-testid="evaluate-spans-conditions"
              sx={{
                border: 1,
                borderColor: 'divider',
                borderRadius: BORDER_RADIUS.sm,
              }}
            >
              {conditions.map((c, i) => (
                <Box
                  key={`${c.part}-${c.field ?? ''}`}
                  sx={{
                    px: 1,
                    py: 0.5,
                    '& + &': { borderTop: 1, borderColor: 'divider' },
                  }}
                >
                  <FormControlLabel
                    control={
                      <Checkbox
                        size="small"
                        checked={shown.has(i)}
                        onChange={() => toggle(i)}
                      />
                    }
                    label={
                      <Box>
                        <Typography variant="body2">
                          <TargetSummaryText summary={c.label} />
                        </Typography>
                        {(c.field || c.note) && (
                          <Typography
                            variant="caption"
                            color="text.secondary"
                            sx={{
                              fontFamily: theme =>
                                theme.typography.fontFamilyCode,
                            }}
                          >
                            {[
                              c.part === PROPOSED_PART.WITHIN ? null : c.field,
                              c.note,
                            ]
                              .filter(Boolean)
                              .join(' · ')}
                          </Typography>
                        )}
                      </Box>
                    }
                    sx={{ alignItems: 'flex-start', m: 0, width: '100%' }}
                  />
                </Box>
              ))}
            </Box>
            {proposal.data && proposal.data.left_out.length > 0 && (
              <Typography
                variant="caption"
                color="text.secondary"
                data-testid="evaluate-spans-left-out"
              >
                Left out:{' '}
                <TargetSummaryText
                  summary={proposal.data.left_out
                    .map(k => `\`${k}\``)
                    .join(', ')}
                />
                . Their values are different on every call.
              </Typography>
            )}
            <Box
              sx={{
                p: 2,
                bgcolor: 'action.hover',
                borderRadius: BORDER_RADIUS.sm,
              }}
              aria-live="polite"
            >
              <Typography variant="body2">
                {!target ? (
                  "These conditions pick nothing on their own. Tick the kind, or a condition on the span's attributes."
                ) : summary ? (
                  <>
                    Judges <TargetSummaryText summary={summary} />.
                  </>
                ) : (
                  'Reading what it picks…'
                )}
              </Typography>
            </Box>
            {match && (
              <Alert
                severity="info"
                role="status"
                data-testid="evaluate-same-as-saved"
              >
                These are the conditions of your saved target{' '}
                <Link
                  component={NextLink}
                  href={savedTargetHref(String(match.id))}
                >
                  {match.name}
                </Link>
                , used by {metricCount(match.metric_count)}. A metric you add
                this to follows it.
              </Alert>
            )}
            {replaced && (
              <Alert
                severity="success"
                data-testid="evaluate-replaced"
                action={
                  <Button color="inherit" size="small" onClick={undoReplace}>
                    Undo
                  </Button>
                }
              >
                <Link
                  component={NextLink}
                  href={metricHref(String(replaced.metric.id))}
                  color="inherit"
                >
                  {replaced.metric.name}
                </Link>{' '}
                now judges these spans from its next run.
              </Alert>
            )}
            {undone && (
              <Typography variant="body2" role="status">
                Change undone.
              </Typography>
            )}
            {failure && (
              <Alert severity="error" onClose={() => setFailure(null)}>
                {failure}
              </Alert>
            )}
            <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 1.5 }}>
              <Button
                ref={addRef}
                variant="contained"
                startIcon={<AddIcon />}
                endIcon={<ExpandMoreIcon />}
                aria-haspopup="menu"
                aria-expanded={!!menu}
                aria-controls={menu ? `${id}-menu` : undefined}
                id={`${id}-add`}
                disabled={!target || (!canCreate && !canUpdate)}
                onClick={e => setMenu(e.currentTarget)}
                data-testid="evaluate-add-to-metric"
                sx={TARGET_BUTTON_SX}
              >
                Add to a metric
              </Button>
              {match ? (
                <Button
                  ref={openSavedRef}
                  variant="outlined"
                  component={NextLink}
                  href={savedTargetHref(String(match.id))}
                  sx={TARGET_BUTTON_SX}
                >
                  Open saved target
                </Button>
              ) : (
                <Button
                  variant="outlined"
                  startIcon={<BookmarkAddOutlinedIcon />}
                  onClick={() => setSaveOpen(true)}
                  disabled={!target || !canCreate}
                  data-testid="evaluate-save-as-target"
                  sx={TARGET_BUTTON_SX}
                >
                  Save as a target
                </Button>
              )}
            </Box>
            {target && (
              <TargetPreviewPanel
                preview={preview.data}
                stale={preview.targetStale}
                loading={preview.isLoading}
                error={preview.error}
                blocked={null}
                noProject={!projectId}
                traces={TARGET_PREVIEW_TRACES}
                unitNoun={unitNoun(choice)}
              />
            )}
          </>
        )}
      </Box>
      <Popover
        anchorEl={menu}
        open={!!menu}
        onClose={closeMenu}
        anchorOrigin={{ vertical: 'bottom', horizontal: 'left' }}
        slotProps={{
          transition: {
            onEntered: () => searchRef.current?.querySelector('input')?.focus(),
          },
        }}
      >
        {canUpdate && (
          <Box
            ref={searchRef}
            sx={{ p: 1.5, pb: 1 }}
            onKeyDown={e => {
              if (e.key !== 'ArrowDown') return;
              e.preventDefault();
              listRef.current
                ?.querySelector<HTMLElement>('[role="menuitem"]')
                ?.focus();
            }}
          >
            <SearchPill
              value={metricSearch}
              onChange={setMetricSearch}
              placeholder={METRIC_SEARCH_LABEL}
              width="100%"
            />
          </Box>
        )}
        {(canCreate || offered.length > 0) && (
          <MenuList
            ref={listRef}
            id={`${id}-menu`}
            aria-labelledby={`${id}-add`}
            disabledItemsFocusable
            onKeyDown={e => {
              if (e.key === 'Tab') closeMenu();
            }}
          >
            {canCreate && (
              <MenuItem
                onClick={() => {
                  closeMenu();
                  if (!target) return;
                  router.push(
                    newMetricHref(
                      match ? { savedTargetId: String(match.id) } : { target }
                    )
                  );
                }}
                data-testid="evaluate-new-metric"
              >
                <AddIcon fontSize="small" sx={{ mr: 1 }} />A new metric
              </MenuItem>
            )}
            {canCreate && canUpdate && offered.length > 0 && <Divider />}
            {canUpdate &&
              offered.map(metric => {
                const already =
                  definitionKey(metric.config?.target) === key && !!target;
                const fits = takes(metric);
                return (
                  <MenuItem
                    key={metric.id}
                    disabled={already || !fits}
                    onClick={() => replaceTarget(metric)}
                    data-testid="evaluate-existing-metric"
                    sx={{ flexDirection: 'column', alignItems: 'flex-start' }}
                  >
                    <Typography variant="body2">{metric.name}</Typography>
                    <Typography variant="caption" color="text.secondary">
                      {already ? (
                        'Already judges these spans'
                      ) : !fits ? (
                        "Can't judge these spans"
                      ) : (
                        <>
                          Replaces its target:{' '}
                          <TargetSummaryText
                            summary={metric.target_summary_short ?? 'its own'}
                          />
                        </>
                      )}
                    </Typography>
                  </MenuItem>
                );
              })}
          </MenuList>
        )}
        {canUpdate && searchTerm && metrics.isSuccess && !offered.length && (
          <Typography
            variant="body2"
            color="text.secondary"
            role="status"
            sx={{ px: 2, pb: 1.5 }}
          >
            No metric is named like “{searchTerm}”.
          </Typography>
        )}
      </Popover>
      <SaveTargetDrawer
        open={saveOpen}
        onClose={() => setSaveOpen(false)}
        target={target}
        summary={summary ?? null}
        suggestedName={
          preview.targetStale ? null : preview.data?.suggested_name
        }
        afterSave="Then add it to a metric here, or pick it in a metric's Target section."
        onSaved={() => setJustSaved(true)}
      />
    </Box>
  );
}
