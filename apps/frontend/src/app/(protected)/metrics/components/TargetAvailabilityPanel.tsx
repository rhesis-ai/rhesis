'use client';

import * as React from 'react';
import NextLink from 'next/link';
import Alert from '@mui/material/Alert';
import Box from '@mui/material/Box';
import Link from '@mui/material/Link';
import Paper from '@mui/material/Paper';
import Skeleton from '@mui/material/Skeleton';
import Typography from '@mui/material/Typography';
import type { SvgIconComponent } from '@mui/icons-material';
import BlockIcon from '@mui/icons-material/Block';
import CheckCircleOutlineIcon from '@mui/icons-material/CheckCircleOutline';
import HelpOutlineIcon from '@mui/icons-material/HelpOutline';
import {
  TARGET_AVAILABILITY,
  type TargetAvailability,
} from '@/constants/endpoint-report';
import type {
  EndpointTargetAvailability,
  TargetAvailabilityReport,
} from '@/utils/api-client/interfaces/metric';
import { useAnnounce } from '@/components/common/LiveAnnouncer';
import VisuallyHidden from '@/components/common/VisuallyHidden';
import { getApiErrorMessage } from '@/utils/error-utils';
import { BORDER_RADIUS } from '@/styles/theme-constants';

/** Where an endpoint's own page lives. */
const ENDPOINT_PAGE = '/endpoints';

const STATUS: Record<
  TargetAvailability,
  {
    icon: SvgIconComponent;
    color: 'success.main' | 'warning.main' | 'error.main';
  }
> = {
  [TARGET_AVAILABILITY.SEEN]: {
    icon: CheckCircleOutlineIcon,
    color: 'success.main',
  },
  [TARGET_AVAILABILITY.NOT_SEEN]: {
    icon: HelpOutlineIcon,
    color: 'warning.main',
  },
  [TARGET_AVAILABILITY.NOT_POSSIBLE]: { icon: BlockIcon, color: 'error.main' },
};

interface TargetAvailabilityPanelProps {
  report: TargetAvailabilityReport | undefined;
  /** The draft changed and the list hasn't caught up yet. */
  stale: boolean;
  error: Error | null;
  /** Why there is nothing to check yet (an incomplete draft), or null. */
  blocked: string | null;
  noProject: boolean;
  /** How many days of traces each endpoint is read for. */
  days: number;
}

function plural(value: number, one: string, many: string): string {
  return `${value} ${value === 1 ? one : many}`;
}

/** The status in words; the icon and colour only repeat it. */
export function availabilityText(entry: EndpointTargetAvailability): string {
  if (entry.availability === TARGET_AVAILABILITY.NOT_POSSIBLE) {
    return "Can't report it with its current settings";
  }
  if (entry.recent_traces === null) {
    return 'Its settings allow it. Its traces took too long to check';
  }
  if (entry.availability === TARGET_AVAILABILITY.SEEN) {
    return `Seen in ${entry.traces} of ${plural(entry.recent_traces, 'recent trace', 'recent traces')}`;
  }
  if (entry.recent_traces === 0) return 'No recent traces yet';
  return `Not seen in its ${plural(entry.recent_traces, 'recent trace', 'recent traces')}`;
}

/** What screen readers hear once the list settles. */
export function availabilityAnnouncement(
  report: TargetAvailabilityReport
): string {
  if (report.partial) {
    return "Reading the endpoints' traces took too long, so only their settings were checked.";
  }
  const seen = report.endpoints.filter(
    entry => entry.availability === TARGET_AVAILABILITY.SEEN
  ).length;
  return `Reported by ${seen} of ${plural(report.endpoints.length, 'endpoint', 'endpoints')}.`;
}

