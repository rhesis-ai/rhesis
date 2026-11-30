'use client';

import { useMemo, type ReactNode } from 'react';
import {
  Alert,
  Box,
  Chip,
  CircularProgress,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  Typography,
} from '@mui/material';
import type { SxProps, Theme } from '@mui/material/styles';
import SectionCard from '@/components/common/SectionCard';
import {
  ENDPOINT_TRACE_TIERS,
  REPORT_DAYS,
  TARGET_AVAILABILITY,
  type EndpointTraceTier,
} from '@/constants/endpoint-report';
import { useEndpointReport } from '@/hooks/useEndpointReport';
import { useMetricTargets } from '@/hooks/useLookups';
import type {
  EndpointReport,
  EndpointReportKind,
} from '@/utils/api-client/interfaces/endpoint';
import { useEndpointDetailContext } from './EndpointDetailContext';

const TIERS: Record<EndpointTraceTier, { label: string; detail: string }> = {
  [ENDPOINT_TRACE_TIERS.NONE]: {
    label: 'No traces',
    detail: `No call to this endpoint left a trace in the last ${REPORT_DAYS} days.`,
  },
  [ENDPOINT_TRACE_TIERS.INVOCATION]: {
    label: 'Calls only',
    detail:
      'Traces hold only the call Rhesis makes: its input, output and timing.',
  },
  [ENDPOINT_TRACE_TIERS.REPORTED]: {
    label: 'Reported',
    detail:
      'Traces also hold what the response mapping reports: tool calls, context, usage or metadata. These have no timing of their own.',
  },
  [ENDPOINT_TRACE_TIERS.TRACED]: {
    label: 'Traced',
    detail: "Traces also hold the endpoint's own spans, with their timing.",
  },
  [ENDPOINT_TRACE_TIERS.UNKNOWN]: {
    label: 'Unknown',
    detail: 'Reading the traces took too long to tell what they hold.',
  },
};

const FIELD_LABELS: Record<keyof EndpointReport['fields'], string> = {
  duration: 'Timing',
  status: 'Status',
  tokens: 'Tokens',
  cost: 'Cost',
};

const COUNTED =
  "Counts the calls Rhesis makes, traces linked to test results run against it, and traces of the SDK's @endpoint functions while the connector runs. Other traces your app sends aren't counted.";

const percent = (share: number) => `${Math.round(share * 100)}%`;

const codeSx: SxProps<Theme> = {
  fontFamily: theme => theme.typography.fontFamilyCode,
};

type Labels = Record<string, string>;

function SubHeading({ children }: { children: ReactNode }) {
  return (
    <Typography variant="subtitle2" component="p" gutterBottom>
      {children}
    </Typography>
  );
}

