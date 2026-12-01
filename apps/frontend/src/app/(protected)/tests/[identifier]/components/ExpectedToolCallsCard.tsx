'use client';

import * as React from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { Box, Button, Typography } from '@mui/material';
import AddIcon from '@mui/icons-material/Add';
import RemoveIcon from '@mui/icons-material/Remove';
import EditableSection from '@/components/common/EditableSection';
import { sectionEditButtonSx } from '@/components/common/SectionCardActions';
import { useCan } from '@/components/common/Can';
import { useNotifications } from '@/components/common/NotificationContext';
import ExpectedToolCallsList from '@/components/tests/ExpectedToolCallsList';
import { Capability } from '@/constants/capabilities';
import { testKeys } from '@/constants/query-keys';
import { rem } from '@/styles/theme-constants';
import { isMultiTurnTest } from '@/constants/test-types';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import {
  MAX_EXPECTED_TURNS,
  readExpectedToolCalls,
  readExpectedToolCallsPerTurn,
  withExpectedToolCalls,
} from '@/utils/api-client/interfaces/expected-tool-calls';
import type { TestDetail } from '@/utils/api-client/interfaces/tests';
import ToolCallListEditor from './ToolCallListEditor';
import {
  type DraftList,
  type ExpectedCallsDraft,
  draftIsValid,
  draftList,
  draftSignature,
  listCalls,
  multiTurnDraft,
  singleTurnDraft,
} from './expected-tool-calls-draft';

const TITLE = 'Expected tool calls';
const SUBTITLE =
  'The tools this test expects the endpoint to call, in order. The Tool Call Trajectory rule and the Trajectory Judge compare each run with them.';
const NO_EXPECTATION =
  'No expected tool calls. The Tool Call Trajectory rule skips this test until it has some.';
const NO_TURN_CALLS = 'No calls are set turn by turn.';
const NO_CALLS_HINT = 'The endpoint is expected to call no tools.';
const WHOLE_CONVERSATION = 'The whole conversation';
const WHOLE_CONVERSATION_HINT =
  'Set through the API or SDK. "The conversation" and "The whole run" compare with this list instead of the turns joined.';
const FIX_ERRORS = 'Fix the marked calls before saving.';

interface ExpectedToolCallsCardProps {
  test: TestDetail;
  onUpdate?: () => void;
}

function turnLabel(index: number): string {
  return `Turn ${index + 1}`;
}

/** The turns a multi-turn test may list: its `max_turns` when set, at most the backend's cap. */
function turnLimit(config: unknown): number {
  const maxTurns =
    config && typeof config === 'object'
      ? (config as Record<string, unknown>).max_turns
      : undefined;
  return typeof maxTurns === 'number' && maxTurns > 0
    ? Math.min(maxTurns, MAX_EXPECTED_TURNS)
    : MAX_EXPECTED_TURNS;
}

function SingleTurnView({ draft }: { draft: ExpectedCallsDraft }) {
  return (
    <ExpectedToolCallsList
      calls={listCalls(draft.lists[0])}
      label={TITLE}
      noExpectation={NO_EXPECTATION}
    />
  );
}

interface WholeConversationProps {
  draft: ExpectedCallsDraft;
  isEditing: boolean;
  onRemove: () => void;
}

/** A multi-turn test's list for the whole conversation, which the card can only remove. */
function WholeConversation({
  draft,
  isEditing,
  onRemove,
}: WholeConversationProps) {
  if (draft.wholeConversation === null) return null;
  return (
    <Box role="group" aria-labelledby="expected-whole-conversation">
      <Typography
        id="expected-whole-conversation"
        variant="subtitle2"
        component="p"
      >
        {WHOLE_CONVERSATION}
      </Typography>
      <Typography
        variant="caption"
        color="text.secondary"
        component="p"
        sx={{ mb: 0.5 }}
      >
        {WHOLE_CONVERSATION_HINT}
      </Typography>
      <ExpectedToolCallsList
        calls={draft.wholeConversation}
        label={`${TITLE}, the whole conversation`}
      />
      {isEditing && (
        <Button
          sx={{ ...sectionEditButtonSx, mt: 1 }}
          size="small"
          variant="outlined"
          startIcon={<RemoveIcon sx={{ fontSize: rem(20) }} />}
          onClick={onRemove}
        >
          Remove the whole-conversation list
        </Button>
      )}
    </Box>
  );
}

function MultiTurnView({ draft }: { draft: ExpectedCallsDraft }) {
  if (draft.lists.length === 0) {
    return (
      <Typography variant="body2" color="text.secondary">
        {draft.wholeConversation === null ? NO_EXPECTATION : NO_TURN_CALLS}
      </Typography>
    );
  }
  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
      {draft.lists.map((list, index) => (
        <Box
          key={list.key}
          role="group"
          aria-labelledby={`expected-turn-${list.key}`}
        >
          <Typography
            id={`expected-turn-${list.key}`}
            variant="subtitle2"
            component="p"
            sx={{ mb: 0.5 }}
          >
            {turnLabel(index)}
          </Typography>
          <ExpectedToolCallsList
            calls={listCalls(list)}
            label={`${TITLE}, ${turnLabel(index).toLowerCase()}`}
          />
        </Box>
      ))}
    </Box>
  );
}

interface MultiTurnEditorProps {
  draft: ExpectedCallsDraft;
  setDraft: (next: ExpectedCallsDraft) => void;
  maxTurns: number;
  showErrors: boolean;
}