function EndpointRow({ entry }: { entry: EndpointTargetAvailability }) {
  const status = STATUS[entry.availability];
  const Icon = status.icon;
  return (
    <Box
      component="li"
      sx={{
        display: 'flex',
        gap: 1,
        py: 1,
        borderTop: 1,
        borderColor: 'divider',
        '&:first-of-type': { borderTop: 0, pt: 0 },
      }}
    >
      <Icon
        aria-hidden
        fontSize="small"
        sx={{ color: status.color, mt: 0.25 }}
      />
      <Box sx={{ minWidth: 0 }}>
        <Link
          component={NextLink}
          href={`${ENDPOINT_PAGE}/${entry.endpoint_id}`}
          underline="hover"
          variant="body2"
          sx={{ fontWeight: 'medium', wordBreak: 'break-word' }}
        >
          {entry.name}
        </Link>
        <Typography variant="body2" color="text.secondary">
          {availabilityText(entry)}
        </Typography>
        {entry.hint && (
          <Typography variant="body2" sx={{ mt: 0.5 }}>
            {entry.hint}
          </Typography>
        )}
      </Box>
    </Box>
  );
}

/**
 * "Reported by": for each of the project's endpoints, whether its recent
 * traces hold what the draft target picks, whether its settings rule the
 * target out, and how to get it from the rest.
 */
export default function TargetAvailabilityPanel({
  report,
  stale,
  error,
  blocked,
  noProject,
  days,
}: TargetAvailabilityPanelProps) {
  const headingId = React.useId();
  const announce = useAnnounce();
  const announced = React.useRef<string | null>(null);

  // Polite, once per settled list, as the preview announces its counts.
  React.useEffect(() => {
    if (stale) {
      announced.current = null;
      return;
    }
    if (!report) return;
    const message = availabilityAnnouncement(report);
    if (message === announced.current) return;
    announced.current = message;
    announce(message);
  }, [report, stale, announce]);

  const content = () => {
    if (noProject) {
      return (
        <Typography variant="body2" color="text.secondary">
          No project is selected, so there are no endpoints to check.
        </Typography>
      );
    }
    if (blocked) {
      return (
        <Typography variant="body2" color="text.secondary">
          {blocked}
        </Typography>
      );
    }
    if (error) {
      return (
        <Alert severity="error" data-testid="target-availability-error">
          {getApiErrorMessage(error, 'Checking the endpoints failed.')}
        </Alert>
      );
    }
    if (!report) {
      return (
        <Box role="status">
          <VisuallyHidden component="span">
            Checking the endpoints
          </VisuallyHidden>
          <Box aria-hidden>
            <Skeleton variant="text" />
            <Skeleton variant="text" />
          </Box>
        </Box>
      );
    }
    if (report.endpoints.length === 0) {
      return (
        <Typography variant="body2" color="text.secondary">
          This project has no endpoints yet.
        </Typography>
      );
    }
    return (
      <>
        <Box
          component="ul"
          aria-label="Endpoints"
          sx={{ listStyle: 'none', p: 0, m: 0 }}
        >
          {report.endpoints.map(entry => (
            <EndpointRow key={entry.endpoint_id} entry={entry} />
          ))}
        </Box>
        {report.partial && (
          <Typography
            variant="caption"
            color="text.secondary"
            component="p"
            sx={{ mt: 1 }}
            data-testid="target-availability-partial"
          >
            Reading the traces took too long, so this shows only what each
            endpoint&apos;s settings allow.
          </Typography>
        )}
        {report.more_endpoints && (
          <Typography
            variant="caption"
            color="text.secondary"
            component="p"
            sx={{ mt: 1 }}
          >
            Showing the first {report.endpoints.length} endpoints by name.
          </Typography>
        )}
      </>
    );
  };

  return (
    <Paper
      variant="outlined"
      component="section"
      aria-labelledby={headingId}
      aria-busy={stale}
      data-testid="target-availability"
      sx={{
        p: 2,
        borderRadius: BORDER_RADIUS.md,
        opacity: stale && report ? 0.6 : 1,
        transition: theme => theme.transitions.create('opacity'),
      }}
    >
      <Typography id={headingId} variant="subtitle1" component="h3">
        Reported by
      </Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
        This project&apos;s endpoints, from their traces of the last{' '}
        {plural(days, 'day', 'days')}
      </Typography>
      {content()}
    </Paper>
  );
}
