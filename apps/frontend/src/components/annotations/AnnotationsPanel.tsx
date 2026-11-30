'use client';

import React, { useMemo, useState } from 'react';
import {
  Avatar,
  Box,
  Button,
  Chip,
  IconButton,
  Paper,
  Stack,
  Tooltip,
  Typography,
  useTheme,
} from '@mui/material';
import { alpha } from '@mui/material/styles';
import AddIcon from '@mui/icons-material/Add';
import InfoOutlinedIcon from '@mui/icons-material/InfoOutlined';
import WarningAmberIcon from '@mui/icons-material/WarningAmber';
import { formatDistanceToNow } from 'date-fns';
import { BORDER_RADIUS, ELEVATION, GRID_CARD_INSET } from '@/styles/theme';
import StatusChip from '@/components/common/StatusChip';
import type { TestResultStatus } from '@/constants/outcomes';
import { MentionText } from '@/components/common/MentionTextInput';
import { DeleteModal } from '@/components/common/DeleteModal';
import { can } from '@/components/common/Can';
import { Capability } from '@/constants/capabilities';
import { isPassedStatusName } from '@/utils/test-result-status';
import {
  useAnnotationMutations,
  useEntityAnnotations,
} from '@/hooks/useAnnotations';
import {
  ANNOTATION_TARGET_LABELS,
  ENTITY_LEVEL_TARGETS,
  type Annotation,
  type AnnotationEntityType,
} from '@/utils/api-client/interfaces/annotation';
import { ANNOTATION_COPY } from './annotation-copy';
import { DeleteIcon } from '@/components/icons';
import { rem } from '@/styles/theme-constants';

/** The automated verdict, shown beside the human one so the difference is visible. */
export interface AutomatedVerdict {
  passed: boolean;
  /** Set when the verdict can be neither, e.g. Inconclusive; wins over `passed`. */
  status?: TestResultStatus;
  label: string;
  /** e.g. "3/4" when the verdict comes from counting metrics. */
  count?: string;
}

export interface AnnotationsPanelProps {
  entityType: AnnotationEntityType;
  /** Undefined while the parent is still loading; the panel just shows empty. */
  entityId: string | undefined;
  /** Null when nothing automated ran, e.g. a trace without metrics. */
  automatedStatus: AutomatedVerdict | null;
  currentUserId: string;
  /** From the parent's `matches_annotation`: the human verdict disagrees. */
  hasConflict?: boolean;
  /** Opens the create surface. Rendered by the caller, which owns the drawer. */
  onCreate?: () => void;
  /** Called after any write, for parents that live outside react-query. */
  onChanged?: () => void;
  /**
   * For a parent that shows the verdicts itself (the trace drawer's Evaluation
   * tab): drops the verdict row, and an empty list becomes one line.
   */
  compact?: boolean;
}

function verdictDisplay(statusName: string): {
  passed: boolean;
  label: string;
} {
  const name = statusName.toLowerCase();
  return {
    passed: isPassedStatusName(statusName),
    label: name === 'fail' ? 'Failed' : name === 'pass' ? 'Passed' : statusName,
  };
}

function relativeTime(value: string): string {
  try {
    return formatDistanceToNow(new Date(value), {
      addSuffix: true,
    }).toUpperCase();
  } catch {
    return 'N/A';
  }
}

/**
 * The annotations on one entity: the human verdict beside the automated one,
 * a conflict banner, and the list with resolve and delete.
 *
 * Rows are fetched per entity rather than read off the parent payload, so they
 * arrive with their own `permitted_actions` and each row can be gated on
 * itself. The parent still carries `annotation_summary` for grids and
 * indicators, which stay synchronous.
 */
