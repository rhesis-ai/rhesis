'use client';

import * as React from 'react';
import Alert from '@mui/material/Alert';
import Box from '@mui/material/Box';
import Button from '@mui/material/Button';
import Chip from '@mui/material/Chip';
import Link from '@mui/material/Link';
import Typography from '@mui/material/Typography';
import type {
  CodeTryError,
  CodeTryResult,
  CodeTryRow,
} from '@/utils/api-client/interfaces/metric';
import { traceDrawerHref } from '@/app/(protected)/traces/components/trace-links';
import { formatDuration } from '@/utils/format-duration';
import { BORDER_RADIUS, CODE_FONT_SIZE } from '@/styles/theme-constants';

function plural(count: number, one: string): string {
  return `${count} ${count === 1 ? one : `${one}s`}`;
}

/** An error in one line, with the line of the code it is on. */
export function codeErrorText(error: CodeTryError): string {
  const what = [error.type, error.message].filter(Boolean).join(': ');
  return error.line ? `Line ${error.line}: ${what}` : what;
}

/** What a run of the code came to, for the heading and screen readers. */
export function trySummary(result: CodeTryResult): string {
  const failed = result.rows.filter(row => row.error).length;
  const passed = result.rows.filter(row => row.is_successful).length;
  const ran = result.example
    ? 'Ran on an example'
    : `Ran on ${plural(result.rows.length, 'result')} from recent traces`;
  const errors = failed ? `, ${plural(failed, 'error')}` : '';
  return `${ran}. ${passed} passed, ${result.rows.length - passed - failed} failed${errors}.`;
}

function CodeBlock({ label, text }: { label: string; text?: string | null }) {
  if (!text) return null;
  return (
    <Box>
      <Typography variant="caption" color="text.secondary" component="p">
        {label}
      </Typography>
      <Typography
        component="pre"
        tabIndex={0}
        role="group"
        aria-label={label}
        sx={{
          m: 0,
          fontFamily: theme => theme.typography.fontFamilyCode,
          fontSize: CODE_FONT_SIZE,
          whiteSpace: 'pre-wrap',
          overflowWrap: 'anywhere',
          maxHeight: theme => theme.spacing(20),
          overflow: 'auto',
        }}
      >
        {text}
      </Typography>
    </Box>
  );
}

function Verdict({ row }: { row: CodeTryRow }) {
  if (row.error) return <Chip size="small" label="Error" color="error" />;
  return (
    <Chip
      size="small"
      label={row.is_successful ? 'Passed' : 'Failed'}
      color={row.is_successful ? 'success' : 'default'}
    />
  );
}

function Row({ row, projectId }: { row: CodeTryRow; projectId: string }) {
  return (
    <Box
      component="li"
      data-testid="code-try-row"
      sx={{
        p: 2,
        border: 1,
        borderColor: 'divider',
        borderRadius: BORDER_RADIUS.sm,
        display: 'flex',
        flexDirection: 'column',
        gap: 1,
      }}
    >
      <Box
        sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}
      >
        <Verdict row={row} />
        {typeof row.duration_ms === 'number' && (
          <Typography variant="caption" color="text.secondary">
            {formatDuration(row.duration_ms)}
          </Typography>
        )}
        {row.trace_id && (
          <Link
            href={traceDrawerHref({ traceId: row.trace_id, projectId })}
            target="_blank"
            rel="noopener"
            variant="caption"
          >
            Open trace
          </Link>
        )}
      </Box>
      <Typography
        variant="body2"
        color={row.error ? 'error.main' : 'text.primary'}
        sx={{ overflowWrap: 'anywhere' }}
      >
        {row.error ? codeErrorText(row.error) : row.reason}
      </Typography>
      <CodeBlock label="Input" text={row.input} />
      <CodeBlock label="Output" text={row.output} />
      <CodeBlock
        label="Details"
        text={row.details ? JSON.stringify(row.details, null, 2) : null}
      />
      <CodeBlock label="Printed" text={row.stdout} />
    </Box>
  );
}

interface CodeTryPanelProps {
  result: CodeTryResult;
  projectId: string;
  /** The code or the target changed since this ran. */
  outdated: boolean;
  /** Ask the model to fix the first error; absent when it can't be asked now. */
  onFix?: (error: string) => void;
}

/** What the code did on a few recent results. */
export default function CodeTryPanel({
  result,
  projectId,
  outdated,
  onFix,
}: CodeTryPanelProps) {
  const failed = result.rows.find(row => row.error)?.error;
  return (
    <Box
      role="region"
      aria-label="Try it results"
      data-testid="code-try-results"
      sx={{ mt: 2, display: 'flex', flexDirection: 'column', gap: 1.5 }}
    >
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 2 }}>
        <Typography variant="body2" sx={{ fontWeight: 'medium' }}>
          {trySummary(result)}
        </Typography>
        {failed && onFix && !outdated && (
          <Button size="small" onClick={() => onFix(codeErrorText(failed))}>
            Fix with AI
          </Button>
        )}
      </Box>
      {outdated && (
        <Typography variant="body2" color="text.secondary">
          You changed the metric since. Try it again to see the new results.
        </Typography>
      )}
      {result.example && (
        <Alert severity="info">
          No recent trace has what the target picks, so the code ran on a
          made-up support conversation.
        </Alert>
      )}
      <Box
        component="ul"
        sx={{
          m: 0,
          p: 0,
          listStyle: 'none',
          display: 'flex',
          flexDirection: 'column',
          gap: 1.5,
        }}
      >
        {result.rows.map((row, index) => (
          // eslint-disable-next-line react/no-array-index-key -- one result's rows never reorder, and two can share a trace
          <Row key={index} row={row} projectId={projectId} />
        ))}
      </Box>
    </Box>
  );
}
