'use client';

import * as React from 'react';
import Link from 'next/link';
import { Box, Link as MuiLink, Stack, Typography } from '@mui/material';
import { SectionCard } from '@/components/common/SectionCard';
import SectionEmptyState from '@/components/common/SectionEmptyState';
import { CategoryIcon } from '@/components/icons';
import {
  SESSION_ITEM_LABEL,
  SESSION_ITEM_PATH,
  SESSION_ITEM_ROLE,
  SESSION_STATUS,
} from '@/constants/dev-sessions';
import type { SessionItemGroup } from '@/utils/api-client/interfaces/dev-session';

function ItemGroup({ group }: { group: SessionItemGroup }) {
  const path = SESSION_ITEM_PATH[group.entity_type];
  const listed = group.entries.length;
  return (
    <Box>
      <Typography variant="subtitle2" component="p">
        {SESSION_ITEM_LABEL[group.entity_type] ?? group.entity_type} (
        {group.count})
      </Typography>
      {listed > 0 && (
        <Box component="ul" sx={{ my: 0.5, pl: 3 }}>
          {group.entries.map(entry => (
            <Box component="li" key={entry.id} sx={{ py: 0.5 }}>
              {path ? (
                <MuiLink
                  component={Link}
                  href={`${path}/${entry.id}`}
                  variant="body2"
                >
                  {entry.name || entry.id}
                </MuiLink>
              ) : (
                <Typography variant="body2">{entry.name}</Typography>
              )}
            </Box>
          ))}
        </Box>
      )}
      {listed > 0 && group.count > listed && (
        <Typography variant="caption" color="text.secondary">
          and {group.count - listed} more
        </Typography>
      )}
    </Box>
  );
}

/** Everything the session made or used, and what keep and discard do to it. */
export default function SessionItemsTab({
  items,
  status,
}: {
  items: SessionItemGroup[];
  status: string;
}) {
  if (items.length === 0) {
    return (
      <SectionCard>
        <SectionEmptyState
          icon={CategoryIcon}
          title="Nothing made yet"
          description="Everything the coding agent creates for this session is grouped here, so you can keep it as your suite or throw it away."
          inset={false}
        />
      </SectionCard>
    );
  }
  const created = items.filter(g => g.role === SESSION_ITEM_ROLE.CREATED);
  const used = items.filter(g => g.role === SESSION_ITEM_ROLE.USED);
  return (
    <>
      {created.length > 0 && (
        <SectionCard
          title="Made in this session"
          subtitle={
            status === SESSION_STATUS.DISCARDED
              ? 'These were discarded and are in the recycle bin, where you can restore them.'
              : 'Keep leaves these in your project as a suite to run again. Discard moves them to the recycle bin.'
          }
        >
          <Stack spacing={2}>
            {created.map(group => (
              <ItemGroup key={group.entity_type} group={group} />
            ))}
          </Stack>
        </SectionCard>
      )}
      {used.length > 0 && (
        <SectionCard
          title="Used, not made"
          subtitle="These existed before the session. Keep and discard leave them as they are."
        >
          <Stack spacing={2}>
            {used.map(group => (
              <ItemGroup key={group.entity_type} group={group} />
            ))}
          </Stack>
        </SectionCard>
      )}
    </>
  );
}