export default function AnnotationsPanel({
  entityType,
  entityId,
  automatedStatus,
  currentUserId,
  hasConflict = false,
  onCreate,
  onChanged,
  compact = false,
}: AnnotationsPanelProps) {
  const theme = useTheme();
  const [showOthers, setShowOthers] = useState(false);
  const [toDelete, setToDelete] = useState<Annotation | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [resolvingId, setResolvingId] = useState<string | null>(null);

  const { annotations } = useEntityAnnotations(entityType, entityId);
  const { remove, setResolved } = useAnnotationMutations(entityType, entityId, {
    parentInvalidate: onChanged,
  });

  const canCreate = onCreate !== undefined;

  const sorted = useMemo(
    () =>
      [...annotations].sort(
        (a, b) =>
          new Date(b.updated_at).getTime() - new Date(a.updated_at).getTime()
      ),
    [annotations]
  );
  const mine = useMemo(
    () => sorted.filter(a => String(a.user_id) === currentUserId),
    [sorted, currentUserId]
  );
  const others = useMemo(
    () => sorted.filter(a => String(a.user_id) !== currentUserId),
    [sorted, currentUserId]
  );

  // Once the user has their own annotation, show everyone's. The toggle only
  // matters before they have annotated.
  const visible = mine.length > 0 || showOthers ? sorted : mine;

  const entityLevel = useMemo(
    () => sorted.find(a => a.target_type === ENTITY_LEVEL_TARGETS[entityType]),
    [sorted, entityType]
  );
  // Stands in for the human verdict when only a metric or a turn is annotated.
  const partLevel = useMemo(
    () =>
      entityLevel?.status?.name
        ? undefined
        : sorted.find(
            a =>
              a.target_type !== ENTITY_LEVEL_TARGETS[entityType] &&
              a.status?.name
          ),
    [sorted, entityType, entityLevel]
  );

  const handleToggleResolved = async (annotation: Annotation) => {
    try {
      setResolvingId(annotation.id);
      await setResolved(annotation.id, !annotation.resolved);
    } finally {
      setResolvingId(null);
    }
  };

  const handleConfirmDelete = async () => {
    if (!toDelete) return;
    try {
      setDeleting(true);
      await remove(toDelete.id);
      setToDelete(null);
    } finally {
      setDeleting(false);
    }
  };

  return (
    <Box
      sx={{
        p: compact ? 0 : 3,
        display: 'flex',
        flexDirection: 'column',
        gap: 2,
      }}
    >
      <Box
        sx={{
          display: compact ? 'none' : 'flex',
          alignItems: 'center',
          gap: 3,
          flexWrap: 'wrap',
        }}
      >
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
          <Typography variant="body2" color="text.primary">
            Automated:
          </Typography>
          {automatedStatus ? (
            <StatusChip
              passed={automatedStatus.passed}
              status={automatedStatus.status}
              label={
                automatedStatus.count
                  ? `${automatedStatus.label} ${automatedStatus.count}`
                  : automatedStatus.label
              }
              size="small"
              variant="outlined"
            />
          ) : (
            <Typography variant="body2" color="text.secondary">
              Not evaluated
            </Typography>
          )}
        </Box>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
          <Typography variant="body2" color="text.primary">
            {ANNOTATION_COPY.humanVerdictLabel}
          </Typography>
          {entityLevel?.status?.name ? (
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
              <StatusChip
                {...verdictDisplay(entityLevel.status.name)}
                size="small"
                variant="outlined"
              />
              {hasConflict && (
                <Chip
                  icon={
                    <WarningAmberIcon
                      sx={theme => ({
                        fontSize: `${theme.typography.caption.fontSize} !important`,
                      })}
                    />
                  }
                  label="Conflict"
                  size="small"
                  color="error"
                  variant="outlined"
                  sx={{
                    borderRadius: BORDER_RADIUS.pill,
                    '& .MuiChip-icon': { color: 'error.main' },
                  }}
                />
              )}
            </Box>
          ) : partLevel?.status?.name ? (
            <StatusChip
              passed={isPassedStatusName(partLevel.status.name)}
              label={`${verdictDisplay(partLevel.status.name).label} (${ANNOTATION_TARGET_LABELS[partLevel.target_type].toLowerCase()})`}
              size="small"
              variant="outlined"
            />
          ) : (
            <Chip
              label={ANNOTATION_COPY.noneChip}
              size="small"
              variant="outlined"
              sx={{ borderRadius: BORDER_RADIUS.pill }}
            />
          )}
        </Box>
      </Box>

      {hasConflict && (
        <Box
          sx={{
            bgcolor: t =>
              alpha(
                t.palette.warning.main,
                t.palette.mode === 'light'
                  ? t.palette.action.selectedOpacity
                  : t.palette.action.focusOpacity
              ),
            border: '1px solid',
            borderColor: 'warning.main',
            borderRadius: BORDER_RADIUS.xs,
            px: GRID_CARD_INSET,
            py: 1.5,
            display: 'flex',
            alignItems: 'flex-start',
            overflow: 'hidden',
          }}
        >
          <Box sx={{ pr: 1.5, py: 0.5, flexShrink: 0 }}>
            <WarningAmberIcon fontSize="small" sx={{ color: 'warning.main' }} />
          </Box>
          <Box
            sx={{
              display: 'flex',
              flexDirection: 'column',
              gap: 0.5,
              py: 1,
              flex: '1 0 0',
            }}
          >
            <Typography
              variant="body2"
              sx={theme => ({
                color: 'text.primary',
                fontWeight: theme.typography.fontWeightBold,
              })}
            >
              {ANNOTATION_COPY.conflictTitle}
            </Typography>
            <Typography variant="caption" sx={{ color: 'text.secondary' }}>
              {ANNOTATION_COPY.conflictBody}
            </Typography>
          </Box>
        </Box>
      )}

      {compact && visible.length === 0 ? (
        <Typography variant="caption" color="text.secondary">
          {sorted.length === 0
            ? ANNOTATION_COPY.emptyNone
            : ANNOTATION_COPY.emptyMine}
          {others.length > 0 && mine.length === 0 && !showOthers && (
            <Button
              variant="text"
              size="small"
              onClick={() => setShowOthers(true)}
              sx={{ textTransform: 'none', ml: 1, py: 0 }}
            >
              {ANNOTATION_COPY.showOthers(others.length)}
            </Button>
          )}
        </Typography>
      ) : sorted.length === 0 ? (
        <EmptyStateCard
          title={ANNOTATION_COPY.emptyNone}
          onCreate={canCreate ? onCreate : undefined}
        />
      ) : mine.length === 0 && !showOthers ? (
        <EmptyStateCard
          title={ANNOTATION_COPY.emptyMine}
          onCreate={canCreate ? onCreate : undefined}
          showOthersCount={others.length}
          onShowOthers={() => setShowOthers(true)}
        />
      ) : (
        <Paper
          variant="outlined"
          sx={{
            boxShadow: ELEVATION.xs,
            borderRadius: BORDER_RADIUS.md,
            overflow: 'hidden',
          }}
        >
          <Box
            sx={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              ...(compact
                ? { px: 2, pt: 1.5, pb: 1 }
                : { px: 3, pt: 3, pb: 2 }),
            }}
          >
            <Typography
              variant={compact ? 'caption' : 'h6'}
              color={compact ? 'text.primary' : 'primary'}
              sx={compact ? { fontWeight: 600 } : undefined}
            >
              {ANNOTATION_COPY.sectionTitle}
            </Typography>
            {canCreate && (
              <Button
                variant="outlined"
                size="small"
                startIcon={<AddIcon />}
                onClick={onCreate}
              >
                Create
              </Button>
            )}
          </Box>

          <Stack
            divider={<Box sx={{ borderTop: 1, borderColor: 'divider' }} />}
          >
            {visible.map(annotation => {
              const display = verdictDisplay(annotation.status?.name ?? '');
              const canUpdate = can(annotation, Capability.Annotation.UPDATE);
              const isResolving = resolvingId === annotation.id;
              const name = annotation.user?.name ?? '';
              return (
                <Box
                  key={annotation.id}
                  sx={{
                    ...(compact ? { px: 2, py: 1.5 } : { px: 3, py: 2 }),
                    opacity: annotation.resolved ? 0.7 : 1,
                  }}
                >
                  <Box
                    sx={{
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      mb: 1.5,
                    }}
                  >
                    <Box
                      sx={{ display: 'flex', alignItems: 'center', gap: 1.5 }}
                    >
                      <Avatar
                        sx={theme => ({
                          width: theme.spacing(4),
                          height: theme.spacing(4),
                          fontSize: theme.typography.caption.fontSize,
                          bgcolor: 'primary.main',
                        })}
                      >
                        {name.charAt(0).toUpperCase()}
                      </Avatar>
                      <Typography
                        variant="body2"
                        sx={theme => ({
                          fontWeight: theme.typography.fontWeightBold,
                        })}
                      >
                        {name}
                      </Typography>
                      <Typography
                        variant="caption"
                        color="text.secondary"
                        sx={{ letterSpacing: 0.5 }}
                      >
                        {relativeTime(annotation.updated_at)}
                      </Typography>
                    </Box>
                    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
                      {annotation.resolved && (
                        <Chip
                          size="small"
                          label="Resolved"
                          variant="outlined"
                          sx={theme => ({
                            height: theme.spacing(3),
                            fontSize: theme.typography.caption.fontSize,
                            borderRadius: BORDER_RADIUS.pill,
                            borderColor: 'success.main',
                            color: 'success.main',
                          })}
                        />
                      )}
                      <StatusChip
                        passed={display.passed}
                        label={display.label}
                        size="small"
                        variant="outlined"
                      />
                      {canUpdate && (
                        <Button
                          size="small"
                          variant="text"
                          disabled={isResolving}
                          onClick={e => {
                            e.stopPropagation();
                            void handleToggleResolved(annotation);
                          }}
                          sx={{
                            minWidth: 0,
                            px: 1,
                            color: 'primary.main',
                            '&:hover': {
                              color: 'primary.dark',
                              bgcolor: 'action.hover',
                            },
                          }}
                        >
                          {annotation.resolved ? 'Reopen' : 'Resolve'}
                        </Button>
                      )}
                      {can(annotation, Capability.Annotation.DELETE) && (
                        <Tooltip title={ANNOTATION_COPY.deleteTooltip}>
                          <IconButton
                            size="small"
                            onClick={e => {
                              e.stopPropagation();
                              setToDelete(annotation);
                            }}
                            sx={{
                              color: 'primary.main',
                              '& .MuiSvgIcon-root': { color: 'inherit' },
                              '&:hover': {
                                bgcolor: alpha(
                                  theme.palette.error.main,
                                  theme.palette.action.focusOpacity
                                ),
                                color: 'error.main',
                              },
                            }}
                          >
                            <DeleteIcon sx={{ fontSize: rem(18) }} />
                          </IconButton>
                        </Tooltip>
                      )}
                    </Box>
                  </Box>

                  <Box
                    sx={{
                      bgcolor: theme.palette.greyscale.fieldSurface,
                      borderRadius: BORDER_RADIUS.xs,
                      p: 2,
                    }}
                  >
                    <Typography
                      variant="body2"
                      sx={{ whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}
                    >
                      <MentionText text={annotation.comments ?? ''} />
                    </Typography>
                  </Box>
                </Box>
              );
            })}
          </Stack>
        </Paper>
      )}

      <DeleteModal
        open={toDelete !== null}
        onClose={() => setToDelete(null)}
        onConfirm={handleConfirmDelete}
        isLoading={deleting}
        title={ANNOTATION_COPY.deleteTitle}
        itemType="annotation"
        message={ANNOTATION_COPY.deleteMessage}
        confirmButtonText={ANNOTATION_COPY.deleteTitle}
        showTopBorder={true}
      />
    </Box>
  );
}

