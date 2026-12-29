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
  Tooltip,
  Typography,
} from '@mui/material';
import AddIcon from '@mui/icons-material/Add';
import DeleteOutlineIcon from '@mui/icons-material/DeleteOutline';
import PersonOutlineIcon from '@mui/icons-material/PersonOutline';
import SmartToyOutlinedIcon from '@mui/icons-material/SmartToyOutlined';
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
  addUserMessage,
  addWrittenReply,
  removeMessage,
  setMessage,
  userDrafts,
} from './config-draft';
import { SPEC_COPY } from './strings';

interface MessagesTabProps {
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
}

function Attachments({
  testId,
  editable,
}: {
  testId: string;
  editable: boolean;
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

/** The test's written messages, in order: user messages, and replies written as history. */
export default function MessagesTab({
  testId,
  draft,
  setDraft,
  isEditing,
  editable,
  showErrors,
  historyRefused = false,
  files,
}: MessagesTabProps) {
  const userCount = userDrafts(draft).length;
  let place = -1;

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
      <Typography variant="body2" color="text.secondary">
        {SPEC_COPY.MESSAGES_HINT}
      </Typography>
      {draft.messages.length === 0 && (
        <Typography variant="body2" color="text.secondary">
          {SPEC_COPY.NO_MESSAGES}
        </Typography>
      )}
      {draft.messages.map((item, index) => {
        const user = isUser(item.message);
        if (user) place += 1;
        const next = draft.messages[index + 1];
        const history = user && !!next && !isUser(next.message);
        const label = user ? SPEC_COPY.MESSAGE(place) : SPEC_COPY.WRITTEN_REPLY;
        const takenFiles = new Set(
          draft.messages.flatMap(m =>
            m.key === item.key ? [] : (m.message.files ?? [])
          )
        );
        const blank = !item.message.content.trim();
        return (
          <Box
            key={item.key}
            sx={{
              display: 'flex',
              justifyContent: user ? 'flex-start' : 'flex-end',
            }}
          >
            <Paper
              variant="outlined"
              sx={{
                width: theme => ({
                  xs: '100%',
                  md: `calc(100% - ${theme.spacing(10)})`,
                }),
                p: 2,
                borderRadius: BORDER_RADIUS.sm,
                display: 'flex',
                flexDirection: 'column',
                gap: 1.5,
                bgcolor: user
                  ? 'background.paper'
                  : theme => theme.palette.greyscale.surface1,
                borderStyle: user ? 'solid' : 'dashed',
                ...(user && historyRefused && history
                  ? { bgcolor: 'action.hover' }
                  : {}),
              }}
            >
              <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
                {user ? (
                  <PersonOutlineIcon fontSize="small" color="primary" />
                ) : (
                  <SmartToyOutlinedIcon fontSize="small" color="action" />
                )}
                <Typography variant="subtitle2" component="h3">
                  {label}
                </Typography>
                {history && <GridBadge label={SPEC_COPY.HISTORY} />}
                <Box sx={{ flexGrow: 1 }} />
                {isEditing && (
                  <Tooltip title={SPEC_COPY.REMOVE_MESSAGE}>
                    <IconButton
                      size="small"
                      aria-label={`${SPEC_COPY.REMOVE_MESSAGE}: ${label}`}
                      onClick={() => setDraft(removeMessage(draft, index))}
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
                  minRows={user ? 2 : 1}
                  label={user ? SPEC_COPY.USER_SAYS : SPEC_COPY.WRITTEN_REPLY}
                  required={user}
                  value={item.message.content}
                  onChange={e =>
                    setDraft(
                      setMessage(draft, item.key, {
                        message: { ...item.message, content: e.target.value },
                      })
                    )
                  }
                  error={showErrors && user && blank}
                  helperText={
                    showErrors && user && blank
                      ? SPEC_COPY.USER_SAYS_REQUIRED
                      : undefined
                  }
                />
              ) : (
                <Typography
                  variant="body2"
                  sx={{ whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}
                >
                  {item.message.content}
                </Typography>
              )}
              {user && (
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
              )}
              {history && (historyRefused || isEditing) && (
                <Typography variant="caption" color="text.secondary">
                  {historyRefused
                    ? SPEC_COPY.HISTORY_REFUSED
                    : SPEC_COPY.HISTORY_HINT}
                </Typography>
              )}
              {isEditing && user && !history && (
                <Box>
                  <Button
                    size="small"
                    variant="text"
                    startIcon={<AddIcon />}
                    onClick={() => setDraft(addWrittenReply(draft, index))}
                  >
                    {SPEC_COPY.ADD_WRITTEN_REPLY}
                  </Button>
                </Box>
              )}
            </Paper>
          </Box>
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
            disabled={userCount >= MAX_MESSAGES}
            onClick={() => setDraft(addUserMessage(draft))}
          >
            {SPEC_COPY.ADD_USER_MESSAGE}
          </Button>
        </Box>
      )}
      <Attachments testId={testId} editable={editable} />
    </Box>
  );
}
