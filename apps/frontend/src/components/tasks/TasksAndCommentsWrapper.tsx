'use client';

import React, { useCallback, useState } from 'react';
import { Box } from '@mui/material';
import { EntityType, type Task } from '@/types/tasks';
import type { Comment } from '@/types/comments';
import { CompactSections } from '@/components/common/SectionCard';
import type { TaskCreate } from '@/utils/api-client/interfaces/task';
import { useTasks } from '@/hooks/useTasks';
import { TasksSection } from './TasksSection';
import CommentsWrapper from '@/components/comments/CommentsWrapper';
import { TaskCreationDrawer } from './TaskCreationDrawer';

interface TasksAndCommentsWrapperProps {
  entityType: EntityType;
  entityId: string;
  currentUserId: string;
  currentUserName: string;
  currentUserPicture?: string;
  onCountsChange?: () => void;
  additionalMetadata?: Record<string, unknown>;
  /** Server-prefetched first page of tasks; see `TasksSection`. */
  initialTasks?: Task[];
  initialTasksTotalCount?: number;
  initialComments?: Comment[];
  /** Drawer sizing: smaller headings and inputs. */
  compact?: boolean;
}

export function TasksAndCommentsWrapper({
  entityType,
  entityId,
  currentUserId,
  currentUserName,
  currentUserPicture,
  onCountsChange,
  additionalMetadata,
  initialTasks,
  initialTasksTotalCount,
  initialComments,
  compact = false,
}: TasksAndCommentsWrapperProps) {
  // Bumped after a create/delete so the tasks grid re-reads its page.
  const [tasksRefreshToken, setTasksRefreshToken] = useState(0);
  const refreshTasks = useCallback(
    () => setTasksRefreshToken(token => token + 1),
    []
  );
  const [createDrawerOpen, setCreateDrawerOpen] = useState(false);
  const [pendingCommentId, setPendingCommentId] = useState<
    string | undefined
  >();
  const [isCreating, setIsCreating] = useState(false);

  const { createTask, deleteTask } = useTasks();

  const handleCreateTask = useCallback(
    async (taskData: Record<string, unknown>) => {
      try {
        setIsCreating(true);
        const baseTask = taskData as unknown as TaskCreate;
        const enrichedTaskData: TaskCreate = {
          ...baseTask,
          ...(additionalMetadata && Object.keys(additionalMetadata).length > 0
            ? {
                task_metadata: {
                  ...(baseTask.task_metadata || {}),
                  ...additionalMetadata,
                },
              }
            : {}),
        };
        await createTask(enrichedTaskData);
        setCreateDrawerOpen(false);
        setPendingCommentId(undefined);
        refreshTasks();
        await onCountsChange?.();
      } catch {
        // Errors surfaced by useTasks
      } finally {
        setIsCreating(false);
      }
    },
    [createTask, onCountsChange, additionalMetadata, refreshTasks]
  );

  const handleEditTask = useCallback((taskId: string) => {
    window.open(`/tasks/${taskId}`, '_blank');
  }, []);

  const handleDeleteTask = useCallback(
    async (taskId: string) => {
      try {
        await deleteTask(taskId);
        refreshTasks();
        await onCountsChange?.();
      } catch {
        // Errors surfaced by useTasks
      }
    },
    [deleteTask, onCountsChange, refreshTasks]
  );

  const handleOpenCreateDrawer = useCallback((commentId?: string) => {
    setPendingCommentId(commentId);
    setCreateDrawerOpen(true);
  }, []);

  const handleCloseCreateDrawer = useCallback(() => {
    if (!isCreating) {
      setCreateDrawerOpen(false);
      setPendingCommentId(undefined);
    }
  }, [isCreating]);

  return (
    <CompactSections value={compact}>
      <Box
        sx={{
          display: 'flex',
          flexDirection: 'column',
          gap: '30px',
          '& .MuiPaper-root': { mb: 0 },
        }}
      >
        <TasksSection
          entityType={entityType}
          entityId={entityId}
          onCreateTask={handleCreateTask}
          onEditTask={handleEditTask}
          onDeleteTask={handleDeleteTask}
          onOpenCreateDrawer={handleOpenCreateDrawer}
          initialTasks={initialTasks}
          initialTotalCount={initialTasksTotalCount}
          refreshToken={tasksRefreshToken}
        />

        <CommentsWrapper
          entityType={entityType}
          entityId={entityId}
          currentUserId={currentUserId}
          currentUserName={currentUserName}
          currentUserPicture={currentUserPicture}
          onCreateTask={commentId => handleOpenCreateDrawer(commentId)}
          onCreateTaskFromEntity={() => handleOpenCreateDrawer()}
          onCountsChange={onCountsChange}
          initialComments={initialComments}
        />
      </Box>

      <TaskCreationDrawer
        open={createDrawerOpen}
        onClose={handleCloseCreateDrawer}
        onSubmit={handleCreateTask}
        entityType={entityType}
        entityId={entityId}
        isLoading={isCreating}
        commentId={pendingCommentId}
      />
    </CompactSections>
  );
}
