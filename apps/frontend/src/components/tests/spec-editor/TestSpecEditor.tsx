'use client';

import * as React from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { useRouter } from 'next/navigation';
import { Alert, Box, Button, Typography } from '@mui/material';
import AddIcon from '@mui/icons-material/Add';
import EditableSection from '@/components/common/EditableSection';
import FileAttachmentList from '@/components/common/FileAttachmentList';
import MultiFileUpload from '@/components/common/MultiFileUpload';
import { useNotifications } from '@/components/common/NotificationContext';
import { sectionEditButtonSx } from '@/components/common/SectionCardActions';
import { testKeys } from '@/constants/query-keys';
import { useFiles } from '@/hooks/useFiles';
import { EntityType } from '@/types/entity-type';
import { rem } from '@/styles/theme-constants';
import { MAX_TURNS } from '@/utils/api-client/interfaces/test-spec';
import { saveTestSpec, specOfTest } from '@/utils/api-client/test-spec-api';
import type { TestDetail } from '@/utils/api-client/interfaces/tests';
import { specProblems } from '@/utils/test-spec';
import ConversationFields from './ConversationFields';
import {
  type SpecDraft,
  callsAreValid,
  draftKey,
  moveTurn,
  removeTurn,
  setGiven,
  specDraft,
  specOfDraft,
  turnDraft,
} from './spec-draft';
import TurnEditor, { turnHeadingId } from './TurnEditor';
import { SPEC_COPY } from './strings';

