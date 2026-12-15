'use client';

import React, { useState, useRef, useEffect, useCallback } from 'react';
import {
  Box,
  Collapse,
  Paper,
  TextField,
  IconButton,
  Typography,
  Alert,
  CircularProgress,
  Snackbar,
  Chip,
  InputAdornment,
} from '@mui/material';
import { useTheme } from '@mui/material/styles';
import SendIcon from '@mui/icons-material/Send';
import RefreshIcon from '@mui/icons-material/Refresh';
import CloseIcon from '@mui/icons-material/Close';
import AddIcon from '@mui/icons-material/Add';
import AttachFileIcon from '@mui/icons-material/AttachFile';
import ScienceOutlinedIcon from '@mui/icons-material/ScienceOutlined';
import DataObjectIcon from '@mui/icons-material/DataObject';
import Tooltip from '@mui/material/Tooltip';
import { useSession } from 'next-auth/react';
import { usePlaygroundChat } from '@/hooks/usePlaygroundChat';
import JsonMonacoField from '@/app/(protected)/endpoints/[identifier]/components/JsonMonacoField';
import { playgroundPanelSx } from './playgroundPanelSx';
import { BORDER_RADIUS } from '@/styles/theme-constants';
import {
  formatEnvironment,
  getEnvironmentColor,
} from '@/utils/endpoint-options';
import { FileAttachment } from '@/utils/websocket';
import MessageBubble, { MessageBubbleSkeleton } from './MessageBubble';
import TraceDrawer from '@/app/(protected)/traces/components/TraceDrawer';
import CreateTestFromConversationDrawer from '@/components/tests/CreateTestFromConversationDrawer';
import { ConversationMessage } from '@/utils/api-client/interfaces/tests';
import { stringifyMessageContent } from '@/utils/message-content';
import { TEST_TYPES, type TestTypeValue } from '@/constants/test-types';
import { isAuthenticated } from '@/hooks/useIsAuthenticated';
import { isImeComposing } from '@/utils/keyboard';

interface PlaygroundChatProps {
  /** The endpoint ID to chat with */
  endpointId: string;
  /** The project ID for trace viewing */
  projectId: string;
  /** Display name of the endpoint */
  endpointName: string;
  /** Display name of the project */
  projectName: string;
  /** Endpoint environment label */
  environment: string;
  /** Optional label shown in the header bar (e.g. "Chat 1") */
  label?: string;
  /** Callback when the close button in the header is clicked */
  onClose?: () => void;
  /** Callback to add a split pane (renders a "+" button in the top-right) */
  onSplit?: () => void;
}

/**
 * PlaygroundChat Component
 *
 * The main chat interface for the playground.
 * Handles message input, display, and trace viewing.
 */
