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
import { sectionEditButtonSx } from '@/components/common/SectionCardActions';
import { BORDER_RADIUS, rem } from '@/styles/theme-constants';
import {
  type DraftCall,
  type DraftList,
  callErrors,
  draftCall,
  moved,
} from '@/components/tests/spec-editor/expected-tool-calls-draft';

const ARGUMENTS_HEIGHT = '120px';

type Direction = 'up' | 'down';

interface ToolCallListEditorProps {
  list: DraftList;
  onChange: (list: DraftList) => void;
  /** Prefix for ids and accessible names, e.g. "Reply 2". */
  label: string;
  idPrefix: string;
  /** Shown when the list expects no calls at all. */
  emptyHint: string;
  /** Show every error, as after a save was refused, not only those of fields left. */
  showErrors?: boolean;
}

interface CallRowProps {
  call: DraftCall;
  index: number;
  count: number;
  label: string;
  idPrefix: string;
  showErrors: boolean;
  onChange: (call: DraftCall) => void;
  onMove: (to: number, direction: Direction) => void;
  onRemove: () => void;
  buttonRef: (direction: Direction, node: HTMLButtonElement | null) => void;
}

function CallRow({
  call,
  index,
  count,
  label,
  idPrefix,
  showErrors,
  onChange,
  onMove,
  onRemove,
  buttonRef,
}: CallRowProps) {
  const theme = useTheme();
  // Errors show once a field is left, so a new call isn't marked before anything is typed.
  const [left, setLeft] = React.useState({ name: false, arguments: false });
  const errors = callErrors(call);
  const nameError = showErrors || left.name ? errors.name : undefined;
  const argumentsError =
    showErrors || left.arguments ? errors.arguments : undefined;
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
          onBlur={() => setLeft(prev => ({ ...prev, name: true }))}
          error={Boolean(nameError)}
          helperText={nameError}
          inputProps={{ spellCheck: false }}
        />
        <Tooltip title="Move up">
          <span>
            <IconButton
              ref={node => buttonRef('up', node)}
              aria-label={`Move ${name} up`}
              onClick={() => onMove(index - 1, 'up')}
              disabled={index === 0}
            >
              <ArrowUpwardIcon fontSize="small" />
            </IconButton>
          </span>
        </Tooltip>
        <Tooltip title="Move down">
          <span>
            <IconButton
              ref={node => buttonRef('down', node)}
              aria-label={`Move ${name} down`}
              onClick={() => onMove(index + 1, 'down')}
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
        <Box onBlur={() => setLeft(prev => ({ ...prev, arguments: true }))}>
          <JsonMonacoField
            editorKey={`${idPrefix}-${call.key}`}
            ariaLabel={`Arguments for ${name} (JSON)`}
            height={ARGUMENTS_HEIGHT}
            theme={monacoTheme}
            value={call.argumentsText}
            error={Boolean(argumentsError)}
            describedBy={argumentsError ? argumentsErrorId : undefined}
            onChange={argumentsText => onChange({ ...call, argumentsText })}
            wrapperSx={{
              border: 1,
              borderColor: argumentsError ? 'error.main' : 'divider',
              borderRadius: BORDER_RADIUS.sm,
              overflow: 'hidden',
            }}
          />
          {argumentsError && (
            <Typography id={argumentsErrorId} variant="caption" color="error">
              {argumentsError}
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
  emptyHint,
  showErrors = false,
}: ToolCallListEditorProps) {
  const setCalls = (calls: DraftCall[]) => onChange({ ...list, calls });
  const buttons = React.useRef(new Map<string, HTMLButtonElement>());
  // After a move, keep focus on the moved call's arrow, or on its other arrow when the
  // one pressed is now disabled at the end of the list.
  const pendingFocus = React.useRef<{
    key: string;
    direction: Direction;
  } | null>(null);

  React.useEffect(() => {
    const focus = pendingFocus.current;
    if (!focus) return;
    pendingFocus.current = null;
    const index = list.calls.findIndex(call => call.key === focus.key);
    const atEnd =
      (focus.direction === 'up' && index === 0) ||
      (focus.direction === 'down' && index === list.calls.length - 1);
    const direction = atEnd
      ? focus.direction === 'up'
        ? 'down'
        : 'up'
      : focus.direction;
    buttons.current.get(`${focus.key}-${direction}`)?.focus();
  }, [list.calls]);

  const hasCalls = list.expected && list.calls.length > 0;

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1.5 }}>
      {list.expected && list.calls.length === 0 && (
        <Typography variant="body2" color="text.secondary">
          {emptyHint}
        </Typography>
      )}
      {hasCalls && (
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
              showErrors={showErrors}
              onChange={next =>
                setCalls(list.calls.map(c => (c.key === call.key ? next : c)))
              }
              onMove={(to, direction) => {
                pendingFocus.current = { key: call.key, direction };
                setCalls(moved(list.calls, index, to));
              }}
              onRemove={() => {
                const calls = list.calls.filter(c => c.key !== call.key);
                // Removing the last call leaves no expectation, not "expect none".
                onChange({ ...list, calls, expected: calls.length > 0 });
              }}
              buttonRef={(direction, node) => {
                const id = `${call.key}-${direction}`;
                if (node) buttons.current.set(id, node);
                else buttons.current.delete(id);
              }}
            />
          ))}
        </Box>
      )}
      <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap' }}>
        <Button
          sx={sectionEditButtonSx}
          size="small"
          variant="outlined"
          startIcon={<AddIcon sx={{ fontSize: rem(20) }} />}
          aria-label={`Add a call to ${label}`}
          onClick={() =>
            onChange({
              ...list,
              expected: true,
              calls: [...list.calls, draftCall()],
            })
          }
        >
          Add a call
        </Button>
        {list.expected ? (
          <Button
            sx={sectionEditButtonSx}
            size="small"
            aria-label={`Clear ${label}`}
            onClick={() => onChange({ ...list, expected: false, calls: [] })}
          >
            Clear
          </Button>
        ) : (
          <Button
            sx={sectionEditButtonSx}
            size="small"
            aria-label={`Expect no calls in ${label}`}
            onClick={() => onChange({ ...list, expected: true, calls: [] })}
          >
            Expect no calls
          </Button>
        )}
      </Box>
    </Box>
  );
}
