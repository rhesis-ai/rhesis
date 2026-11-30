'use client';

import * as React from 'react';
import {
  Box,
  Button,
  FormControlLabel,
  IconButton,
  Switch,
  TextField,
  Tooltip,
  Typography,
  useTheme,
} from '@mui/material';
import AddIcon from '@mui/icons-material/Add';
import ArrowDownwardIcon from '@mui/icons-material/ArrowDownward';
import ArrowUpwardIcon from '@mui/icons-material/ArrowUpward';
import DeleteOutlineIcon from '@mui/icons-material/DeleteOutline';
import JsonMonacoField from '@/app/(protected)/endpoints/[identifier]/components/JsonMonacoField';
import { BORDER_RADIUS } from '@/styles/theme-constants';
import {
  type DraftCall,
  type DraftList,
  callErrors,
  draftCall,
  moved,
} from './expected-tool-calls-draft';

const ARGUMENTS_HEIGHT = '120px';

interface ToolCallListEditorProps {
  list: DraftList;
  onChange: (list: DraftList) => void;
  /** Prefix for ids and accessible names, e.g. "Turn 2". */
  label: string;
  idPrefix: string;
  /** The switch's label; switched off, the list is "no expectation". */
  expectLabel: string;
  /** Shown under the switch when it is on and the list has no calls. */
  emptyHint: string;
}

interface CallRowProps {
  call: DraftCall;
  index: number;
  count: number;
  label: string;
  idPrefix: string;
  onChange: (call: DraftCall) => void;
  onMove: (to: number) => void;
  onRemove: () => void;
}

function CallRow({
  call,
  index,
  count,
  label,
  idPrefix,
  onChange,
  onMove,
  onRemove,
}: CallRowProps) {
  const theme = useTheme();
  const errors = callErrors(call);
  const number = index + 1;
  const name = `${label}, call ${number}`;
  const argumentsErrorId = `${idPrefix}-call-${call.key}-arguments-error`;
  const monacoTheme = theme.palette.mode === 'dark' ? 'vs-dark' : 'vs';

  return (
    <Box
      component="li"
      aria-label={name}
      sx={{
        listStyle: 'none',
        border: 1,
        borderColor: 'divider',
        borderRadius: BORDER_RADIUS.sm,
        p: 2,
        display: 'flex',
        flexDirection: 'column',
        gap: 1.5,
      }}
    >
      <Box sx={{ display: 'flex', alignItems: 'flex-start', gap: 1 }}>
        <TextField
          fullWidth
          size="small"
          label={`Tool name (call ${number})`}
          value={call.name}
          onChange={e => onChange({ ...call, name: e.target.value })}
          error={Boolean(errors.name)}
          helperText={errors.name}
          inputProps={{ spellCheck: false }}
        />
        <Tooltip title="Move up">
          <span>
            <IconButton
              aria-label={`Move ${name} up`}
              onClick={() => onMove(index - 1)}
              disabled={index === 0}
            >
              <ArrowUpwardIcon fontSize="small" />
            </IconButton>
          </span>
        </Tooltip>
        <Tooltip title="Move down">
          <span>
            <IconButton
              aria-label={`Move ${name} down`}
              onClick={() => onMove(index + 1)}
              disabled={index === count - 1}
            >
              <ArrowDownwardIcon fontSize="small" />
            </IconButton>
          </span>
        </Tooltip>
        <Tooltip title="Remove">
          <IconButton aria-label={`Remove ${name}`} onClick={onRemove}>
            <DeleteOutlineIcon fontSize="small" />
          </IconButton>
        </Tooltip>
      </Box>
      <FormControlLabel
        control={
          <Switch
            checked={call.anyArguments}
            onChange={e =>
              onChange({ ...call, anyArguments: e.target.checked })
            }
          />
        }
        label="Any arguments"
      />
      {!call.anyArguments && (
        <Box>
          <JsonMonacoField
            editorKey={`${idPrefix}-${call.key}`}
            ariaLabel={`Arguments for ${name} (JSON)`}
            height={ARGUMENTS_HEIGHT}
            theme={monacoTheme}
            value={call.argumentsText}
            error={Boolean(errors.arguments)}
            describedBy={errors.arguments ? argumentsErrorId : undefined}
            onChange={argumentsText => onChange({ ...call, argumentsText })}
            wrapperSx={{
              border: 1,
              borderColor: errors.arguments ? 'error.main' : 'divider',
              borderRadius: BORDER_RADIUS.sm,
              overflow: 'hidden',
            }}
          />
          {errors.arguments && (
            <Typography
              id={argumentsErrorId}
              variant="caption"
              color="error"
              role="alert"
            >
              {errors.arguments}
            </Typography>
          )}
        </Box>
      )}
    </Box>
  );
}

/** Edits one list of expected tool calls: names, arguments and their order. */
export default function ToolCallListEditor({
  list,
  onChange,
  label,
  idPrefix,
  expectLabel,
  emptyHint,
}: ToolCallListEditorProps) {
  const setCalls = (calls: DraftCall[]) => onChange({ ...list, calls });

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1.5 }}>
      <FormControlLabel
        control={
          <Switch
            checked={list.expected}
            onChange={e => onChange({ ...list, expected: e.target.checked })}
          />
        }
        label={expectLabel}
      />
      {list.expected && (
        <>
          {list.calls.length === 0 ? (
            <Typography variant="body2" color="text.secondary">
              {emptyHint}
            </Typography>
          ) : (
            <Box
              component="ol"
              aria-label={label}
              sx={{
                m: 0,
                p: 0,
                display: 'flex',
                flexDirection: 'column',
                gap: 1.5,
              }}
            >
              {list.calls.map((call, index) => (
                <CallRow
                  key={call.key}
                  call={call}
                  index={index}
                  count={list.calls.length}
                  label={label}
                  idPrefix={idPrefix}
                  onChange={next =>
                    setCalls(
                      list.calls.map(c => (c.key === call.key ? next : c))
                    )
                  }
                  onMove={to => setCalls(moved(list.calls, index, to))}
                  onRemove={() =>
                    setCalls(list.calls.filter(c => c.key !== call.key))
                  }
                />
              ))}
            </Box>
          )}
          <Box>
            <Button
              size="small"
              variant="outlined"
              startIcon={<AddIcon />}
              aria-label={`Add a call to ${label}`}
              onClick={() => setCalls([...list.calls, draftCall()])}
            >
              Add a call
            </Button>
          </Box>
        </>
      )}
    </Box>
  );
}
