'use client';

import * as React from 'react';
import Link from 'next/link';
import { Box, Chip, Link as MuiLink, Stack, Typography } from '@mui/material';
import { SectionCard } from '@/components/common/SectionCard';
import SectionEmptyState from '@/components/common/SectionEmptyState';
import { CodeIcon, NotesIcon } from '@/components/icons';
import { SESSION_ITEM_PATH, type ApprovalMode } from '@/constants/dev-sessions';
import type {
  DevSessionPage,
  NamedRef,
} from '@/utils/api-client/interfaces/dev-session';
import { formatDate } from '@/utils/date';
import { formatMoney } from '@/utils/money';
import { plural } from '../../components/session-format';
import SessionApprovalCard from './SessionApprovalCard';
import ApprovalModeField from './ApprovalModeField';

const RISK_COLOR: Record<string, 'error' | 'warning' | 'default'> = {
  high: 'error',
  medium: 'warning',
};

function Refs({
  title,
  refs,
  entityType,
}: {
  title: string;
  refs: NamedRef[];
  entityType: string;
}) {
  if (refs.length === 0) return null;
  return (
    <Box>
      <Typography variant="subtitle2" component="p" sx={{ mb: 0.5 }}>
        {title}
      </Typography>
      <Box component="ul" sx={{ m: 0, pl: 3 }}>
        {refs.map(ref => (
          <Box component="li" key={ref.id} sx={{ py: 0.5 }}>
            <MuiLink
              component={Link}
              href={`${SESSION_ITEM_PATH[entityType]}/${ref.id}`}
            >
              {ref.name}
            </MuiLink>
          </Box>
        ))}
      </Box>
    </Box>
  );
}

/** What the coding agent read, its plan, and its notes. */
export default function SessionPlanTab({
  page,
  saving,
  highlightApproval,
  onApprove,
  onModeChange,
}: {
  page: DevSessionPage;
  saving: boolean;
  highlightApproval: boolean;
  onApprove: () => void;
  onModeChange: (mode: ApprovalMode) => void;
}) {
  const { read, plan } = page;
  return (
    <>
      <SessionApprovalCard
        approval={page.approval}
        approving={saving}
        highlight={highlightApproval}
        onApprove={onApprove}
      />
      {page.approval?.can_change_mode && (
        <ApprovalModeField
          mode={page.approval_mode}
          disabled={saving}
          onChange={onModeChange}
        />
      )}
      <SectionCard
        title="What the coding agent read"
        subtitle="The files it read to understand the agent, and why."
      >
        {read ? (
          <Stack spacing={2}>
            {read.summary && (
              <Typography variant="body1">{read.summary}</Typography>
            )}
            <Box component="ul" sx={{ m: 0, pl: 3 }}>
              {read.files.map(file => (
                <li key={file.path}>
                  <Typography variant="body2" component="span">
                    <Box component="code">{file.path}</Box>
                    {file.why ? `: ${file.why}` : ''}
                  </Typography>
                </li>
              ))}
            </Box>
          </Stack>
        ) : (
          <SectionEmptyState
            icon={CodeIcon}
            title="Nothing read yet"
            description="The coding agent logs the files it reads before it plans."
          />
        )}
      </SectionCard>

      <SectionCard
        title="The plan"
        subtitle="What the coding agent will check, and how it will start. You approve it once with the budget."
      >
        {plan ? (
          <Stack spacing={2}>
            {plan.summary && (
              <Typography variant="body1">{plan.summary}</Typography>
            )}
            {plan.flows.length > 0 && (
              <Box>
                <Typography variant="subtitle2" component="p" sx={{ mb: 0.5 }}>
                  Flows it looks at
                </Typography>
                <Stack spacing={1}>
                  {plan.flows.map(flow => (
                    <Stack
                      key={flow.name}
                      direction="row"
                      spacing={1}
                      alignItems="center"
                    >
                      <Chip
                        size="small"
                        label={`${flow.risk} risk`}
                        color={RISK_COLOR[flow.risk] ?? 'default'}
                        variant="outlined"
                      />
                      <Typography variant="body2">
                        {flow.name}
                        {flow.why ? `: ${flow.why}` : ''}
                      </Typography>
                    </Stack>
                  ))}
                </Stack>
              </Box>
            )}
            <Refs
              title="Requirements"
              refs={plan.requirements}
              entityType="Requirement"
            />
            <Refs title="Checks" refs={plan.metrics} entityType="Metric" />
            <Refs
              title="Conversations to play"
              refs={plan.test_sets}
              entityType="TestSet"
            />
            {plan.probes.length > 0 && (
              <Box>
                <Typography variant="subtitle2" component="p" sx={{ mb: 0.5 }}>
                  What it reads back from the world
                </Typography>
                <Box component="ul" sx={{ m: 0, pl: 3 }}>
                  {plan.probes.map(probe => (
                    <li key={probe.name}>
                      <Typography variant="body2">
                        {probe.name}
                        {probe.reads ? `: ${probe.reads}` : ''}
                      </Typography>
                    </li>
                  ))}
                </Box>
              </Box>
            )}
            {plan.first_check && (
              <Typography variant="body2" color="text.secondary">
                The first check plays{' '}
                {plural(
                  plan.first_check.conversations,
                  'conversation',
                  'conversations'
                )}
                {plan.first_check.estimate_usd != null
                  ? `, about ${formatMoney(plan.first_check.estimate_usd)}`
                  : ''}
                .
              </Typography>
            )}
          </Stack>
        ) : (
          <SectionEmptyState
            icon={NotesIcon}
            title="No plan yet"
            description="The coding agent proposes a plan after it reads the code."
          />
        )}
      </SectionCard>

      {page.notes.length > 0 && (
        <SectionCard title="Notes">
          <Stack spacing={1}>
            {page.notes.map(note => (
              <Typography key={note.at} variant="body2">
                <Box component="span" sx={{ color: 'text.secondary', mr: 1 }}>
                  {formatDate(note.at)}
                </Box>
                {note.text}
              </Typography>
            ))}
          </Stack>
        </SectionCard>
      )}
    </>
  );
}
