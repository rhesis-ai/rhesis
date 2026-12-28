'use client';

import * as React from 'react';
import { Box, Typography, useTheme } from '@mui/material';
import JsonMonacoField from '@/app/(protected)/endpoints/[identifier]/components/JsonMonacoField';
import { type ConfigDraft, parsedParameters } from './config-draft';
import { SPEC_COPY } from './strings';

const EMPTY_OBJECT = '{\n  \n}';

interface ParametersTabProps {
  testId: string;
  draft: ConfigDraft;
  setDraft: (next: ConfigDraft) => void;
  isEditing: boolean;
  showErrors: boolean;
}

/** Per-test values the endpoint's mapping reads, as a JSON object. */
export default function ParametersTab({
  testId,
  draft,
  setDraft,
  isEditing,
  showErrors,
}: ParametersTabProps) {
  const theme = useTheme();
  const invalid = parsedParameters(draft.parameters) === undefined;

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
      <Typography variant="body2" color="text.secondary">
        {SPEC_COPY.PARAMETERS_HINT}
      </Typography>
      {isEditing ? (
        <Box>
          <JsonMonacoField
            editorKey={`test-parameters-${testId}`}
            ariaLabel={SPEC_COPY.PARAMETERS}
            height="200px"
            theme={theme.palette.mode === 'dark' ? 'vs-dark' : 'vs'}
            value={draft.parameters || EMPTY_OBJECT}
            onChange={parameters => setDraft({ ...draft, parameters })}
          />
          {showErrors && invalid && (
            <Typography variant="caption" color="error" role="alert">
              {SPEC_COPY.PARAMETERS_INVALID}
            </Typography>
          )}
        </Box>
      ) : draft.parameters ? (
        <Box
          sx={{
            p: 2,
            borderRadius: 1,
            backgroundColor: 'action.hover',
            fontFamily: theme.typography.fontFamilyCode,
            fontSize: theme.typography.body2.fontSize,
            whiteSpace: 'pre-wrap',
            wordBreak: 'break-word',
          }}
        >
          {draft.parameters}
        </Box>
      ) : (
        <Typography variant="body2" color="text.secondary">
          {SPEC_COPY.NO_PARAMETERS}
        </Typography>
      )}
    </Box>
  );
}
