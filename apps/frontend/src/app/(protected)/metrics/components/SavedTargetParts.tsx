'use client';

import * as React from 'react';
import NextLink from 'next/link';
import Box from '@mui/material/Box';
import Button from '@mui/material/Button';
import Menu from '@mui/material/Menu';
import MenuItem from '@mui/material/MenuItem';
import Tooltip from '@mui/material/Tooltip';
import Typography from '@mui/material/Typography';
import BookmarkBorderIcon from '@mui/icons-material/BookmarkBorder';
import BookmarkIcon from '@mui/icons-material/Bookmark';
import CallSplitIcon from '@mui/icons-material/CallSplit';
import EditOutlinedIcon from '@mui/icons-material/EditOutlined';
import ExpandMoreIcon from '@mui/icons-material/ExpandMore';
import type { MetricTargetChoice } from '@/utils/api-client/interfaces/metric';
import type { SavedTarget } from '@/utils/api-client/interfaces/saved-target';
import { conditionWords, type TargetDraft } from '@/utils/metric-target-draft';
import { getMetricTargetIcon } from '@/utils/metric-targets';
import { BORDER_RADIUS } from '@/styles/theme-constants';
import TargetSummaryText, {
  summaryPlainText,
} from '@/app/(protected)/metrics/components/TargetSummaryText';
import {
  PRIMARY_ON_GREY,
  TARGET_BUTTON_SX,
  TARGET_HEIGHT_SX,
} from '@/app/(protected)/metrics/components/target-button-sx';
import { tertiaryButtonSx } from '@/components/common/tertiaryButtonSx';

/** The "Use a saved target" menu's widest, in theme spacing units. */
const SAVED_TARGET_MENU_WIDTH = 50;

/** The metrics directory. */
export const METRICS_HREF = '/metrics';

/** Where a saved target's page lives. */
export function savedTargetHref(id: string): string {
  return `${METRICS_HREF}/targets/${id}`;
}

/** Where a metric's page lives. */
export function metricHref(id: string): string {
  return `${METRICS_HREF}/${id}`;
}

/** "3 metrics", "1 metric". */
export function metricCount(count: number): string {
  return `${count} ${count === 1 ? 'metric' : 'metrics'}`;
}

/** "used by 3 metrics", or "not used yet". */
export function usageWords(count: number): string {
  return count ? `used by ${metricCount(count)}` : 'not used yet';
}

/** One label and value row of a read-only definition. */
function DefinitionRow({
  label,
  children,
}: {
  label: string;
  children: React.ReactNode;
}) {
  return (
    <Box
      sx={theme => ({
        display: 'flex',
        flexDirection: { xs: 'column', sm: 'row' },
        gap: { xs: 0.25, sm: 2 },
        px: 2,
        py: 1.25,
        '& + &': { borderTop: 1, borderColor: 'divider' },
        '& dt': {
          fontWeight: 'medium',
          flexShrink: 0,
          [theme.breakpoints.up('sm')]: { width: theme.spacing(26) },
        },
        '& dd': { m: 0, color: 'text.secondary', minWidth: 0 },
      })}
    >
      <Typography variant="body2" component="dt">
        {label}
      </Typography>
      <Typography variant="body2" component="dd">
        {children}
      </Typography>
    </Box>
  );
}

const code = (value: string) => `\`${value}\``;

/**
 * What a target picks, read-only, in the words of the Refine rows. Its pass
 * rule isn't shown: that is each metric's own.
 */
export function TargetDefinition({
  draft,
  registry,
}: {
  draft: TargetDraft;
  registry: MetricTargetChoice[];
}) {
  const choice = registry.find(c => c.on === draft.on);
  const perSpan = !!choice?.per_span;
  const names = [draft.name, ...(draft.moreNames ?? [])].filter(n => n.trim());
  const noun = choice?.noun_plural ?? 'spans';
  return (
    <Box
      component="dl"
      data-testid="target-definition"
      sx={{
        m: 0,
        border: 1,
        borderColor: 'divider',
        borderRadius: BORDER_RADIUS.sm,
      }}
    >
      <DefinitionRow label="Judges">
        <Box
          component="span"
          sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.75 }}
        >
          <Box component="span" aria-hidden sx={{ display: 'inline-flex' }}>
            {getMetricTargetIcon(draft.on, registry, 'small')}
          </Box>
          {choice?.label ?? draft.on}
        </Box>
      </DefinitionRow>
      {perSpan && (
        <DefinitionRow label="Which one">
          {names.length ? (
            <TargetSummaryText summary={names.map(code).join(' or ')} />
          ) : (
            `Any ${choice?.noun ?? 'span'}`
          )}
        </DefinitionRow>
      )}
      {perSpan && (
        <DefinitionRow label="Inside agent">
          {draft.within.trim() ? (
            <TargetSummaryText summary={code(draft.within.trim())} />
          ) : (
            'Any agent'
          )}
        </DefinitionRow>
      )}
      {(perSpan || draft.conditions.length > 0) && (
        <DefinitionRow label={`Only ${noun} where…`}>
          {draft.conditions.length
            ? draft.conditions.map(conditionWords).join('; ')
            : 'No conditions'}
        </DefinitionRow>
      )}
      <DefinitionRow label="What the metric reads">
        {draft.readInput.trim() || draft.readOutput.trim()
          ? `${draft.readInput.trim() || 'its own input'} and ${draft.readOutput.trim() || 'its own output'}`
          : 'Its own input and output'}
      </DefinitionRow>
    </Box>
  );
}