function MultiTurnEditor({
  draft,
  setDraft,
  maxTurns,
  showErrors,
}: MultiTurnEditorProps) {
  const setLists = (lists: DraftList[]) => setDraft({ ...draft, lists });

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
      {draft.lists.length === 0 && (
        <Typography variant="body2" color="text.secondary">
          {draft.wholeConversation === null ? NO_EXPECTATION : NO_TURN_CALLS}
        </Typography>
      )}
      {draft.lists.map((list, index) => (
        <Box
          key={list.key}
          role="group"
          aria-labelledby={`expected-turn-edit-${list.key}`}
          sx={{ display: 'flex', flexDirection: 'column', gap: 1 }}
        >
          <Typography
            id={`expected-turn-edit-${list.key}`}
            variant="subtitle2"
            component="p"
          >
            {turnLabel(index)}
          </Typography>
          <ToolCallListEditor
            list={list}
            onChange={next =>
              setLists(draft.lists.map(l => (l.key === list.key ? next : l)))
            }
            label={turnLabel(index)}
            idPrefix={`expected-turn-${list.key}`}
            emptyHint={NO_CALLS_HINT}
            showErrors={showErrors}
          />
        </Box>
      ))}
      <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap' }}>
        <Button
          sx={sectionEditButtonSx}
          size="small"
          variant="outlined"
          startIcon={<AddIcon sx={{ fontSize: rem(20) }} />}
          disabled={draft.lists.length >= maxTurns}
          onClick={() => setLists([...draft.lists, draftList([])])}
        >
          Add a turn
        </Button>
        {draft.lists.length > 0 && (
          <Button
            sx={sectionEditButtonSx}
            size="small"
            variant="outlined"
            startIcon={<RemoveIcon sx={{ fontSize: rem(20) }} />}
            onClick={() => setLists(draft.lists.slice(0, -1))}
          >
            Remove the last turn
          </Button>
        )}
      </Box>
    </Box>
  );
}

/**
 * The tool calls a test expects, edited on the test page. A single-turn test has one list;
 * a multi-turn test has one per turn, and any turn can have no expectation.
 */
export default function ExpectedToolCallsCard({
  test,
  onUpdate,
}: ExpectedToolCallsCardProps) {
  const notifications = useNotifications();
  const queryClient = useQueryClient();
  const canEdit = useCan(Capability.Test.UPDATE);
  const [showErrors, setShowErrors] = React.useState(false);
  const isMultiTurn = isMultiTurnTest(test.test_type?.type_value);
  const config = test.test_configuration;

  // Memoised: fresh keys on every render would reset the draft while editing.
  const initialDraft = React.useMemo(
    () =>
      isMultiTurn
        ? multiTurnDraft(
            readExpectedToolCallsPerTurn(config),
            readExpectedToolCalls(config)
          )
        : singleTurnDraft(readExpectedToolCalls(config)),
    [isMultiTurn, config]
  );

  const handleEditingChange = React.useCallback((editing: boolean) => {
    if (!editing) setShowErrors(false);
  }, []);

  const handleSave = async (draft: ExpectedCallsDraft) => {
    if (!draftIsValid(draft)) {
      setShowErrors(true);
      notifications.show(FIX_ERRORS, {
        severity: 'error',
        autoHideDuration: 4000,
      });
      return false;
    }
    const next = isMultiTurn
      ? withExpectedToolCalls(
          draft.wholeConversation === null
            ? withExpectedToolCalls(config, { calls: null })
            : config,
          { perTurn: draft.lists.map(listCalls) }
        )
      : withExpectedToolCalls(config, { calls: listCalls(draft.lists[0]) });
    await new ApiClientFactory()
      .getTestsClient()
      .updateTest(test.id, { test_configuration: next });
    // The copy dialog reads the test through this key; it must not see the old calls.
    await queryClient.invalidateQueries({ queryKey: testKeys.detail(test.id) });
    notifications.show('Expected tool calls updated', {
      severity: 'success',
      autoHideDuration: 4000,
    });
    onUpdate?.();
  };

  return (
    <EditableSection
      editable={canEdit}
      title={TITLE}
      subtitle={SUBTITLE}
      initialValue={initialDraft}
      onSave={handleSave}
      onEditingChange={handleEditingChange}
      isDirty={(draft, initial) =>
        draftSignature(draft) !== draftSignature(initial)
      }
    >
      {({ draft, setDraft, isEditing }) => (
        <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
          {isEditing && !isMultiTurn && (
            <ToolCallListEditor
              list={draft.lists[0]}
              onChange={list => setDraft({ ...draft, lists: [list] })}
              label={TITLE}
              idPrefix="expected-calls"
              emptyHint={NO_CALLS_HINT}
              showErrors={showErrors}
            />
          )}
          {isEditing && isMultiTurn && (
            <MultiTurnEditor
              draft={draft}
              setDraft={next => setDraft(next)}
              maxTurns={turnLimit(config)}
              showErrors={showErrors}
            />
          )}
          {!isEditing &&
            (isMultiTurn ? (
              <MultiTurnView draft={draft} />
            ) : (
              <SingleTurnView draft={draft} />
            ))}
          {isMultiTurn && (
            <WholeConversation
              draft={draft}
              isEditing={isEditing}
              onRemove={() => setDraft({ ...draft, wholeConversation: null })}
            />
          )}
        </Box>
      )}
    </EditableSection>
  );
}
