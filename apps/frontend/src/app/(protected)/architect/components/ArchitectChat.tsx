'use client';

import React, { useRef, useEffect, useCallback } from 'react';
import {
  Box,
  Paper,
  Typography,
  Alert,
  Chip,
  Switch,
  FormControlLabel,
  Tooltip,
} from '@mui/material';
import { useSession } from 'next-auth/react';
import {
  useArchitectChat,
  ArchitectChatMessage,
  ChatAttachments,
} from '@/hooks/useArchitectChat';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import {
  GenerationContent,
  normalizeGenerationContent,
} from '@/constants/generation-content';
import ArchitectMessageBubble from './ArchitectMessageBubble';
import PlanDisplay from './PlanDisplay';
import ArchitectChatInput, {
  ArchitectChatInputHandle,
} from './ArchitectChatInput';
import { useCan } from '@/components/common/Can';
import { Capability } from '@/constants/capabilities';
import { isAuthenticated } from '@/hooks/useIsAuthenticated';
import { useAnnounce } from '@/components/common/LiveAnnouncer';
import { markdownToSpeech } from '@/utils/markdown-to-speech';

interface ArchitectChatProps {
  sessionId: string | null;
  onSessionTitleUpdate?: (sessionId: string, title: string) => void;
  initialMessage?: string | null;
  onInitialMessageSent?: () => void;
  onUserActivity?: () => void;
  /** The project_id the session was created under (from the session object). */
  sessionProjectId?: string | null;
}

interface PlanSpec {
  name?: string;
  description?: string;
  completed?: boolean;
  reuse_status?: string;
  num_tests?: number;
  content?: string;
  test_type?: string;
  requirements?: string[];
  requirement?: string;
  metrics?: string[];
}

/** A planned set's content; plans saved before it existed say test_type. */
function planContent(ts: PlanSpec): GenerationContent {
  if (ts.content) return normalizeGenerationContent(ts.content);
  return ts.test_type?.toLowerCase().startsWith('multi')
    ? GenerationContent.CONVERSATIONS
    : GenerationContent.QUESTIONS;
}

function planDataToMarkdown(data: Record<string, unknown>): string {
  const lines: string[] = [];
  const project = data.project as PlanSpec | undefined;
  if (project?.name) {
    lines.push(`# ${project.name}`, '', project.description || '', '');
  }
  const requirements = (data.requirements || []) as PlanSpec[];
  if (requirements.length) {
    lines.push('## Requirements', '');
    for (const b of requirements) {
      const box = b.completed ? '[x]' : '[ ]';
      const tag =
        b.reuse_status && b.reuse_status !== 'new'
          ? ` *(${b.reuse_status})*`
          : '';
      lines.push(`- ${box} **${b.name}**${tag}`);
      if (b.description) lines.push(`  ${b.description}`);
    }
    lines.push('');
  }
  const testSets = (data.test_sets || []) as PlanSpec[];
  if (testSets.length) {
    lines.push('## Test Sets', '');
    for (const ts of testSets) {
      const box = ts.completed ? '[x]' : '[ ]';
      lines.push(
        `- ${box} **${ts.name}** — ${ts.num_tests ?? 15} tests (${planContent(ts)})`
      );
      if (ts.requirements?.length)
        lines.push(`  Requirements: ${ts.requirements.join(', ')}`);
    }
    lines.push('');
  }
  const metrics = (data.metrics || []) as PlanSpec[];
  if (metrics.length) {
    lines.push('## Metrics', '');
    for (const m of metrics) {
      const box = m.completed ? '[x]' : '[ ]';
      const tag =
        m.reuse_status && m.reuse_status !== 'new'
          ? ` *(${m.reuse_status})*`
          : '';
      lines.push(`- ${box} **${m.name}**${tag}`);
    }
    lines.push('');
  }
  const mappings = data.requirement_metric_mappings as
    | PlanSpec[]
    | Record<string, string[]>
    | undefined;
  if (mappings) {
    lines.push('## Requirement-Metric Mappings', '');
    if (Array.isArray(mappings)) {
      for (const mapping of mappings) {
        const box = mapping.completed ? '[x]' : '[ ]';
        lines.push(
          `- ${box} **${mapping.requirement}** → ${(mapping.metrics || []).join(', ')}`
        );
      }
    } else {
      for (const [beh, mnames] of Object.entries(mappings)) {
        lines.push(`- [ ] **${beh}** → ${mnames.join(', ')}`);
      }
    }
    lines.push('');
  }
  return lines.join('\n');
}

const SUGGESTED_PROMPTS = [
  'I need safety and fairness tests for my LLM application',
  'Help me test for prompt injection vulnerabilities',
  'Create a comprehensive test suite for a RAG pipeline',
];