interface EmptyStateCardProps {
  title: string;
  /** Omit to hide the create button (the caller decides who may annotate). */
  onCreate?: () => void;
  showOthersCount?: number;
  onShowOthers?: () => void;
}

function EmptyStateCard({
  title,
  onCreate,
  showOthersCount,
  onShowOthers,
}: EmptyStateCardProps) {
  return (
    <Paper
      variant="outlined"
      sx={{
        p: 4,
        boxShadow: ELEVATION.xs,
        borderRadius: BORDER_RADIUS.md,
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'center',
        gap: 2,
        textAlign: 'center',
      }}
    >
      <InfoOutlinedIcon fontSize="large" sx={{ color: 'primary.main' }} />
      <Typography variant="h6" color="primary">
        {title}
      </Typography>
      <Typography variant="body2">{ANNOTATION_COPY.emptyBody}</Typography>
      {onCreate && (
        <Button
          variant="contained"
          startIcon={<AddIcon />}
          onClick={onCreate}
          sx={{ borderRadius: BORDER_RADIUS.md }}
        >
          {ANNOTATION_COPY.createButton}
        </Button>
      )}
      {showOthersCount !== undefined && showOthersCount > 0 && onShowOthers && (
        <Button
          variant="text"
          color="primary"
          onClick={onShowOthers}
          sx={{ textTransform: 'none', textDecoration: 'underline' }}
        >
          {ANNOTATION_COPY.showOthers(showOthersCount)}
        </Button>
      )}
    </Paper>
  );
}
