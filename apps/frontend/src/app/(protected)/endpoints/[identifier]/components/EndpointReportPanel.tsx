'use client';

import { useEffect, useState } from 'react';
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
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import type {
  EndpointReport,
  EndpointReportKind,
  EndpointTraceTier,
} from '@/utils/api-client/interfaces/endpoint';
import type { MetricTargetChoice } from '@/utils/api-client/interfaces/metric';
import { useEndpointDetailContext } from './EndpointDetailContext';

export const REPORT_DAYS = 7;

const TIERS: Record<EndpointTraceTier, { label: string; detail: string }> = {
  none: {
    label: 'No traces',
    detail: `No call to this endpoint left a trace in the last ${REPORT_DAYS} days.`,
  },
  invocation: {
    label: 'Calls only',
    detail:
      'Traces hold only the call Rhesis makes: its input, output and timing.',
  },
  reported: {
    label: 'Reported',
    detail:
      'Traces also hold what the response mapping reports: tool calls, context, usage or metadata. These have no timing of their own.',
  },
  traced: {
    label: 'Traced',
    detail: "Traces also hold the endpoint's own spans, with their timing.",
  },
};

const FIELD_LABELS: Record<keyof EndpointReport['fields'], string> = {
  duration: 'Timing',
  status: 'Status',
  tokens: 'Tokens',
  cost: 'Cost',
};

const NOT_COUNTED =
  'Not counted: traces your app sends without going through Rhesis.';

const percent = (share: number) => `${Math.round(share * 100)}%`;

const codeSx: SxProps<Theme> = {
  fontFamily: theme => theme.typography.fontFamilyCode,
};

function KindsTable({ kinds }: { kinds: EndpointReportKind[] }) {
  return (
    <Table size="small" aria-label="Span kinds in recent traces">
      <TableHead>
        <TableRow>
          <TableCell>Kind</TableCell>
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
  labels: Record<string, string>;
}) {
  const missing = report.targets.filter(
    target => target.availability !== 'seen' && target.hint
  );
  if (missing.length === 0) return null;
  return (
    <Box>
      <Typography variant="subtitle2" component="h3" gutterBottom>
        How to get more
      </Typography>
      <Box component="ul" sx={{ m: 0, pl: 2.5 }}>
        {missing.map(target => (
          <Typography component="li" variant="body2" key={target.on}>
            <strong>{labels[target.on] ?? target.on}</strong>
            {target.availability === 'not_possible'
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
  labels: Record<string, string>;
}) {
  const tier = TIERS[report.tier] ?? TIERS.none;
  if (report.traces === 0) {
    return (
      <Stack spacing={2}>
        <Typography variant="body2" color="text.secondary">
          {tier.detail} Run a test, or send a message from the Test tab, then
          come back.
        </Typography>
        <TargetHints report={report} labels={labels} />
      </Stack>
    );
  }
  const fields = (
    Object.keys(FIELD_LABELS) as (keyof EndpointReport['fields'])[]
  ).filter(field => report.fields[field]);
  return (
    <Stack spacing={2.5}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5 }}>
        <Chip label={tier.label} color="primary" variant="outlined" />
        <Typography variant="body2">
          {tier.detail} From the newest {report.traces} trace
          {report.traces === 1 ? '' : 's'}.
        </Typography>
      </Box>
      {report.partial && (
        <Alert severity="info">
          Reading the traces took too long, so this shows part of them.
        </Alert>
      )}
      {report.kinds.length > 0 && <KindsTable kinds={report.kinds} />}
      <Box>
        <Typography variant="subtitle2" component="h3" gutterBottom>
          Fields present
        </Typography>
        <Typography variant="body2">
          {fields.length > 0
            ? fields.map(field => FIELD_LABELS[field]).join(', ')
            : 'None'}
        </Typography>
      </Box>
      {report.reported_keys.length > 0 && (
        <Box>
          <Typography variant="subtitle2" component="h3" gutterBottom>
            Reported keys
          </Typography>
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
  const [report, setReport] = useState<EndpointReport | null>(null);
  const [labels, setLabels] = useState<Record<string, string>>({});
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let active = true;
    const factory = new ApiClientFactory();
    setReport(null);
    setFailed(false);
    factory
      .getEndpointsClient()
      .getEndpointReport(endpoint.id, REPORT_DAYS)
      .then(result => active && setReport(result))
      .catch(() => active && setFailed(true));
    factory
      .getMetricsClient()
      .getMetricTargets()
      .then((choices: MetricTargetChoice[]) => {
        if (active) {
          setLabels(
            Object.fromEntries(choices.map(choice => [choice.on, choice.label]))
          );
        }
      })
      .catch(() => undefined);
    return () => {
      active = false;
    };
  }, [endpoint.id]);

  return (
    <SectionCard
      title="What this endpoint reports"
      subtitle={`From its newest traces of the last ${REPORT_DAYS} days. ${NOT_COUNTED}`}
    >
      {failed ? (
        <Alert severity="warning">
          Could not read what this endpoint reports. Try again later.
        </Alert>
      ) : report ? (
        <ReportBody report={report} labels={labels} />
      ) : (
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
          <CircularProgress size={20} aria-label="Reading recent traces" />
          <Typography variant="body2" color="text.secondary">
            Reading recent traces
          </Typography>
        </Box>
      )}
    </SectionCard>
  );
}