export default function ArchitectChat({
  sessionId,
  onSessionTitleUpdate: _onSessionTitleUpdate,
  initialMessage,
  onInitialMessageSent,
  onUserActivity,
  sessionProjectId,
}: ArchitectChatProps) {
  const { data: authSession, status } = useSession();
  const canCreate = useCan(Capability.Architect.CREATE);
  const messagesEndRef = useRef<HTMLDivElement>(null);
  const chatInputRef = useRef<ArchitectChatInputHandle>(null);

  const {
    messages,
    isLoading,
    error,
    isConnected,
    streamingState,
    currentMode,
    visiblePlan,
    isAwaitingTask,
    autoApproveAll,
    setAutoApproveAll,
    setCurrentMode,
    setCurrentPlan,
    sendMessage,
    setMessages,
    markAgentWorking,
  } = useArchitectChat({
    sessionId,
    initialUserMessage: initialMessage,
    sessionProjectId,
  });

  // Track sessions that were created with an initial message so we never
  // run loadMessages for them (the async fetch would wipe the messages
  // that sendMessage already added).
  const skipLoadRef = useRef<Set<string>>(new Set());

  if (sessionId && initialMessage) {
    skipLoadRef.current.add(sessionId);
  }

  // Load existing messages when session changes
  useEffect(() => {
    if (!sessionId || !isAuthenticated(status)) return;
    if (skipLoadRef.current.has(sessionId)) return;

    const loadMessages = async () => {
      try {
        const client = new ApiClientFactory().getArchitectClient();
        const session = await client.getSession(sessionId);

        // Restore auto-approve toggle from persisted agent state
        const guardState = (session.agent_state as Record<string, unknown>)
          ?.guard_state as Record<string, unknown> | undefined;
        if (guardState?.auto_approve_all === true) {
          setAutoApproveAll(true);
        }

        // Restore mode and plan from session
        if (session.mode) {
          setCurrentMode(session.mode);
        }
        if (session.plan_data) {
          setCurrentPlan(planDataToMarkdown(session.plan_data));
        }

        if (session.messages?.length) {
          const loaded: ArchitectChatMessage[] = session.messages
            .filter(m => m.role === 'user' || m.role === 'assistant')
            .map(m => {
              const attachments = m.attachments as
                | {
                    files?: Array<{
                      filename: string;
                      content_type: string;
                      size: number;
                    }>;
                    mentions?: Array<{
                      type: string;
                      id: string;
                      display: string;
                    }>;
                  }
                | undefined;
              return {
                id: m.id,
                role: m.role as 'user' | 'assistant',
                content: m.content || '',
                timestamp: new Date(m.created_at || Date.now()),
                files: attachments?.files,
                mentions: attachments?.mentions,
                charts: m.metadata_?.charts,
              };
            });
          setMessages(loaded);

          const lastMsg = loaded[loaded.length - 1];
          if (lastMsg?.role === 'user') {
            markAgentWorking();
          }
        } else {
          setMessages([]);
        }
      } catch (err) {
        console.error('Failed to load messages:', err);
      }
    };

    loadMessages();
  }, [
    sessionId,
    setMessages,
    setAutoApproveAll,
    setCurrentMode,
    setCurrentPlan,
    markAgentWorking,
    status,
  ]);

  // Reads each new reply once it's complete; the bubbles themselves are new
  // elements, which screen readers don't announce. Replies never seen
  // streaming (loaded history) stay quiet.
  const announce = useAnnounce();
  const liveRepliesRef = useRef(new Set<string>());
  const announcedRef = useRef(new Set<string>());
  useEffect(() => {
    for (const m of messages) {
      if (m.role !== 'assistant') continue;
      if (m.isStreaming) liveRepliesRef.current.add(m.id);
      if (!liveRepliesRef.current.has(m.id)) continue;
      const replyDone = !m.isStreaming || !isLoading;
      if (replyDone && m.content.trim() && !announcedRef.current.has(m.id)) {
        announcedRef.current.add(m.id);
        announce(markdownToSpeech(m.content));
      }
      const doneKey = `${m.id}:done`;
      if (m.taskCompleted && !announcedRef.current.has(doneKey)) {
        announcedRef.current.add(doneKey);
        announce('Done.');
      }
    }
  }, [messages, isLoading, announce]);

  // Scroll to bottom on new messages
  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, isLoading, streamingState]);

  // Auto-send initial message when connection is ready. Only mark it sent (and
  // let the parent clear any stashed handoff message) once sendMessage actually
  // hands it to the WebSocket — otherwise a failed send (socket dropped, send()
  // returned false) would be lost with no retry. Leaving the ref unset lets this
  // effect re-run and retry when isConnected/sendMessage change (e.g. reconnect).
  const initialMessageSentRef = useRef<string | null>(null);
  useEffect(() => {
    if (
      initialMessage &&
      isConnected &&
      sessionId &&
      initialMessageSentRef.current !== initialMessage
    ) {
      const sent = sendMessage(initialMessage);
      if (sent) {
        initialMessageSentRef.current = initialMessage;
        onInitialMessageSent?.();
      }
    }
  }, [
    initialMessage,
    isConnected,
    sessionId,
    sendMessage,
    onInitialMessageSent,
  ]);

  const handleSend = useCallback(
    (message: string, attachments?: ChatAttachments) => {
      if (!canCreate) return;
      sendMessage(message, attachments);
      onUserActivity?.();
    },
    [canCreate, sendMessage, onUserActivity]
  );

  const handleSuggestedPrompt = (prompt: string) => {
    if (!canCreate || isLoading) return;
    sendMessage(prompt);
    onUserActivity?.();
  };

  if (!sessionId) {
    return null;
  }

  return (
    <Paper
      elevation={0}
      sx={{
        flex: 1,
        display: 'flex',
        flexDirection: 'column',
        overflow: 'hidden',
        borderRadius: theme => `${theme.shape.sharp}px`,
      }}
    >
      {/* Header with mode badge */}
      <Box
        sx={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          px: 2,
          py: 1,
          borderBottom: 1,
          borderColor: 'divider',
          minHeight: 40,
        }}
      >
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
          <Chip
            label={currentMode}
            size="small"
            color={
              currentMode === 'discovery'
                ? 'info'
                : currentMode === 'planning'
                  ? 'warning'
                  : currentMode === 'creating'
                    ? 'success'
                    : 'default'
            }
            variant="outlined"
          />
        </Box>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
          {!isConnected && (
            <Typography variant="caption" color="warning.main">
              Reconnecting...
            </Typography>
          )}
          <Tooltip title="Skip per-action confirmations — the agent will create entities without asking first">
            <FormControlLabel
              control={
                <Switch
                  size="small"
                  checked={autoApproveAll}
                  onChange={e => setAutoApproveAll(e.target.checked)}
                  disabled={!canCreate}
                />
              }
              label={
                <Typography variant="caption" color="text.secondary">
                  Auto-approve
                </Typography>
              }
              sx={{ mr: 0 }}
            />
          </Tooltip>
        </Box>
      </Box>

      {/* Messages area */}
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
              flexDirection: 'column',
              gap: 3,
            }}
          >
            <Typography variant="body1" color="text.secondary">
              What would you like to test?
            </Typography>
            <Box
              sx={{
                display: 'flex',
                flexWrap: 'wrap',
                gap: 1,
                justifyContent: 'center',
                maxWidth: 600,
              }}
            >
              {SUGGESTED_PROMPTS.map(prompt => (
                <Chip
                  key={prompt}
                  label={prompt}
                  variant="outlined"
                  onClick={() => handleSuggestedPrompt(prompt)}
                  disabled={!canCreate || isLoading}
                  sx={{ cursor: canCreate ? 'pointer' : 'default' }}
                />
              ))}
            </Box>
          </Box>
        ) : (
          <>
            {messages.map((message, index) => {
              const hasContent =
                message.content.trim().length > 0 || message.isStreaming;

              if (
                message.role === 'assistant' &&
                !hasContent &&
                !message.isStreaming
              ) {
                return null;
              }

              const lastMsg = messages[messages.length - 1];
              const pendingConfirmation =
                !isLoading &&
                lastMsg?.role === 'assistant' &&
                !!lastMsg.needsConfirmation &&
                !autoApproveAll;

              let isLastContentAssistant = false;
              if (message.role === 'assistant' && !isLoading) {
                for (let i = messages.length - 1; i >= 0; i--) {
                  const m = messages[i];
                  if (
                    m.role === 'assistant' &&
                    (m.content.trim().length > 0 || m.isStreaming)
                  ) {
                    isLastContentAssistant = i === index;
                    break;
                  }
                }
              }

              const showActions =
                canCreate && isLastContentAssistant && pendingConfirmation;

              const showWaitingSpinner =
                isLastContentAssistant && !showActions && isAwaitingTask;

              // The "Done." marker is stored on the message itself when
              // its long-running task completes, so it persists for the
              // rest of the session — the user can scroll back and still
              // see which step actually finished.
              const showTaskComplete =
                !showWaitingSpinner && !showActions && !!message.taskCompleted;

              return (
                <ArchitectMessageBubble
                  key={message.id}
                  message={message}
                  userName={authSession?.user?.name || undefined}
                  userPicture={authSession?.user?.picture || undefined}
                  showActions={showActions}
                  showWaitingSpinner={showWaitingSpinner}
                  showTaskComplete={showTaskComplete}
                  streamingState={
                    message.isStreaming ? streamingState : undefined
                  }
                  onAccept={() => {
                    sendMessage('Yes, go ahead.', undefined, true);
                    onUserActivity?.();
                  }}
                  onReject={() => chatInputRef.current?.focus()}
                />
              );
            })}

            {/* Scroll anchor */}
            <div ref={messagesEndRef} />
          </>
        )}
      </Box>

      {/* Plan display — uses visiblePlan so a fully-completed plan
          stays hidden once the user has dismissed it by sending a
          new message, until the plan content actually changes. */}
      {visiblePlan && <PlanDisplay plan={visiblePlan} />}

      {/* Error alert */}
      {error && !isLoading && (
        <Alert severity="error" sx={{ mx: 2, mb: 1 }}>
          {error}
        </Alert>
      )}

      {/* Input area -- key by sessionId to remount and auto-focus on session switch */}
      <ArchitectChatInput
        ref={chatInputRef}
        key={sessionId}
        onSend={handleSend}
        disabled={isLoading || !canCreate}
        isLoading={isLoading}
        isConnected={isConnected}
        readOnly={!canCreate}
      />
    </Paper>
  );
}
