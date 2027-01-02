'use client';

import React, { useRef } from 'react';
import {
  Box,
  Button,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  Typography,
} from '@mui/material';
import { visuallyHidden } from '@mui/utils';
import { SkeletonSlot } from '@/components/loading/SkeletonMode';
import { TextPlaceholder } from '@/components/loading/TextPlaceholder';
import { BORDER_RADIUS } from '@/styles/theme';
import type {
  ComparisonExplanation as Explanation,
  FailureDifference,
} from '@/utils/api-client/interfaces/test-run';

/** "21 of 21" as a bar and the same text. */
function Share({
  count,
  color,
}: {
  count: string;
  color: 'error' | 'success';
}) {
  const [some, all] = count.split(' of ').map(Number);
  return (
    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
      <Box
        aria-hidden
        sx={{
          width: theme => theme.spacing(10),
          height: theme => theme.spacing(1),
          flexShrink: 0,
          borderRadius: BORDER_RADIUS.pill,
          bgcolor: 'action.hover',
          overflow: 'hidden',
        }}
      >
        <Box
          sx={{
            width: all ? `${(100 * some) / all}%` : 0,
            height: '100%',
            bgcolor: `${color}.main`,
          }}
        />
      </Box>
      <Box component="span" sx={{ whiteSpace: 'nowrap' }}>
        {count}
      </Box>
    </Box>
  );
}

function DifferenceRow({
  difference,
  byModel,
  onShowExample,
}: {
  difference: FailureDifference;
  byModel: boolean;
  onShowExample: (resultId: string) => void;
}) {
  const what = difference.what.replaceAll('`', '');
  const { example } = difference;
  return (
    <TableRow>
      <TableCell>
        <TextPlaceholder>{what}</TextPlaceholder>
        {byModel && (
          <Typography
            variant="caption"
            color="text.secondary"
            sx={{ display: 'block' }}
          >
            Suggested by a model, confirmed by counting
          </Typography>
        )}
      </TableCell>
      <TableCell>
        <SkeletonSlot sx={{ width: 'fit-content' }}>
          <Box sx={{ width: 'fit-content' }}>
            <Share count={difference.failing} color="error" />
          </Box>
        </SkeletonSlot>
      </TableCell>
      <TableCell>
        <SkeletonSlot sx={{ width: 'fit-content' }}>
          <Box sx={{ width: 'fit-content' }}>
            <Share count={difference.passing} color="success" />
          </Box>
        </SkeletonSlot>
      </TableCell>
      <TableCell align="right">
        {example && (
          <SkeletonSlot sx={{ ml: 'auto', width: 'fit-content' }}>
            <Button
              size="small"
              aria-label={`Show an example: ${what}`}
              onClick={() => onShowExample(example)}
            >
              Show an example
            </Button>
          </SkeletonSlot>
        )}
      </TableCell>
    </TableRow>
  );
}

interface ComparisonExplanationProps {
  explanation: Explanation;
  /** Opens a failing test result beside one that passed. */
  onShowExample: (resultId: string) => void;
  /** Asks a model to look. Left out for someone who may not store a comparison. */
  onExplain?: () => void;
  explaining?: boolean;
}

/** What failing trials did and passing trials of the same tests didn't. */
export default function ComparisonExplanation({
  explanation,
  onShowExample,
  onExplain,
  explaining = false,
}: ComparisonExplanationProps) {
  const { model, note } = explanation;
  const noticed = model?.differences ?? [];
  const found = explanation.differences.length + noticed.length > 0;
  const canAsk = !model && onExplain !== undefined;
  const box = useRef<HTMLDivElement>(null);
  const ask = () => {
    // The button goes away with the answer, so keep the keyboard here.
    box.current?.focus();
    onExplain?.();
  };

  return (
    <Box
      ref={box}
      tabIndex={-1}
      aria-busy={explaining}
      sx={{
        display: 'flex',
        flexDirection: 'column',
        gap: 2,
        alignItems: 'flex-start',
        outline: 'none',
      }}
    >
      {found && (
        <Box sx={{ width: '100%', overflowX: 'auto' }}>
          <Table
            size="small"
            aria-label="What the tests that now fail have in common"
          >
            <TableHead>
              <TableRow>
                <TableCell>
                  <TextPlaceholder>What happened</TextPlaceholder>
                </TableCell>
                <TableCell>
                  <TextPlaceholder>In failing trials</TextPlaceholder>
                </TableCell>
                <TableCell>
                  <TextPlaceholder>In passing trials</TextPlaceholder>
                </TableCell>
                <TableCell>
                  <Box component="span" sx={visuallyHidden}>
                    Example
                  </Box>
                </TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {explanation.differences.map(one => (
                <DifferenceRow
                  key={one.what}
                  difference={one}
                  byModel={false}
                  onShowExample={onShowExample}
                />
              ))}
              {noticed.map(one => (
                <DifferenceRow
                  key={one.what}
                  difference={one}
                  byModel
                  onShowExample={onShowExample}
                />
              ))}
            </TableBody>
          </Table>
        </Box>
      )}
      {!found && !note && (
        <Typography variant="body2" color="text.secondary">
          {model
            ? 'Nothing stands out.'
            : 'Nothing stands out in the tool calls.'}
        </Typography>
      )}
      {note && (
        <Typography variant="body2" color="text.secondary">
          {note}
        </Typography>
      )}
      {canAsk && (
        <Button
          variant="outlined"
          size="small"
          onClick={ask}
          disabled={explaining}
        >
          {explaining ? 'Explaining…' : 'Explain with a model'}
        </Button>
      )}
    </Box>
  );
}
