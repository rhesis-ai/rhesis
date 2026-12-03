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
  specDraft,
  specOfDraft,
  turnDraft,
} from './spec-draft';
import TurnEditor from './TurnEditor';
import { SPEC_COPY } from './strings';

interface TestSpecEditorProps {
  test: TestDetail;
  /** The caller may update the test. */
  editable: boolean;
  onUpdate?: () => void;
}

function Attachments({ testId }: { testId: string }) {
  const [uploading, setUploading] = React.useState(false);
  const { files, isLoading, totalSizeBytes, uploadFiles, deleteFile } =
    useFiles({ entityId: testId, entityType: 'Test' });
  return (
    <Box>
      <Typography variant="subtitle1" component="h3">
        Attachments
      </Typography>
      <Typography variant="caption" color="text.secondary" component="p">
        Images, PDFs or audio files of this test. Pick which turn sends each
        one; {SPEC_COPY.FILES_FOR_SIMULATION.toLowerCase()}
      </Typography>
      <FileAttachmentList
        files={files}
        isLoading={isLoading}
        onDelete={deleteFile}
      />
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
    </Box>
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
}: TestSpecEditorProps) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const notifications = useNotifications();
  const [showErrors, setShowErrors] = React.useState(false);
  const [problems, setProblems] = React.useState<string[]>([]);
  const { files } = useFiles({ entityId: test.id, entityType: 'Test' });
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
                    <li key={problem}>{problem}</li>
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
                draft={turn}
                index={index}
                count={draft.turns.length}
                isEditing={isEditing}
                showErrors={showErrors}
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
                onMove={to => setDraft(moveTurn(draft, index, to))}
                onRemove={() => setDraft(removeTurn(draft, index))}
              />
            ))}
            {isEditing && (
              <Box>
                <Button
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
              setDraft={next => setDraft(next)}
              isEditing={isEditing}
              showErrors={showErrors}
            />
            <Attachments testId={test.id} />
          </Box>
        );
      }}
    </EditableSection>
  );
}