export default function PlaygroundChat({
  endpointId,
  projectId,
  endpointName,
  projectName,
  environment,
  label,
  onClose,
  onSplit,
}: PlaygroundChatProps) {
  const { status } = useSession();
  const theme = useTheme();
  const monacoTheme = theme.palette.mode === 'dark' ? 'vs-dark' : 'vs';
  const messagesEndRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const storageKey = `playground-test-params-${endpointId}`;

  const [testParamsOpen, setTestParamsOpen] = useState(() => {
    try {
      return !!localStorage.getItem(storageKey);
    } catch {
      return false;
    }
  });
  const [testParamsJson, setTestParamsJson] = useState(() => {
    try {
      return localStorage.getItem(storageKey) ?? '';
    } catch {
      return '';
    }
  });
  const [testParamsParsed, setTestParamsParsed] = useState<Record<
    string,
    unknown
  > | null>(() => {
    try {
      const saved = localStorage.getItem(storageKey);
      if (!saved) return null;
      const parsed: unknown = JSON.parse(saved);
      if (
        typeof parsed === 'object' &&
        parsed !== null &&
        !Array.isArray(parsed)
      ) {
        return parsed as Record<string, unknown>;
      }
    } catch {
      /* ignore */
    }
    return null;
  });

  const {
    messages,
    isLoading,
    error,
    isConnected,
    sendMessage,
    clearMessages,
  } = usePlaygroundChat({ endpointId, testParameters: testParamsParsed });

  const [inputValue, setInputValue] = useState('');
  const [stagedFiles, setStagedFiles] = useState<File[]>([]);
  const [traceDrawerOpen, setTraceDrawerOpen] = useState(false);
  const [selectedTraceId, setSelectedTraceId] = useState<string | null>(null);
  const [snackbar, setSnackbar] = useState<{
    open: boolean;
    message: string;
    severity: 'success' | 'error';
  }>({ open: false, message: '', severity: 'success' });

  // Test creation drawer state
  const [testDrawerOpen, setTestDrawerOpen] = useState(false);
  const [testDrawerType, setTestDrawerType] = useState<TestTypeValue>(
    TEST_TYPES.MULTI_TURN
  );
  const [testDrawerMessages, setTestDrawerMessages] = useState<
    ConversationMessage[]
  >([]);

  // Restore test parameters when switching endpoints
  useEffect(() => {
    try {
      const saved = localStorage.getItem(storageKey);
      setTestParamsJson(saved ?? '');
      if (saved) {
        const parsed: unknown = JSON.parse(saved);
        if (
          typeof parsed === 'object' &&
          parsed !== null &&
          !Array.isArray(parsed)
        ) {
          setTestParamsParsed(parsed as Record<string, unknown>);
          setTestParamsOpen(true);
          return;
        }
      }
    } catch {
      /* ignore */
    }
    setTestParamsParsed(null);
    setTestParamsOpen(false);
  }, [storageKey]);

  const handleTestParamsChange = useCallback(
    (value: string) => {
      setTestParamsJson(value);
      if (!value.trim()) {
        setTestParamsParsed(null);
        try {
          localStorage.removeItem(storageKey);
        } catch {
          /* ignore */
        }
        return;
      }
      try {
        const parsed: unknown = JSON.parse(value);
        if (
          typeof parsed === 'object' &&
          parsed !== null &&
          !Array.isArray(parsed)
        ) {
          setTestParamsParsed(parsed as Record<string, unknown>);
          try {
            localStorage.setItem(storageKey, value);
          } catch {
            /* ignore */
          }
        } else {
          setTestParamsParsed(null);
          try {
            localStorage.removeItem(storageKey);
          } catch {
            /* ignore */
          }
        }
      } catch {
        setTestParamsParsed(null);
      }
    },
    [storageKey]
  );

  // Scroll to bottom when new messages arrive
  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, isLoading]);

  // Focus input on mount and when response arrives (isLoading becomes false)
  useEffect(() => {
    if (!isLoading) {
      inputRef.current?.focus();
    }
  }, [isLoading]);

  // Clear staged files when endpoint changes
  useEffect(() => {
    setStagedFiles([]);
  }, [endpointId]);

  const convertFilesToAttachments = async (
    files: File[]
  ): Promise<FileAttachment[]> => {
    return Promise.all(
      files.map(
        file =>
          new Promise<FileAttachment>((resolve, reject) => {
            const reader = new FileReader();
            reader.onload = () => {
              const dataUrl = reader.result as string;
              // data:image/png;base64,XXXX -> extract base64 part
              const base64 = dataUrl.split(',')[1];
              resolve({
                filename: file.name,
                content_type: file.type || 'application/octet-stream',
                data: base64,
              });
            };
            reader.onerror = reject;
            reader.readAsDataURL(file);
          })
      )
    );
  };

  const handleSend = async () => {
    if (inputValue.trim() && !isLoading) {
      let fileAttachments: FileAttachment[] | undefined;
      if (stagedFiles.length > 0) {
        fileAttachments = await convertFilesToAttachments(stagedFiles);
      }
      sendMessage(inputValue, fileAttachments);
      setInputValue('');
      setStagedFiles([]);
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Enter' && !e.shiftKey && !isImeComposing(e)) {
      e.preventDefault();
      handleSend();
    }
  };

  const handleFileSelect = (e: React.ChangeEvent<HTMLInputElement>) => {
    const selectedFiles = e.target.files;
    if (selectedFiles) {
      setStagedFiles(prev => [...prev, ...Array.from(selectedFiles)]);
    }
    // Reset so the same file can be selected again
    e.target.value = '';
  };

  const handleRemoveStagedFile = (index: number) => {
    setStagedFiles(prev => prev.filter((_, i) => i !== index));
  };

  const handleViewTrace = (traceId: string) => {
    setSelectedTraceId(traceId);
    setTraceDrawerOpen(true);
  };

  const handleCloseTraceDrawer = () => {
    setTraceDrawerOpen(false);
    setSelectedTraceId(null);
  };

  const handleCreateMultiTurnTest = useCallback(() => {
    if (messages.length < 2) return;

    const conversationMessages = messages
      .filter(msg => !msg.isError)
      .map(msg => ({
        role: msg.role,
        content: stringifyMessageContent(msg.content),
      }));

    setTestDrawerMessages(conversationMessages);
    setTestDrawerType(TEST_TYPES.MULTI_TURN);
    setTestDrawerOpen(true);
  }, [messages]);

  const handleCreateSingleTurnTest = useCallback(
    (messageId: string) => {
      const messageIndex = messages.findIndex(m => m.id === messageId);
      if (messageIndex === -1) return;

      const userMessage = messages[messageIndex];
      const conversationMessages: ConversationMessage[] = [
        {
          role: userMessage.role,
          content: stringifyMessageContent(userMessage.content),
        },
      ];

      // Include the next assistant message if available
      const nextMessage = messages[messageIndex + 1];
      if (
        nextMessage &&
        nextMessage.role === 'assistant' &&
        !nextMessage.isError
      ) {
        conversationMessages.push({
          role: nextMessage.role,
          content: stringifyMessageContent(nextMessage.content),
        });
      }

      setTestDrawerMessages(conversationMessages);
      setTestDrawerType(TEST_TYPES.SINGLE_TURN);
      setTestDrawerOpen(true);
    },
    [messages]
  );

  const handleTestCreated = useCallback(() => {
    setSnackbar({
      open: true,
      message: 'Test created successfully',
      severity: 'success',
    });
  }, []);

  return (
    <>
      <Paper
        elevation={0}
        sx={{
          ...playgroundPanelSx,
          flex: 1,
          display: 'flex',
          flexDirection: 'column',
        }}
      >
        {/* Pane Header */}
        <Box
          sx={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            px: 1.5,
            minHeight: theme => theme.spacing(4),
            bgcolor: theme => theme.palette.greyscale.surface1,
            borderBottom: 1,
            borderColor: theme => theme.palette.greyscale.border,
          }}
        >
          <Box
            sx={{
              display: 'flex',
              alignItems: 'center',
              gap: 1,
              minWidth: 0,
              flex: 1,
            }}
          >
            {label && (
              <Typography
                variant="captionBold"
                sx={{
                  color: theme => theme.palette.greyscale.label,
                  flexShrink: 0,
                }}
              >
                {label}
              </Typography>
            )}
            {label && (
              <Typography
                variant="captionBold"
                sx={{ color: theme => theme.palette.greyscale.border }}
              >
                ·
              </Typography>
            )}
            <Box
              sx={{
                display: 'flex',
                alignItems: 'center',
                gap: 1,
                minWidth: 0,
              }}
            >
              <Typography
                variant="captionBold"
                noWrap
                sx={{ color: theme => theme.palette.greyscale.body }}
              >
                {`${projectName} › ${endpointName}`}
              </Typography>
              <Typography
                component="span"
                variant="caption"
                sx={{
                  flexShrink: 0,
                  px: 1,
                  py: 0.25,
                  borderRadius: BORDER_RADIUS.pill,
                  bgcolor: theme => theme.palette.greyscale.surface2,
                  color: getEnvironmentColor(environment),
                  fontWeight: 600,
                }}
              >
                {formatEnvironment(environment)}
              </Typography>
            </Box>
          </Box>
          <Box sx={{ display: 'flex', alignItems: 'center' }}>
            {/* Test Parameters Toggle */}
            <Tooltip title="Test parameters">
              <IconButton
                size="small"
                onClick={() => setTestParamsOpen(prev => !prev)}
                sx={{
                  color: theme =>
                    testParamsParsed
                      ? theme.palette.primary.main
                      : theme.palette.greyscale.label,
                  p: 0.25,
                }}
              >
                <DataObjectIcon fontSize="small" />
              </IconButton>
            </Tooltip>
            {/* Create Multi-Turn Test Button */}
            <Tooltip
              title={
                messages.length < 2
                  ? 'Start a conversation to create a test'
                  : 'Create multi-turn test from conversation'
              }
            >
              <span>
                <IconButton
                  aria-label="Create multi-turn test from conversation"
                  size="small"
                  onClick={handleCreateMultiTurnTest}
                  disabled={messages.length < 2 || isLoading}
                  sx={{
                    color: theme => theme.palette.greyscale.label,
                    p: 0.25,
                  }}
                >
                  <ScienceOutlinedIcon fontSize="small" />
                </IconButton>
              </span>
            </Tooltip>
            {onClose && (
              <IconButton
                aria-label="Close"
                size="small"
                onClick={onClose}
                sx={{ color: theme => theme.palette.greyscale.label, p: 0.25 }}
              >
                <CloseIcon fontSize="inherit" />
              </IconButton>
            )}
            {onSplit && (
              <Tooltip title="Add chat pane">
                <IconButton
                  size="small"
                  onClick={onSplit}
                  sx={{
                    color: theme => theme.palette.greyscale.label,
                    p: 0.25,
                  }}
                >
                  <AddIcon fontSize="small" />
                </IconButton>
              </Tooltip>
            )}
          </Box>
        </Box>

        {/* Test Parameters Panel */}
        <Collapse in={testParamsOpen}>
          <Box
            sx={{
              px: 2,
              py: 1.5,
              borderBottom: 1,
              borderColor: theme => theme.palette.greyscale.border,
              bgcolor: theme => theme.palette.greyscale.surface1,
            }}
          >
            <Typography
              variant="caption"
              sx={{
                display: 'block',
                mb: 0.5,
                color: 'text.secondary',
              }}
            >
              Sent with every message. Use {'{{ test_parameters.<key> }}'} in
              the endpoint&apos;s request mapping.
            </Typography>
            <JsonMonacoField
              editorKey={`playground-test-params-${endpointId}`}
              ariaLabel="Test parameters (JSON)"
              height="120px"
              theme={monacoTheme}
              value={testParamsJson}
              onChange={handleTestParamsChange}
            />
          </Box>
        </Collapse>

        {/* Messages Area */}
        <Box
          sx={{
            flex: 1,
            overflow: 'auto',
            p: 3,
            bgcolor: 'background.default',
          }}
        >
          {messages.length === 0 && !isLoading ? (
            <Box
              sx={{
                height: '100%',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
              }}
            >
              <Typography
                variant="body2"
                sx={{ color: theme => theme.palette.greyscale.subtitle }}
              >
                Send a message to start the conversation
              </Typography>
            </Box>
          ) : (
            <>
              {messages.map(message => (
                <MessageBubble
                  key={message.id}
                  message={message}
                  onViewTrace={handleViewTrace}
                  onCreateSingleTurnTest={handleCreateSingleTurnTest}
                />
              ))}

              {/* Loading indicator */}
              {isLoading && <MessageBubbleSkeleton />}

              {/* Scroll anchor */}
              <div ref={messagesEndRef} />
            </>
          )}
        </Box>

        {/* Error Alert */}
        {error && !isLoading && (
          <Alert severity="error" sx={{ mx: 2, mb: 1 }}>
            {error}
          </Alert>
        )}

        {/* Connection Warning */}
        {!isConnected && (
          <Alert severity="warning" sx={{ mx: 2, mb: 1 }}>
            WebSocket disconnected. Attempting to reconnect...
          </Alert>
        )}

        {/* Input Area */}
        <Box
          sx={{
            p: 2,
            borderTop: 1,
            borderColor: theme => theme.palette.greyscale.border,
            bgcolor: 'background.paper',
          }}
        >
          {/* Staged Files */}
          {stagedFiles.length > 0 && (
            <Box
              sx={{
                display: 'flex',
                flexWrap: 'wrap',
                gap: 0.5,
                mb: 1,
              }}
            >
              {stagedFiles.map((file, idx) => (
                <Chip
                  key={`${file.name}-${file.size}-${file.lastModified}`}
                  icon={<AttachFileIcon />}
                  label={file.name}
                  size="small"
                  onDelete={() => handleRemoveStagedFile(idx)}
                  variant="outlined"
                />
              ))}
            </Box>
          )}

          {/* Hidden file input */}
          <input
            ref={fileInputRef}
            type="file"
            multiple
            accept="image/jpeg,image/png,image/gif,image/webp,application/pdf,application/json,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,application/vnd.ms-excel,text/csv"
            style={{ display: 'none' }}
            onChange={handleFileSelect}
          />

          <Box sx={{ display: 'flex', gap: 1, alignItems: 'flex-end' }}>
            {/* Reset Conversation Button */}
            {messages.length > 0 && (
              <Tooltip title="Reset conversation">
                <IconButton
                  onClick={clearMessages}
                  disabled={isLoading}
                  sx={{
                    width: theme => theme.spacing(5.5),
                    height: theme => theme.spacing(5.5),
                    color: 'text.secondary',
                    '&:hover': {
                      color: 'error.main',
                    },
                  }}
                >
                  <RefreshIcon />
                </IconButton>
              </Tooltip>
            )}

            {/* Input Field */}
            <TextField
              inputRef={inputRef}
              fullWidth
              multiline
              maxRows={4}
              placeholder={
                isConnected
                  ? 'Type your message...'
                  : 'Waiting for connection...'
              }
              value={inputValue}
              onChange={e => setInputValue(e.target.value)}
              onKeyDown={handleKeyDown}
              disabled={!isConnected || isLoading}
              size="small"
              slotProps={{
                input: {
                  startAdornment: (
                    <InputAdornment
                      position="start"
                      sx={{ alignSelf: 'flex-end' }}
                    >
                      <Tooltip title="Attach file">
                        <IconButton
                          size="small"
                          onClick={() => fileInputRef.current?.click()}
                          disabled={!isConnected || isLoading}
                          sx={{ color: 'text.secondary' }}
                        >
                          <AttachFileIcon fontSize="small" />
                        </IconButton>
                      </Tooltip>
                    </InputAdornment>
                  ),
                },
              }}
            />

            {/* Send Button */}
            <IconButton
              aria-label="Send message"
              color="primary"
              onClick={handleSend}
              disabled={!inputValue.trim() || !isConnected || isLoading}
              sx={{
                width: theme => theme.spacing(5),
                height: theme => theme.spacing(5),
                bgcolor: 'primary.main',
                color: 'primary.contrastText',
                '&:hover': {
                  bgcolor: 'primary.dark',
                },
                '&:disabled': {
                  bgcolor: 'action.disabledBackground',
                  color: 'action.disabled',
                },
              }}
            >
              {isLoading ? (
                <CircularProgress size={20} color="inherit" />
              ) : (
                <SendIcon />
              )}
            </IconButton>
          </Box>
        </Box>
      </Paper>

      {/* Trace Drawer */}
      {isAuthenticated(status) && (
        <TraceDrawer
          open={traceDrawerOpen}
          onClose={handleCloseTraceDrawer}
          traceId={selectedTraceId}
          projectId={projectId}
        />
      )}

      {/* Create Test from Conversation Drawer */}
      {isAuthenticated(status) && (
        <CreateTestFromConversationDrawer
          open={testDrawerOpen}
          onClose={() => setTestDrawerOpen(false)}
          messages={testDrawerMessages}
          testType={testDrawerType}
          endpointId={endpointId}
          onSuccess={handleTestCreated}
        />
      )}

      {/* Snackbar for test creation feedback */}
      <Snackbar
        open={snackbar.open}
        autoHideDuration={4000}
        onClose={() => setSnackbar(prev => ({ ...prev, open: false }))}
        anchorOrigin={{ vertical: 'bottom', horizontal: 'center' }}
      >
        <Alert
          onClose={() => setSnackbar(prev => ({ ...prev, open: false }))}
          severity={snackbar.severity}
          variant="filled"
          sx={{ width: '100%' }}
        >
          {snackbar.message}
        </Alert>
      </Snackbar>
    </>
  );
}
