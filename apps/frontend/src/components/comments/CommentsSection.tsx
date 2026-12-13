'use client';

import React, { useState, useCallback, useEffect } from 'react';
import {
  Box,
  Typography,
  TextField,
  CircularProgress,
  IconButton,
  Tooltip,
} from '@mui/material';
import { SendIcon } from '@/components/icons';
import { Comment, EntityType } from '@/types/comments';
import { CommentItem } from './CommentItem';
import {
  SectionCard,
  useCompactSections,
} from '@/components/common/SectionCard';
import { UserAvatar } from '@/components/common/UserAvatar';
import { Can } from '@/components/common/Can';
import { Capability } from '@/constants/capabilities';
interface CommentsSectionProps {
  entityType: EntityType;
  entityId: string;
  comments: Comment[];
  onCreateComment: (text: string) => Promise<void>;
  onEditComment: (commentId: string, newText: string) => Promise<void>;
  onDeleteComment: (commentId: string) => Promise<void>;
  onReactToComment: (commentId: string, emoji: string) => Promise<void>;
  onCreateTask?: (commentId: string) => void;
  onCreateTaskFromEntity?: () => void;
  currentUserId: string;
  currentUserName: string;
  currentUserPicture?: string;
  isLoading?: boolean;
}

export function CommentsSection({
  entityType,
  entityId: _entityId,
  comments,
  onCreateComment,
  onEditComment,
  onDeleteComment,
  onReactToComment,
  onCreateTask,
  onCreateTaskFromEntity: _onCreateTaskFromEntity,
  currentUserId,
  currentUserName,
  currentUserPicture,
  isLoading = false,
}: CommentsSectionProps) {
  const compact = useCompactSections();
  const [highlightedCommentId, setHighlightedCommentId] = useState<
    string | null
  >(null);

  // Check for comment hash in URL and highlight the comment
  useEffect(() => {
    const hash = window.location.hash;
    if (hash.startsWith('#comment-')) {
      const commentId = hash.substring(9); // Remove '#comment-' prefix
      setHighlightedCommentId(commentId);

      // Scroll to the comment after a short delay to ensure it's rendered
      setTimeout(() => {
        const element = document.getElementById(`comment-${commentId}`);
        if (element) {
          element.scrollIntoView({ behavior: 'smooth', block: 'center' });
        }
      }, 100);

      // Remove highlight after 5 seconds
      setTimeout(() => {
        setHighlightedCommentId(null);
      }, 5000);
    }
  }, [comments]); // Re-run when comments change
  const [newComment, setNewComment] = useState('');
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = useCallback(
    async (e: React.FormEvent) => {
      e.preventDefault();
      if (!newComment.trim()) return;

      setIsSubmitting(true);
      setError(null);

      try {
        await onCreateComment(newComment.trim());
        setNewComment('');
      } catch (_err) {
        setError('Failed to post comment. Please try again.');
      } finally {
        setIsSubmitting(false);
      }
    },
    [newComment, onCreateComment]
  );

  const handleEditComment = useCallback(
    async (commentId: string, newText: string) => {
      try {
        await onEditComment(commentId, newText);
      } catch (err) {
        throw err; // Re-throw to let CommentItem handle the error
      }
    },
    [onEditComment]
  );

  const handleDeleteComment = useCallback(
    async (commentId: string) => {
      try {
        await onDeleteComment(commentId);
      } catch (err) {
        throw err; // Re-throw to let CommentItem handle the error
      }
    },
    [onDeleteComment]
  );

  const handleReactToComment = useCallback(
    async (commentId: string, emoji: string) => {
      try {
        await onReactToComment(commentId, emoji);
      } catch (err) {
        throw err; // Re-throw to let CommentItem handle the error
      }
    },
    [onReactToComment]
  );

  const sortedComments = [...comments].sort(
    (a, b) =>
      new Date(a.created_at).getTime() - new Date(b.created_at).getTime()
  );

  return (
    <SectionCard title={`Comments (${comments.length})`}>
      {/* Comments List */}
      {isLoading ? (
        <Box sx={{ display: 'flex', justifyContent: 'center', py: 4 }}>
          <CircularProgress />
        </Box>
      ) : (
        comments.length > 0 && (
          <Box
            sx={{
              display: 'flex',
              flexDirection: 'column',
              gap: '30px',
              mb: 3,
            }}
          >
            {sortedComments.map(comment => (
              <CommentItem
                key={comment.id}
                comment={comment}
                onEdit={handleEditComment}
                onDelete={handleDeleteComment}
                onReact={handleReactToComment}
                onCreateTask={onCreateTask}
                currentUserId={currentUserId}
                entityType={entityType}
                isHighlighted={highlightedCommentId === comment.id}
              />
            ))}
          </Box>
        )
      )}

      {/* Comment Form — hidden when user lacks comment:create permission */}
      <Can capability={Capability.Comment.CREATE}>
        <Box
          component="form"
          onSubmit={handleSubmit}
          sx={{ display: 'flex', alignItems: 'flex-start', gap: '30px' }}
        >
          <UserAvatar
            userName={currentUserName}
            userPicture={currentUserPicture}
            sx={{ width: 48, height: 48, flexShrink: 0 }}
          />
          <Box sx={{ flex: 1, minWidth: 0 }}>
            <TextField
              value={newComment}
              onChange={e => setNewComment(e.target.value)}
              placeholder="Add comment"
              multiline
              minRows={1}
              fullWidth
              variant="outlined"
              size={compact ? 'small' : 'medium'}
              sx={
                compact
                  ? { '& .MuiInputBase-input': { typography: 'body2' } }
                  : undefined
              }
              onKeyDown={e => {
                if (
                  e.key === 'Enter' &&
                  !e.shiftKey &&
                  !e.nativeEvent.isComposing
                ) {
                  e.preventDefault();
                  handleSubmit(e);
                }
              }}
              InputProps={{
                endAdornment:
                  newComment.trim().length > 0 ? (
                    <Tooltip title="Send comment">
                      <IconButton
                        type="submit"
                        disabled={isSubmitting || !newComment.trim()}
                        size="small"
                        sx={{
                          mr: 0.5,
                          color: 'text.secondary',
                          '&:hover': { color: 'primary.main' },
                          '&:disabled': { color: 'action.disabled' },
                        }}
                      >
                        {isSubmitting ? (
                          <CircularProgress size={16} color="inherit" />
                        ) : (
                          <SendIcon fontSize="small" />
                        )}
                      </IconButton>
                    </Tooltip>
                  ) : null,
              }}
            />

            {error && (
              <Typography
                variant="caption"
                color="error"
                sx={{ mt: 1, display: 'block' }}
              >
                {error}
              </Typography>
            )}
          </Box>
        </Box>
      </Can>
    </SectionCard>
  );
}