function KindsTable({
  kinds,
  labels,
}: {
  kinds: EndpointReportKind[];
  labels: Labels;
}) {
  return (
    <Table size="small" aria-label="Span kinds in recent traces">
      <TableHead>
        <TableRow>
          <TableCell>Kind</TableCell>
          <TableCell>Judged by</TableCell>
          <TableCell align="right">Spans</TableCell>
          <TableCell align="right">Traces</TableCell>
          <TableCell align="right">Timed</TableCell>
          <TableCell>Names</TableCell>
        </TableRow>
      </TableHead>
      <TableBody>
        {kinds.map(kind => (
          <TableRow key={kind.kind}>
            <TableCell component="th" scope="row">
              <Typography variant="body2" sx={codeSx}>
                {kind.kind}
              </Typography>
            </TableCell>
            <TableCell>
              {kind.target ? (labels[kind.target] ?? kind.target) : 'None'}
            </TableCell>
            <TableCell align="right">{kind.spans}</TableCell>
            <TableCell align="right">{kind.traces}</TableCell>
            <TableCell align="right">{percent(kind.timed_share)}</TableCell>
            <TableCell>
              <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 0.5 }}>
                {kind.names.map(name => (
                  <Chip
                    key={name.name}
                    size="small"
                    variant="outlined"
                    label={`${name.name} (${name.count})`}
                  />
                ))}
              </Box>
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

function TargetHints({
  report,
  labels,
}: {
  report: EndpointReport;
  labels: Labels;
}) {
  const missing = report.targets.filter(
    target => target.availability !== TARGET_AVAILABILITY.SEEN && target.hint
  );
  if (missing.length === 0) return null;
  return (
    <Box>
      <SubHeading>How to get more</SubHeading>
      <Box component="ul" sx={{ m: 0, pl: 2.5 }}>
        {missing.map(target => (
          <Typography component="li" variant="body2" key={target.on}>
            <strong>{labels[target.on] ?? target.on}</strong>
            {target.availability === TARGET_AVAILABILITY.NOT_POSSIBLE
              ? ' is not possible with these settings. '
              : ' was not seen yet. '}
            {target.hint}
          </Typography>
        ))}
      </Box>
    </Box>
  );
}

function ReportBody({
  report,
  labels,
}: {
  report: EndpointReport;
  labels: Labels;
}) {
  const tier = TIERS[report.tier] ?? TIERS[ENDPOINT_TRACE_TIERS.UNKNOWN];
  const partial = report.partial && (
    <Alert severity="info">
      Reading the traces took too long, so this shows only part of them.
    </Alert>
  );
  if (report.traces === 0) {
    return (
      <Stack spacing={2}>
        {partial || (
          <Typography variant="body2" color="text.secondary">
            {tier.detail} Run a test, or send a message from the Test tab, then
            come back.
          </Typography>
        )}
        <TargetHints report={report} labels={labels} />
      </Stack>
    );
  }
  const fields = (
    Object.keys(FIELD_LABELS) as (keyof EndpointReport['fields'])[]
  ).filter(field => report.fields[field]);
  return (
    <Stack spacing={2.5}>
      {partial}
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5 }}>
        <Chip label={tier.label} color="primary" variant="outlined" />
        <Typography variant="body2">
          {tier.detail} From the newest {report.traces} trace
          {report.traces === 1 ? '' : 's'}.
        </Typography>
      </Box>
      {report.kinds.length > 0 && (
        <KindsTable kinds={report.kinds} labels={labels} />
      )}
      <Box>
        <SubHeading>Fields present beyond the call</SubHeading>
        <Typography variant="body2">
          {fields.length > 0
            ? fields.map(field => FIELD_LABELS[field]).join(', ')
            : 'None'}
        </Typography>
      </Box>
      {report.reported_keys.length > 0 && (
        <Box>
          <SubHeading>Reported keys</SubHeading>
          <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 0.5 }}>
            {report.reported_keys.map(key => (
              <Chip key={key} size="small" label={key} sx={codeSx} />
            ))}
          </Box>
        </Box>
      )}
      <TargetHints report={report} labels={labels} />
    </Stack>
  );
}

/** What the endpoint's recent traces hold, and how to get the spans a metric needs. */
export default function EndpointReportPanel() {
  const { endpoint } = useEndpointDetailContext();
  const { data: report, isError } = useEndpointReport(endpoint.id);
  const { data: targets } = useMetricTargets();
  const labels = useMemo<Labels>(
    () =>
      Object.fromEntries(
        (targets ?? []).map(choice => [choice.on, choice.label])
      ),
    [targets]
  );

  return (
    <SectionCard
      title="What this endpoint reports"
      subtitle={`From its newest traces of the last ${REPORT_DAYS} days. ${COUNTED}`}
    >
      {isError ? (
        <Alert severity="warning">
          Could not read what this endpoint reports. Try again later.
        </Alert>
      ) : report ? (
        <ReportBody report={report} labels={labels} />
      ) : (
        <Box
          role="status"
          sx={{ display: 'flex', alignItems: 'center', gap: 1 }}
        >
          <CircularProgress size={20} aria-hidden />
          <Typography variant="body2" color="text.secondary">
            Reading recent traces
          </Typography>
        </Box>
      )}
    </SectionCard>
  );
}