interface TestSpecEditorProps {
  test: TestDetail;
  /** The caller may update the test. */
  editable: boolean;
  onUpdate?: () => void;
  /** The endpoint picked to run it can't take message history; given turns grey out. */
  historyRefused?: boolean;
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
  return (
    <Box>
      <Typography variant="subtitle1" component="h3">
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

/** A problem as the SDK words it, with turns numbered as the headings number them. */
function readable(problem: string): string {
  return problem.replace(/turns\[(\d+)\]/g, (_m, i: string) =>
    SPEC_COPY.TURN(Number(i))
  );
}

function addTurnId(idPrefix: string): string {
  return `${idPrefix}-add-turn`;
}

/** Focus a turn's heading after its card moved, or the add button when none is left. */
function focusTurn(idPrefix: string, key: string | null) {
  // After the render that moved or removed the card.
  requestAnimationFrame(() =>
    document
      .getElementById(key ? turnHeadingId(idPrefix, key) : addTurnId(idPrefix))
      ?.focus()
  );
}

/**
 * The one test editor: written turns, each with its files, what it expects or the history
 * it was given, and its metrics; then the whole conversation and the simulation switch.
 */
export default function TestSpecEditor({
  test,
  editable,
  onUpdate,
  historyRefused = false,
}: TestSpecEditorProps) {
  const idPrefix = React.useId();
  const router = useRouter();
  const queryClient = useQueryClient();
  const notifications = useNotifications();
  const [showErrors, setShowErrors] = React.useState(false);
  const [problems, setProblems] = React.useState<string[]>([]);
  const { files, isLoading: filesLoading } = useFiles({
    entityId: test.id,
    entityType: EntityType.TEST,
  });
  const spec = specOfTest(test);
  const specKey = JSON.stringify(spec);
  // Keyed on what the spec says, so turn keys stay put between renders.
  const initialDraft = React.useMemo(
    () => specDraft(spec),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- specKey stands for spec
    [specKey]
  );

  const handleEditingChange = React.useCallback((editing: boolean) => {
    if (!editing) {
      setShowErrors(false);
      setProblems([]);
    }
  }, []);

  const handleSave = async (draft: SpecDraft) => {
    const next = specOfDraft(draft);
    // A file deleted from the test leaves no id on a turn.
    if (!filesLoading) {
      const known = new Set(files.map(file => String(file.id)));
      next.turns = next.turns.map(turn => ({
        ...turn,
        files: (turn.files ?? []).filter(id => known.has(id)),
      }));
    }
    const found = specProblems(next);
    if (found.length || !callsAreValid(draft)) {
      setShowErrors(true);
      setProblems(found);
      notifications.show(SPEC_COPY.FIX_ERRORS, {
        severity: 'error',
        autoHideDuration: 4000,
      });
      return false;
    }
    try {
      await saveTestSpec(test.id, next);
    } catch (error) {
      notifications.show(
        error instanceof Error ? error.message : SPEC_COPY.SAVE_FAILED,
        { severity: 'error', autoHideDuration: 6000 }
      );
      return false;
    }
    await queryClient.invalidateQueries({ queryKey: testKeys.detail(test.id) });
    notifications.show(SPEC_COPY.SAVED, {
      severity: 'success',
      autoHideDuration: 4000,
    });
    onUpdate?.();
    router.refresh();
  };

  return (
    <EditableSection
      editable={editable}
      title={SPEC_COPY.TITLE}
      subtitle={SPEC_COPY.SUBTITLE}
      initialValue={initialDraft}
      onSave={handleSave}
      onEditingChange={handleEditingChange}
      isDirty={(draft, initial) => draftKey(draft) !== draftKey(initial)}
    >
      {({ draft, setDraft, isEditing }) => {
        const takenBy = (index: number) =>
          new Set(
            draft.turns.flatMap((t, i) =>
              i === index ? [] : (t.turn.files ?? [])
            )
          );
        return (
          <Box sx={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
            {isEditing && problems.length > 0 && (
              <Alert severity="error">
                <Box component="ul" sx={{ m: 0, pl: 2 }}>
                  {problems.map(problem => (
                    <li key={problem}>{readable(problem)}</li>
                  ))}
                </Box>
              </Alert>
            )}
            {draft.turns.length === 0 && (
              <Typography variant="body2" color="text.secondary">
                {SPEC_COPY.NO_TURNS}
              </Typography>
            )}
            {draft.turns.map((turn, index) => (
              <TurnEditor
                key={turn.key}
                idPrefix={idPrefix}
                draft={turn}
                index={index}
                count={draft.turns.length}
                isEditing={isEditing}
                showErrors={showErrors}
                historyRefused={historyRefused}
                files={files}
                takenFiles={takenBy(index)}
                metrics={draft.metrics}
                onChange={next =>
                  setDraft({
                    ...draft,
                    turns: draft.turns.map(t =>
                      t.key === turn.key ? next : t
                    ),
                  })
                }
                onMetricsChange={metrics => setDraft({ ...draft, metrics })}
                onGivenChange={given => setDraft(setGiven(draft, index, given))}
                onMove={to => {
                  setDraft(moveTurn(draft, index, to));
                  focusTurn(idPrefix, turn.key);
                }}
                onRemove={() => {
                  setDraft(removeTurn(draft, index));
                  const next =
                    draft.turns[index + 1] ?? draft.turns[index - 1] ?? null;
                  focusTurn(idPrefix, next?.key ?? null);
                }}
              />
            ))}
            {isEditing && (
              <Box>
                <Button
                  id={addTurnId(idPrefix)}
                  size="small"
                  variant="outlined"
                  sx={sectionEditButtonSx}
                  startIcon={<AddIcon sx={{ fontSize: rem(20) }} />}
                  disabled={draft.turns.length >= MAX_TURNS}
                  onClick={() =>
                    setDraft({ ...draft, turns: [...draft.turns, turnDraft()] })
                  }
                >
                  {SPEC_COPY.ADD_TURN}
                </Button>
              </Box>
            )}
            <ConversationFields
              draft={draft}
              setDraft={setDraft}
              isEditing={isEditing}
              showErrors={showErrors}
            />
            <Attachments testId={test.id} editable={editable} />
          </Box>
        );
      }}
    </EditableSection>
  );
}
