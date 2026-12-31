'use client';

import * as React from 'react';
import {
  Autocomplete,
  Box,
  Button,
  Chip,
  IconButton,
  Paper,
  TextField,
  ToggleButton,
  ToggleButtonGroup,
  Tooltip,
  Typography,
} from '@mui/material';
import AddIcon from '@mui/icons-material/Add';
import DeleteOutlineIcon from '@mui/icons-material/DeleteOutline';
import FileAttachmentList from '@/components/common/FileAttachmentList';
import GridBadge from '@/components/common/GridBadge';
import MultiFileUpload from '@/components/common/MultiFileUpload';
import PenelopeIcon from '@/components/common/PenelopeIcon';
import { useFiles } from '@/hooks/useFiles';
import { BORDER_RADIUS } from '@/styles/theme-constants';
import { EntityType } from '@/types/entity-type';
import type { FileResponse } from '@/utils/api-client/interfaces/file';
import { MAX_MESSAGES } from '@/utils/api-client/interfaces/test-spec';
import { isUser } from '@/utils/test-spec';
import {
  type ConfigDraft,
  type MessageDraft,
  addTurn,
  removeTurn,
  setMessage,
  toggleHistory,
  userDrafts,
} from './config-draft';
import { SPEC_COPY } from './strings';

interface ConversationTabProps {
  testId: string;
  draft: ConfigDraft;
  setDraft: (next: ConfigDraft) => void;
  isEditing: boolean;
  /** The caller may update the test, so may upload and remove its files. */
  editable: boolean;
  showErrors: boolean;
  /** The endpoint picked to run it can't take message history. */
  historyRefused?: boolean;
  files: FileResponse[];
  /** The turn whose expected response takes the keyboard when the tab opens. */
  focusResponse: React.RefObject<string | null>;
}

function Attachments({
  testId,
  editable,
  simulates,
}: {
  testId: string;
  editable: boolean;
  simulates: boolean;
}) {
  const [uploading, setUploading] = React.useState(false);
  const { files, isLoading, totalSizeBytes, uploadFiles, deleteFile } =
    useFiles({ entityId: testId, entityType: EntityType.TEST });
  if (!editable && !isLoading && files.length === 0) return null;
  return (
    <Box>
      <Typography variant="subtitle2" component="h3">
        {SPEC_COPY.ATTACHMENTS}
      </Typography>
      <Typography variant="caption" color="text.secondary" component="p">
        {SPEC_COPY.ATTACHMENTS_HINT}
        {simulates && ` ${SPEC_COPY.ATTACHMENTS_PENELOPE}`}
      </Typography>
      <FileAttachmentList
        files={files}
        isLoading={isLoading}
        onDelete={editable ? deleteFile : undefined}
      />
      {editable && (
        <MultiFileUpload
          selectedFiles={[]}
          onFilesSelect={async selected => {
            setUploading(true);
            try {
              await uploadFiles(selected);
            } finally {
              setUploading(false);
            }
          }}
          onFileRemove={() => undefined}
          existingFilesSize={totalSizeBytes}
          disabled={uploading}
        />
      )}
    </Box>
  );
}

function MessageFiles({
  item,
  label,
  files,
  takenFiles,
  isEditing,
  onChange,
}: {
  item: MessageDraft;
  label: string;
  files: FileResponse[];
  takenFiles: Set<string>;
  isEditing: boolean;
  onChange: (fileIds: string[]) => void;
}) {
  const chosen = new Set(item.message.files ?? []);
  const value = files.filter(file => chosen.has(file.id));
  if (!isEditing) {
    return value.length ? (
      <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap' }}>
        {value.map(file => (
          <GridBadge key={file.id} size="detail" label={file.filename} />
        ))}
      </Box>
    ) : null;
  }
  if (!files.length) return null;
  return (
    <Autocomplete
      multiple
      size="small"
      options={files.filter(file => !takenFiles.has(file.id))}
      value={value}
      getOptionLabel={file => file.filename}
      isOptionEqualToValue={(a, b) => a.id === b.id}
      onChange={(_e, next) => onChange(next.map(file => file.id))}
      renderTags={(selected, getTagProps) =>
        selected.map((file, index) => {
          const { key, ...tagProps } = getTagProps({ index });
          return (
            <Chip key={key} size="small" label={file.filename} {...tagProps} />
          );
        })
      }
      renderInput={params => <TextField {...params} label={label} />}
    />
  );
}

