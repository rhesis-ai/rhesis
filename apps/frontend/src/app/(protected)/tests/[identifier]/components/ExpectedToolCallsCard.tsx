'use client';

import * as React from 'react';
import { Alert, Box, Button, Typography } from '@mui/material';
import AddIcon from '@mui/icons-material/Add';
import RemoveIcon from '@mui/icons-material/Remove';
import EditableSection from '@/components/common/EditableSection';
import { useCan } from '@/components/common/Can';
import { useNotifications } from '@/components/common/NotificationContext';
import ExpectedToolCallsList from '@/components/tests/ExpectedToolCallsList';
import { Capability } from '@/constants/capabilities';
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
  'The tools this test expects the endpoint to call, in order. The Tool Call Trajectory metric compares each run with them.';
const NO_EXPECTATION =
  'No expected tool calls. The Tool Call Trajectory metric skips this test until it has some.';
const NO_CALLS_HINT =
  'No calls in the list: the endpoint is expected to call no tools.';
const FIX_ERRORS = 'Fix the marked calls before saving.';

interface ExpectedToolCallsCardProps {
  test: TestDetail;
  onUpdate?: () => void;
}

function turnLabel(index: number): string {
  return `Turn ${index + 1}`;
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

function MultiTurnView({ draft }: { draft: ExpectedCallsDraft }) {
  if (draft.lists.length === 0) {
    return (
      <Typography variant="body2" color="text.secondary">
        {NO_EXPECTATION}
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
}

function MultiTurnEditor({ draft, setDraft }: MultiTurnEditorProps) {
  const setList = (key: string, next: DraftList) =>
    setDraft({ lists: draft.lists.map(l => (l.key === key ? next : l)) });

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
      {draft.lists.length === 0 && (
        <Typography variant="body2" color="text.secondary">
          {NO_EXPECTATION}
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
            onChange={next => setList(list.key, next)}
            label={turnLabel(index)}
            idPrefix={`expected-turn-${list.key}`}
            expectLabel={`Expect calls in turn ${index + 1}`}
            emptyHint={NO_CALLS_HINT}
          />
        </Box>
      ))}
      <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap' }}>
        <Button
          size="small"
          variant="outlined"
          startIcon={<AddIcon />}
          disabled={draft.lists.length >= MAX_EXPECTED_TURNS}
          onClick={() => setDraft({ lists: [...draft.lists, draftList([])] })}
        >
          Add a turn
        </Button>
        {draft.lists.length > 0 && (
          <Button
            size="small"
            variant="outlined"
            startIcon={<RemoveIcon />}
            onClick={() => setDraft({ lists: draft.lists.slice(0, -1) })}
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
  const canEdit = useCan(Capability.Test.UPDATE);
  const isMultiTurn = isMultiTurnTest(test.test_type?.type_value);
  const config = test.test_configuration;

  // Memoised: fresh keys on every render would reset the draft while editing.
  const initialDraft = React.useMemo(
    () =>
      isMultiTurn
        ? multiTurnDraft(readExpectedToolCallsPerTurn(config))
        : singleTurnDraft(readExpectedToolCalls(config)),
    [isMultiTurn, config]
  );
  const wholeConversation = isMultiTurn ? readExpectedToolCalls(config) : null;

  const handleSave = async (draft: ExpectedCallsDraft) => {
    if (!draftIsValid(draft)) {
      notifications.show(FIX_ERRORS, {
        severity: 'error',
        autoHideDuration: 4000,
      });
      return false;
    }
    const next = isMultiTurn
      ? withExpectedToolCalls(config, { perTurn: draft.lists.map(listCalls) })
      : withExpectedToolCalls(config, { calls: listCalls(draft.lists[0]) });
    await new ApiClientFactory()
      .getTestsClient()
      .updateTest(test.id, { test_configuration: next });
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
      isDirty={(draft, initial) =>
        draftSignature(draft) !== draftSignature(initial)
      }
    >
      {({ draft, setDraft, isEditing }) => (
        <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
          {wholeConversation && (
            <Alert severity="info">
              This test also lists {wholeConversation.length} calls for the
              whole conversation, set through the API or SDK. Those are what
              &quot;The conversation&quot; and &quot;The whole run&quot; compare
              with; the turns below are compared on &quot;Each turn&quot;.
            </Alert>
          )}
          {isEditing && !isMultiTurn && (
            <ToolCallListEditor
              list={draft.lists[0]}
              onChange={list => setDraft({ lists: [list] })}
              label={TITLE}
              idPrefix="expected-calls"
              expectLabel="Expect tool calls"
              emptyHint={NO_CALLS_HINT}
            />
          )}
          {isEditing && isMultiTurn && (
            <MultiTurnEditor draft={draft} setDraft={next => setDraft(next)} />
          )}
          {!isEditing &&
            (isMultiTurn ? (
              <MultiTurnView draft={draft} />
            ) : (
              <SingleTurnView draft={draft} />
            ))}
        </Box>
      )}
    </EditableSection>
  );
}
