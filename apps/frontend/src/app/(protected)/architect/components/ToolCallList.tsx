'use client';

import React, { useState, useRef, useEffect } from 'react';
import { Box, Typography, ButtonBase, Collapse, Tooltip } from '@mui/material';
import CheckCircleIcon from '@mui/icons-material/CheckCircle';
import ErrorIcon from '@mui/icons-material/Error';
import PendingOutlinedIcon from '@mui/icons-material/PendingOutlined';
import BuildCircleOutlinedIcon from '@mui/icons-material/BuildCircleOutlined';
import ExpandMoreIcon from '@mui/icons-material/ExpandMore';
import ExpandLessIcon from '@mui/icons-material/ExpandLess';
import { StreamingState } from '@/hooks/useArchitectChat';
import { rem } from '@/styles/theme-constants';

const VISIBLE_COMPLETED = 2;
const FOLD_DELAY_MS = 600;
const FOLD_DURATION_MS = 300;
const ENTER_DURATION_MS = 200;

function formatDuration(ms: number): string {
  if (ms < 1000) return `${ms}ms`;
  const secs = ms / 1000;
  if (secs < 60) return `${secs.toFixed(1)}s`;
  const mins = Math.floor(secs / 60);
  const rem = Math.round(secs % 60);
  return `${mins}m ${rem}s`;
}

function ElapsedTime({ startedAt }: { startedAt: number }) {
  const [now, setNow] = useState(Date.now());

  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, []);

  return (
    <Typography
      component="span"
      variant="caption"
      sx={{ opacity: 0.6, ml: 0.5 }}
    >
      {formatDuration(now - startedAt)}
    </Typography>
  );
}

interface ToolCallListProps {
  completedTools: StreamingState['completedTools'];
  activeTools: StreamingState['activeTools'];
  /**
   * Customise the collapsed-summary label. Defaults to
   * `"N completed"`. Pass `` n => `${n} earlier ${n === 1 ? 'turn' : 'turns'}` ``
   * when the list represents worker task-progress entries.
   */
  collapsedLabel?: (count: number) => string;
}

type CompletedTool = StreamingState['completedTools'][number];

/**
 * A call the agent held back rather than ran. It is due to be sent again, so it
 * is neither a success nor a failure and is never shown in red.
 */
function isDeferred(tool: CompletedTool): boolean {
  return !tool.success && tool.deferred === true;
}

/** A call that was sent and came back refused. */
function isFailure(tool: CompletedTool): boolean {
  return !tool.success && !isDeferred(tool);
}

/**
 * Drops calls a later call of the same tool recovered from. The retry worked, so
 * neither the stumble nor the held-back attempt is news to the user.
 */
export function unrecoveredTools(
  tools: StreamingState['completedTools']
): StreamingState['completedTools'] {
  return tools.filter(
    (tool, i) =>
      tool.success ||
      !tools
        .slice(i + 1)
        .some(later => later.tool === tool.tool && later.success)
  );
}

