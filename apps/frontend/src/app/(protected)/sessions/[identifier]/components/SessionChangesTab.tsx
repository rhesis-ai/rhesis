'use client';

import * as React from 'react';
import { Box, Link as MuiLink, Stack, Typography } from '@mui/material';
import { SectionCard } from '@/components/common/SectionCard';
import SectionEmptyState from '@/components/common/SectionEmptyState';
import { CodeIcon } from '@/components/icons';
import type { SessionChange } from '@/utils/api-client/interfaces/dev-session';
import { formatDate } from '@/utils/date';
import { shortSha } from '../../components/session-format';

/** The code the coding agent changed, in order, linked to the commit when pushed. */
export default function SessionChangesTab({
  changes,
  repoUrl,
}: {
  changes: SessionChange[];
  repoUrl: string | null;
}) {
  if (changes.length === 0) {
    return (
      <SectionCard>
        <SectionEmptyState
          icon={CodeIcon}
          title="No code changes yet"
          description="Each change the coding agent makes to your agent shows here, with the files and why."
          inset={false}
        />
      </SectionCard>
    );
  }
  return (
    <SectionCard
      title="Code changes"
      subtitle="The changes are in your repository like any other edit. Review them there."
    >
      <Stack spacing={3}>
        {changes.map((change, index) => (
          <Box key={change.at}>
            <Typography variant="subtitle2" component="p">
              Change {index + 1}
              <Box
                component="span"
                sx={{ color: 'text.secondary', fontWeight: 400, ml: 1 }}
              >
                {formatDate(change.at)}
              </Box>
            </Typography>
            {change.summary && (
              <Typography variant="body2" sx={{ mt: 0.5 }}>
                {change.summary}
              </Typography>
            )}
            <Box component="ul" sx={{ my: 0.5, pl: 3 }}>
              {change.files.map(path => (
                <li key={path}>
                  <Typography variant="body2" component="code">
                    {path}
                  </Typography>
                </li>
              ))}
            </Box>
            {change.sha &&
              (change.commit_url ? (
                <MuiLink
                  href={change.commit_url}
                  target="_blank"
                  rel="noopener noreferrer"
                  variant="body2"
                >
                  Commit {shortSha(change.sha)}
                </MuiLink>
              ) : (
                <Typography variant="body2" color="text.secondary">
                  Commit {shortSha(change.sha)}
                </Typography>
              ))}
          </Box>
        ))}
        {repoUrl && (
          <MuiLink
            href={repoUrl}
            target="_blank"
            rel="noopener noreferrer"
            variant="body2"
          >
            Open the repository
          </MuiLink>
        )}
      </Stack>
    </SectionCard>
  );
}