/**
 * The band at the top of the saved-target frame, as the Describe frame's: what
 * the metric follows, who else does, "Edit target" (its page) and "Detach".
 */
export function SavedTargetFrameHeader({
  name,
  id,
  otherMetrics,
  onDetach,
  detachRef,
  editRef,
}: {
  name: string;
  id: string;
  /** Metrics other than this one that use it; null while unknown. */
  otherMetrics: number | null;
  onDetach: () => void;
  /** For focus after Undo, and after a target is saved. */
  detachRef?: React.Ref<HTMLButtonElement>;
  editRef?: React.Ref<HTMLAnchorElement>;
}) {
  const buttonSx = { ...TARGET_BUTTON_SX, color: PRIMARY_ON_GREY };
  return (
    <Box
      data-testid="saved-target-frame-header"
      sx={{
        bgcolor: 'action.hover',
        px: 2,
        py: 1.5,
        display: 'flex',
        flexWrap: 'wrap',
        alignItems: 'center',
        gap: 1.5,
      }}
    >
      <BookmarkIcon aria-hidden sx={{ color: PRIMARY_ON_GREY }} />
      <Box sx={{ flex: 1, minWidth: 0 }}>
        <Typography
          variant="caption"
          component="p"
          sx={{ fontWeight: 'bold', color: PRIMARY_ON_GREY }}
        >
          Saved target
        </Typography>
        <Typography
          variant="body2"
          sx={{ fontWeight: 'medium', overflowWrap: 'anywhere' }}
          data-testid="saved-target-frame-name"
        >
          {name}
        </Typography>
        {otherMetrics !== null && (
          <Typography variant="caption" color="text.secondary" component="p">
            {otherMetrics > 0
              ? `Also used by ${metricCount(otherMetrics)}. Changes to it apply to all of them.`
              : 'No other metric uses it yet.'}
          </Typography>
        )}
      </Box>
      <Button
        component={NextLink}
        href={savedTargetHref(id)}
        ref={editRef}
        startIcon={<EditOutlinedIcon />}
        data-testid="saved-target-edit"
        sx={buttonSx}
      >
        Edit target
      </Button>
      <Button
        startIcon={<CallSplitIcon />}
        ref={detachRef}
        onClick={onDetach}
        data-testid="saved-target-detach"
        sx={buttonSx}
      >
        Detach
      </Button>
    </Box>
  );
}

/** "Use a saved target": the project's saved targets, each with what it picks and its use. */
export function UseSavedTargetButton({
  targets,
  onPick,
  offered,
  followingId,
}: {
  targets: SavedTarget[];
  onPick: (target: SavedTarget) => void;
  /** The targets this metric can take, by `on`; a saved target of another kind is off. */
  offered: string[];
  /** The saved target the metric already follows. */
  followingId?: string | null;
}) {
  const id = React.useId();
  const [anchor, setAnchor] = React.useState<HTMLElement | null>(null);
  if (!targets.length) return null;
  return (
    <>
      <Button
        size="small"
        id={`${id}-button`}
        startIcon={<BookmarkBorderIcon />}
        endIcon={<ExpandMoreIcon />}
        aria-haspopup="menu"
        aria-expanded={!!anchor}
        aria-controls={anchor ? `${id}-menu` : undefined}
        onClick={e => setAnchor(e.currentTarget)}
        data-testid="use-saved-target"
        sx={[tertiaryButtonSx, TARGET_HEIGHT_SX]}
      >
        Use a saved target
      </Button>
      <Menu
        id={`${id}-menu`}
        anchorEl={anchor}
        open={!!anchor}
        onClose={() => setAnchor(null)}
        slotProps={{
          list: {
            'aria-labelledby': `${id}-button`,
            disabledItemsFocusable: true,
          },
          // A long summary would stretch the menu; each line is cut instead.
          paper: {
            sx: { maxWidth: theme => theme.spacing(SAVED_TARGET_MENU_WIDTH) },
          },
        }}
      >
        {targets.map(t => {
          const takes = offered.includes(String(t.target.on));
          const current = String(t.id) === followingId;
          const note = current
            ? 'this metric follows it'
            : takes
              ? usageWords(t.metric_count)
              : "this metric can't judge these";
          const fullText = [
            t.name,
            t.target_summary && summaryPlainText(t.target_summary),
            note,
          ]
            .filter(Boolean)
            .join(' · ');
          return (
            // The lines are cut on screen; the full text shows on hover and on focus.
            <Tooltip
              key={t.id}
              title={fullText}
              placement="right"
              describeChild
            >
              <MenuItem
                disabled={!takes || current}
                onClick={() => {
                  setAnchor(null);
                  onPick(t);
                }}
                data-testid="saved-target-option"
                sx={{ flexDirection: 'column', alignItems: 'stretch' }}
              >
                <Typography
                  variant="body2"
                  noWrap
                  sx={{ fontWeight: 'medium' }}
                >
                  {t.name}
                </Typography>
                <Typography variant="caption" color="text.secondary" noWrap>
                  {t.target_summary && (
                    <>
                      <TargetSummaryText summary={t.target_summary} />
                      {' · '}
                    </>
                  )}
                  {note}
                </Typography>
              </MenuItem>
            </Tooltip>
          );
        })}
      </Menu>
    </>
  );
}