export default function ToolCallList({
  completedTools: allCompletedTools,
  activeTools,
  collapsedLabel = (n: number) => `${n} completed`,
}: ToolCallListProps) {
  const completedTools = unrecoveredTools(allCompletedTools);
  const [expandedCompleted, setExpandedCompleted] = useState(false);
  const [expandedReasoning, setExpandedReasoning] = useState<Set<number>>(
    new Set<number>()
  );

  const prevCompletedCountRef = useRef(completedTools.length);

  useEffect(() => {
    const prevCount = prevCompletedCountRef.current;
    const newCount = completedTools.length;
    prevCompletedCountRef.current = newCount;

    if (newCount <= prevCount) return;

    const newStartedAts: number[] = [];
    for (let i = prevCount; i < newCount; i++) {
      const t = completedTools[i];
      if (t?.reasoning) newStartedAts.push(t.startedAt);
    }
    if (newStartedAts.length === 0) return;

    setExpandedReasoning(prev => {
      const next = new Set(prev);
      newStartedAts.forEach(s => next.add(s));
      return next;
    });

    const timer = setTimeout(() => {
      setExpandedReasoning(prev => {
        const next = new Set(prev);
        newStartedAts.forEach(s => next.delete(s));
        return next;
      });
    }, FOLD_DELAY_MS);

    return () => clearTimeout(timer);
  }, [completedTools]);

  const hasTools = completedTools.length > 0 || activeTools.length > 0;
  if (!hasTools) return null;

  const visibleCount = activeTools.length > 0 ? 0 : VISIBLE_COMPLETED;
  const collapsedCount = completedTools.length - visibleCount;
  const shouldCollapse = collapsedCount > 0;
  const hiddenTools = shouldCollapse
    ? completedTools.slice(0, collapsedCount)
    : [];
  const visibleCompleted = shouldCollapse
    ? completedTools.slice(collapsedCount)
    : completedTools;
  const hiddenFailures = hiddenTools.filter(isFailure).length;
  const hiddenDeferred = hiddenTools.filter(isDeferred).length;
  // Each outcome counted apart, so "1 completed, 1 failed" is two calls.
  const hiddenSuccesses = collapsedCount - hiddenFailures - hiddenDeferred;
  const collapsedSummary = [
    hiddenSuccesses > 0 || (hiddenFailures === 0 && hiddenDeferred === 0)
      ? collapsedLabel(hiddenSuccesses)
      : null,
    hiddenDeferred > 0 ? `${hiddenDeferred} not sent` : null,
    hiddenFailures > 0 ? `${hiddenFailures} failed` : null,
  ]
    .filter(Boolean)
    .join(', ');

  const toggleReasoning = (startedAt: number) => {
    setExpandedReasoning(prev => {
      const next = new Set(prev);
      if (next.has(startedAt)) next.delete(startedAt);
      else next.add(startedAt);
      return next;
    });
  };

  const renderCompletedTool = (tool: CompletedTool) => (
    <Collapse
      key={`done-${tool.tool}-${tool.startedAt}`}
      in
      timeout={ENTER_DURATION_MS}
      appear
    >
      <Box sx={{ mb: 0.25 }}>
        <ButtonBase
          onClick={
            tool.reasoning ? () => toggleReasoning(tool.startedAt) : undefined
          }
          disableRipple={!tool.reasoning}
          sx={{
            display: 'flex',
            alignItems: 'center',
            gap: 1,
            textAlign: 'left',
            borderRadius: theme =>
              `${(theme.shape.borderRadius as number) / 2}px`,
            py: 0.125,
            cursor: tool.reasoning ? 'pointer' : 'default',
            '&:hover': tool.reasoning ? { bgcolor: 'action.hover' } : undefined,
          }}
        >
          {tool.success && (
            <CheckCircleIcon
              sx={{ fontSize: rem(14), color: 'success.main' }}
            />
          )}
          {isDeferred(tool) && (
            <PendingOutlinedIcon
              sx={{ fontSize: rem(14), color: 'text.disabled' }}
            />
          )}
          {isFailure(tool) && (
            <ErrorIcon sx={{ fontSize: rem(14), color: 'error.main' }} />
          )}
          <Tooltip
            title={
              isDeferred(tool)
                ? 'Not sent on this attempt'
                : isFailure(tool)
                  ? tool.error || ''
                  : ''
            }
          >
            <Typography
              variant="caption"
              color={isFailure(tool) ? 'error.main' : 'text.secondary'}
            >
              {tool.description || tool.tool}
            </Typography>
          </Tooltip>
          {tool.durationMs != null && (
            <Typography
              component="span"
              variant="caption"
              sx={{ opacity: 0.5 }}
            >
              {formatDuration(tool.durationMs)}
            </Typography>
          )}
        </ButtonBase>
        {tool.reasoning && (
          <Collapse
            in={expandedReasoning.has(tool.startedAt)}
            timeout={FOLD_DURATION_MS}
          >
            <Typography
              variant="caption"
              color="text.secondary"
              sx={{
                ml: 2.5,
                mt: 0.25,
                mb: 0.5,
                fontStyle: 'italic',
                display: 'block',
              }}
            >
              {tool.reasoning}
            </Typography>
          </Collapse>
        )}
      </Box>
    </Collapse>
  );

  return (
    <Box sx={{ ml: 2.5, borderLeft: 2, borderColor: 'divider', pl: 1 }}>
      {/* Active tools first — the user cares about what's running now */}
      {activeTools.map(tool => (
        <Collapse
          key={`active-${tool.startedAt}`}
          in
          timeout={ENTER_DURATION_MS}
          appear
        >
          <Box sx={{ mb: 0.25 }}>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
              <BuildCircleOutlinedIcon
                sx={{
                  fontSize: rem(14),
                  color: 'info.main',
                  '@keyframes spin': {
                    from: { transform: 'rotate(0deg)' },
                    to: { transform: 'rotate(360deg)' },
                  },
                  animation: 'spin 2s linear infinite',
                }}
              />
              <Typography variant="caption" color="info.main">
                {tool.description || tool.tool}
              </Typography>
              <ElapsedTime startedAt={tool.startedAt} />
            </Box>
            {tool.reasoning && (
              <Typography
                variant="caption"
                color="text.secondary"
                sx={{
                  ml: 2.5,
                  mt: 0.25,
                  mb: 0.5,
                  fontStyle: 'italic',
                  display: 'block',
                }}
              >
                {tool.reasoning}
              </Typography>
            )}
          </Box>
        </Collapse>
      ))}

      {/* Collapsed summary for completed tools */}
      {shouldCollapse && (
        <ButtonBase
          onClick={() => setExpandedCompleted(prev => !prev)}
          sx={{
            display: 'flex',
            alignItems: 'center',
            gap: 0.5,
            mb: 0.25,
            py: 0.125,
            borderRadius: theme =>
              `${(theme.shape.borderRadius as number) / 2}px`,
            '&:hover': { bgcolor: 'action.hover' },
          }}
        >
          {hiddenFailures > 0 ? (
            <ErrorIcon sx={{ fontSize: rem(14), color: 'error.main' }} />
          ) : (
            <CheckCircleIcon
              sx={{ fontSize: rem(14), color: 'success.main' }}
            />
          )}
          <Typography variant="caption" color="text.secondary">
            {collapsedSummary}
          </Typography>
          {expandedCompleted ? (
            <ExpandLessIcon
              sx={{ fontSize: rem(14), color: 'text.secondary' }}
            />
          ) : (
            <ExpandMoreIcon
              sx={{ fontSize: rem(14), color: 'text.secondary' }}
            />
          )}
        </ButtonBase>
      )}

      {/* Hidden completed tools (expandable) */}
      <Collapse in={expandedCompleted} timeout={200}>
        <Box sx={{ ml: 1, borderLeft: 1, borderColor: 'divider', pl: 1 }}>
          {hiddenTools.map(tool => renderCompletedTool(tool))}
        </Box>
      </Collapse>

      {/* Recent completed tools (visible when nothing is running) */}
      {visibleCompleted.map(tool => renderCompletedTool(tool))}
    </Box>
  );
}