/** One piece of a turn to read: its label, and the text under it. */
function TurnText({ label, text }: { label: string; text: string }) {
  return (
    <Box>
      <Typography variant="caption" color="text.secondary" component="p">
        {label}
      </Typography>
      <Typography
        variant="body2"
        color={text.trim() ? undefined : 'text.secondary'}
        sx={{ whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}
      >
        {text.trim() ? text : SPEC_COPY.NO_EXPECTED_RESPONSE}
      </Typography>
    </Box>
  );
}

/** Who answers a turn: the endpoint when the test runs, or the test itself. */
const REPLY_BY = { ENDPOINT: 'endpoint', TEST: 'test' } as const;

/** The test's scripted turns: what the user says, and what a good reply is or the reply was. */
export default function ConversationTab({
  testId,
  draft,
  setDraft,
  isEditing,
  editable,
  showErrors,
  historyRefused = false,
  files,
  focusResponse,
}: ConversationTabProps) {
  const turns = userDrafts(draft);
  const focusIfAsked = (key: string) => (element: HTMLElement | null) => {
    if (!element || focusResponse.current !== key) return;
    focusResponse.current = null;
    element.focus();
  };

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
      <Typography variant="body2" color="text.secondary">
        {SPEC_COPY.CONVERSATION_HINT}
      </Typography>
      {turns.length === 0 && (
        <Typography variant="body2" color="text.secondary">
          {SPEC_COPY.NO_TURNS}
        </Typography>
      )}
      {turns.map((item, place) => {
        const index = draft.messages.indexOf(item);
        const next = draft.messages[index + 1];
        const reply = next && !isUser(next.message) ? next : null;
        const label = SPEC_COPY.TURN(place);
        // The last turn is sent, unless Penelope carries on after it.
        const staysChoice = draft.simulate || place < turns.length - 1;
        const canToggle = !!reply || staysChoice;
        const takenFiles = new Set(
          draft.messages.flatMap(m =>
            m.key === item.key ? [] : (m.message.files ?? [])
          )
        );
        const missing = showErrors && !item.message.content.trim();
        const setContent = (of: MessageDraft, content: string) =>
          setDraft(
            setMessage(draft, of.key, { message: { ...of.message, content } })
          );
        return (
          <Paper
            key={item.key}
            variant="outlined"
            sx={{
              p: 2,
              borderRadius: BORDER_RADIUS.sm,
              display: 'flex',
              flexDirection: 'column',
              gap: 2,
              ...(reply
                ? {
                    borderStyle: 'dashed',
                    bgcolor: historyRefused
                      ? 'action.hover'
                      : theme => theme.palette.greyscale.surface1,
                  }
                : {}),
            }}
          >
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
              <Typography
                id={`${item.key}-turn`}
                variant="subtitle2"
                component="h3"
              >
                {label}
              </Typography>
              {reply && <GridBadge label={SPEC_COPY.HISTORY} />}
              <Box sx={{ flexGrow: 1 }} />
              {isEditing && (
                <Tooltip title={SPEC_COPY.REMOVE_TURN}>
                  <IconButton
                    size="small"
                    aria-label={`${SPEC_COPY.REMOVE_TURN}: ${label}`}
                    onClick={() => setDraft(removeTurn(draft, index))}
                  >
                    <DeleteOutlineIcon fontSize="small" />
                  </IconButton>
                </Tooltip>
              )}
            </Box>
            {isEditing ? (
              <TextField
                fullWidth
                multiline
                minRows={2}
                label={SPEC_COPY.USER_SAYS}
                required
                value={item.message.content}
                onChange={e => setContent(item, e.target.value)}
                error={missing}
                helperText={missing ? SPEC_COPY.USER_SAYS_REQUIRED : undefined}
              />
            ) : (
              <TurnText
                label={SPEC_COPY.USER_SAYS}
                text={item.message.content}
              />
            )}
            <MessageFiles
              item={item}
              label={`${SPEC_COPY.FILES}, ${label}`}
              files={files}
              takenFiles={takenFiles}
              isEditing={isEditing}
              onChange={fileIds =>
                setDraft(
                  setMessage(draft, item.key, {
                    message: { ...item.message, files: fileIds },
                  })
                )
              }
            />
            {isEditing && canToggle && (
              <Box>
                <Typography
                  id={`${item.key}-replies`}
                  variant="caption"
                  color="text.secondary"
                  component="p"
                  sx={{ mb: 0.5 }}
                >
                  {SPEC_COPY.REPLY}
                </Typography>
                <ToggleButtonGroup
                  exclusive
                  size="small"
                  aria-labelledby={`${item.key}-replies ${item.key}-turn`}
                  value={reply ? REPLY_BY.TEST : REPLY_BY.ENDPOINT}
                  onChange={(_e, by: unknown) => {
                    if (!by) return;
                    // The choice goes away on the last turn, so the keyboard moves on.
                    if (!staysChoice) focusResponse.current = item.key;
                    setDraft(toggleHistory(draft, index));
                  }}
                >
                  <ToggleButton value={REPLY_BY.ENDPOINT}>
                    {SPEC_COPY.ENDPOINT_REPLIES}
                  </ToggleButton>
                  <ToggleButton value={REPLY_BY.TEST}>
                    {SPEC_COPY.YOU_REPLY}
                  </ToggleButton>
                </ToggleButtonGroup>
              </Box>
            )}
            {!isEditing ? (
              <TurnText
                label={reply ? SPEC_COPY.REPLY : SPEC_COPY.EXPECTED_RESPONSE}
                text={reply ? reply.message.content : item.response}
              />
            ) : reply ? (
              <TextField
                fullWidth
                multiline
                label={SPEC_COPY.REPLY}
                value={reply.message.content}
                onChange={e => setContent(reply, e.target.value)}
                helperText={historyRefused ? undefined : SPEC_COPY.HISTORY_HINT}
              />
            ) : (
              <TextField
                fullWidth
                multiline
                label={SPEC_COPY.EXPECTED_RESPONSE}
                value={item.response}
                inputRef={focusIfAsked(item.key)}
                onChange={e =>
                  setDraft(
                    setMessage(draft, item.key, { response: e.target.value })
                  )
                }
                helperText={SPEC_COPY.EXPECTED_RESPONSE_HINT}
              />
            )}
            {reply && historyRefused && (
              <Typography variant="caption" color="text.secondary">
                {SPEC_COPY.HISTORY_REFUSED}
              </Typography>
            )}
          </Paper>
        );
      })}
      {draft.simulate && (
        <Typography
          variant="body2"
          color="text.secondary"
          sx={{ display: 'flex', alignItems: 'center', gap: 1 }}
        >
          <PenelopeIcon size={2} decorative />
          {SPEC_COPY.THEN_PENELOPE}
        </Typography>
      )}
      {isEditing && (
        <Box>
          <Button
            size="small"
            variant="outlined"
            startIcon={<AddIcon />}
            disabled={turns.length >= MAX_MESSAGES}
            onClick={() => setDraft(addTurn(draft))}
          >
            {SPEC_COPY.ADD_TURN}
          </Button>
        </Box>
      )}
      <Attachments
        testId={testId}
        editable={editable}
        simulates={draft.simulate}
      />
    </Box>
  );
}
