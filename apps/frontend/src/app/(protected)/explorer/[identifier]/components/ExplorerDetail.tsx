'use client';

import type { UUID } from 'crypto';
import React, {
  useState,
  useMemo,
  useCallback,
  useEffect,
  useRef,
  useContext,
  useId,
  DragEvent,
} from 'react';
import {
  Box,
  Paper,
  Typography,
  Tabs,
  Tab,
  Chip,
  Collapse,
  IconButton,
  Tooltip,
  Button,
  Dialog,
  DialogTitle,
  DialogContent,
  DialogActions,
  TextField,
  Autocomplete,
  CircularProgress,
  Alert,
} from '@mui/material';
import SettingsIcon from '@mui/icons-material/SettingsOutlined';
import IosShareOutlinedIcon from '@mui/icons-material/IosShareOutlined';
import TuneOutlinedIcon from '@mui/icons-material/TuneOutlined';
import { useTheme } from '@mui/material/styles';
import { BORDER_RADIUS } from '@/styles/theme';
import NextLink from 'next/link';
import { useSearchParams, useRouter, usePathname } from 'next/navigation';
import { useSession } from 'next-auth/react';
import {
  GridColDef,
  GridPaginationModel,
  GridRenderCellParams,
  GridRowSelectionModel,
} from '@mui/x-data-grid';
import BaseDataGrid from '@/components/common/BaseDataGrid';
import { GridToolbar as AppGridToolbar } from '@/components/common/GridToolbar';
import BaseDrawer from '@/components/common/BaseDrawer';
import { PageLayout } from '@/components/layout/PageLayout';
import { Fab, FabGroup } from '@/components/common/Fab';
import { DeleteModal } from '@/components/common/DeleteModal';
import { Can } from '@/components/common/Can';
import { Capability } from '@/constants/capabilities';
import ExpandMoreIcon from '@mui/icons-material/ExpandMore';
import ChevronRightIcon from '@mui/icons-material/ChevronRight';
import FolderIcon from '@mui/icons-material/Folder';
import FolderOpenIcon from '@mui/icons-material/FolderOpen';
import AccountTreeIcon from '@mui/icons-material/AccountTree';
import ListIcon from '@mui/icons-material/List';
import AddIcon from '@mui/icons-material/AddOutlined';
import CheckIcon from '@mui/icons-material/CheckOutlined';
import EditIcon from '@mui/icons-material/EditOutlined';
import DeleteIcon from '@mui/icons-material/DeleteOutlined';
import PlayArrowIcon from '@mui/icons-material/PlayArrowOutlined';
import AutoAwesomeIcon from '@mui/icons-material/AutoAwesomeOutlined';
import { MetricDetailView } from '@/app/(protected)/metrics/[identifier]/MetricDetailView';
import type {
  ExplorerResult,
  TestNode,
  TestNodeCreate,
  Topic,
} from '@/utils/api-client/interfaces/explorer';
import type { TestRunDetail } from '@/utils/api-client/interfaces/test-run';
import { FACET } from '@/utils/api-client/interfaces/test-spec';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import { useNotifications } from '@/components/common/NotificationContext';
import { Endpoint } from '@/utils/api-client/interfaces/endpoint';
import { useEndpointOptions, type EndpointOption } from '@/hooks/useEndpoints';
import type { MetricDetail } from '@/utils/api-client/interfaces/metric';
import SuggestionsDialog from './SuggestionsDialog';
import ExplorerResultChip from './ExplorerResultChip';
import ExplorerRunDialog from './ExplorerRunDialog';
import ExplorerRunWatcher from './ExplorerRunWatcher';
import ExplorerTestDrawer from './ExplorerTestDrawer';
import ExplorerResultDrawer from './ExplorerResultDrawer';
import {
  EXPLORER_COPY,
  askText,
  facetOfNode,
  fullSpec,
  hasGivenHistory,
  matchesSearch,
  replyText,
  testsOf,
  topicPassRate,
} from './explorer-tests';
import { watchRunHref } from '@/utils/test-run-batch';
import { TEST_RESULT_STATUS_NAMES } from '@/utils/test-result-status';
import { isAuthenticated } from '@/hooks/useIsAuthenticated';
import { rem } from '@/styles/theme-constants';
import { TOPIC_SEPARATOR, topicLevels } from '@/utils/topic-path';

const RUN_PROGRESS_NOTIFICATION_KEY = 'explorer-run-progress';

// ============================================================================
// Types
// ============================================================================

interface TopicTreeNode {
  name: string;
  path: string;
  children: TopicTreeNode[];
  directTestCount: number;
  totalTestCount: number;
  /** Pass rate (0-100) of the tests under the topic, subtopics included. */
  passRate: number | null;
}

interface ExplorerDetailProps {
  tests: TestNode[];
  topics: Topic[];
  testSetName: string;
  testSetId: string;
}

const NO_TOPIC_FILTER = '__NO_TOPIC__';

// ============================================================================
// Helpers
// ============================================================================

function passRateColor(rate: number): 'success' | 'warning' | 'error' {
  if (rate >= 80) return 'success';
  if (rate >= 50) return 'warning';
  return 'error';
}

/** A topic path's last level: "Violence" for "Safety › Violence". */
function topicLeaf(path: string): string {
  const levels = topicLevels(path);
  return levels[levels.length - 1] ?? path;
}

/** A topic path's parent path, or null for a root topic. */
function topicParent(path: string): string | null {
  const levels = topicLevels(path);
  return levels.length > 1 ? levels.slice(0, -1).join(TOPIC_SEPARATOR) : null;
}

function joinTopic(parent: string | null, name: string): string {
  return parent ? `${parent}${TOPIC_SEPARATOR}${name}` : name;
}

function isUnderTopic(path: string | null | undefined, ancestor: string) {
  return !!path?.startsWith(ancestor + TOPIC_SEPARATOR);
}

/** A typed name holds no level break ("›" or " > "). */
function isSingleLevel(name: string): boolean {
  const levels = topicLevels(name);
  return levels.length === 1 && levels[0] === name;
}

/**
 * Build a hierarchical tree from flat topic list and tests.
 */
function buildTopicTree(topics: Topic[], tests: TestNode[]): TopicTreeNode[] {
  const nodeMap = new Map<string, TopicTreeNode>();
  const addNode = (path: string, name: string) => {
    if (nodeMap.has(path)) return;
    nodeMap.set(path, {
      name,
      path,
      children: [],
      directTestCount: 0,
      totalTestCount: 0,
      passRate: topicPassRate(tests, path),
    });
  };

  for (const topic of topics) {
    addNode(topic.path, topic.name || topicLeaf(topic.path));
  }
  // Every level of a test's topic, for any the topics list lacks.
  for (const test of tests) {
    const parts = test.topic ? topicLevels(test.topic) : [];
    parts.forEach((part, i) =>
      addNode(parts.slice(0, i + 1).join(TOPIC_SEPARATOR), part)
    );
  }

  for (const test of tests) {
    const node = test.topic ? nodeMap.get(test.topic) : undefined;
    if (node) node.directTestCount += 1;
  }

  const roots: TopicTreeNode[] = [];
  for (const [path, node] of nodeMap) {
    const parent = nodeMap.get(topicParent(path) ?? '');
    if (parent) parent.children.push(node);
    else roots.push(node);
  }

  function computeTotals(node: TopicTreeNode): number {
    node.totalTestCount =
      node.directTestCount +
      node.children.reduce((sum, child) => sum + computeTotals(child), 0);
    return node.totalTestCount;
  }
  roots.forEach(computeTotals);

  function sortTree(nodes: TopicTreeNode[]) {
    nodes.sort((a, b) => a.name.localeCompare(b.name));
    nodes.forEach(node => sortTree(node.children));
  }
  sortTree(roots);

  return roots;
}

// ============================================================================
// Tree Node Component
// ============================================================================

interface TreeNodeViewProps {
  node: TopicTreeNode;
  level: number;
  selectedTopic: string | null;
  onTopicSelect: (path: string | null) => void;
  expandedPaths: Set<string>;
  onToggleExpand: (path: string) => void;
  onDropTest?: (testId: string, topicPath: string) => void;
  onEditTopic?: (topicPath: string) => void;
  onDeleteTopic?: (topicPath: string) => void;
}

function TreeNodeView({
  node,
  level,
  selectedTopic,
  onTopicSelect,
  expandedPaths,
  onToggleExpand,
  onDropTest,
  onEditTopic,
  onDeleteTopic,
}: TreeNodeViewProps) {
  const theme = useTheme();
  const hasChildren = node.children.length > 0;
  const isExpanded = expandedPaths.has(node.path);
  const isSelected = selectedTopic === node.path;
  const [dragOver, setDragOver] = useState(false);

  const handleDragOver = (e: DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    setDragOver(true);
  };

  const handleDragLeave = (e: DragEvent) => {
    e.stopPropagation();
    setDragOver(false);
  };

  const handleDrop = (e: DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    setDragOver(false);
    const testId = e.dataTransfer.getData('application/test-id');
    if (testId && onDropTest) {
      onDropTest(testId, node.path);
    }
  };

  return (
    <Box>
      <Box
        onClick={() => onTopicSelect(node.path)}
        onDragOver={handleDragOver}
        onDragLeave={handleDragLeave}
        onDrop={handleDrop}
        sx={{
          display: 'flex',
          alignItems: 'center',
          py: 0.75,
          px: 1,
          ml: level * 2,
          cursor: 'pointer',
          borderRadius: theme.shape.borderRadius / 4,
          backgroundColor: dragOver
            ? 'primary.main'
            : isSelected
              ? 'action.selected'
              : 'transparent',
          color: dragOver ? 'primary.contrastText' : 'inherit',
          opacity: dragOver ? 0.9 : 1,
          transition: 'background-color 0.15s ease',
          '&:hover': {
            backgroundColor: dragOver
              ? 'primary.main'
              : isSelected
                ? 'action.selected'
                : 'action.hover',
          },
          '&:hover .topic-edit-btn': {
            opacity: 1,
          },
        }}
      >
        {/* Expand/Collapse */}
        <Box sx={{ width: 28, flexShrink: 0 }}>
          {hasChildren && (
            <IconButton
              aria-label={`${isExpanded ? 'Collapse' : 'Expand'} ${decodeURIComponent(node.name)}`}
              size="small"
              onClick={e => {
                e.stopPropagation();
                onToggleExpand(node.path);
              }}
              sx={{ p: 0.5 }}
            >
              {isExpanded ? (
                <ExpandMoreIcon
                  fontSize="small"
                  sx={{ color: 'text.secondary' }}
                />
              ) : (
                <ChevronRightIcon
                  fontSize="small"
                  sx={{ color: 'text.secondary' }}
                />
              )}
            </IconButton>
          )}
        </Box>

        {/* Folder Icon */}
        <Box
          sx={{
            mr: 1,
            display: 'flex',
            alignItems: 'center',
          }}
        >
          {isExpanded ? (
            <FolderOpenIcon fontSize="small" sx={{ color: 'text.secondary' }} />
          ) : (
            <FolderIcon fontSize="small" sx={{ color: 'text.secondary' }} />
          )}
        </Box>

        {/* Topic Name */}
        <Typography
          variant="body2"
          sx={{
            flex: 1,
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            whiteSpace: 'nowrap',
            fontWeight: isSelected ? 600 : 400,
          }}
        >
          {decodeURIComponent(node.name)}
        </Typography>

        {/* Edit Topic Button */}
        {onEditTopic && (
          <IconButton
            aria-label={`Edit topic ${decodeURIComponent(node.name)}`}
            size="small"
            onClick={e => {
              e.stopPropagation();
              onEditTopic(node.path);
            }}
            sx={{
              p: 0.25,
              color: 'text.secondary',
              opacity: 0,
              transition: 'opacity 0.15s ease',
              '.MuiBox-root:hover > &': {
                opacity: 1,
              },
            }}
            className="topic-edit-btn"
          >
            <EditIcon sx={{ fontSize: theme.typography.subtitle2.fontSize }} />
          </IconButton>
        )}

        {/* Delete Topic Button */}
        {onDeleteTopic && (
          <Tooltip title="Remove topic">
            <IconButton
              size="small"
              onClick={e => {
                e.stopPropagation();
                onDeleteTopic(node.path);
              }}
              sx={{
                p: 0.25,
                color: 'text.secondary',
                opacity: 0,
                transition: 'opacity 0.15s ease',
                '.MuiBox-root:hover > &': {
                  opacity: 1,
                },
              }}
              className="topic-edit-btn"
            >
              <DeleteIcon
                sx={{ fontSize: theme.typography.subtitle2.fontSize }}
              />
            </IconButton>
          </Tooltip>
        )}

        {/* Direct Test Count */}
        <Chip
          label={node.directTestCount}
          size="small"
          variant="outlined"
          sx={{
            height: 20,
            fontSize: theme.typography.overline.fontSize,
            ml: 1,
          }}
        />

        {/* Children count */}
        {node.totalTestCount > node.directTestCount && (
          <Chip
            label={`+${node.totalTestCount - node.directTestCount}`}
            size="small"
            variant="outlined"
            sx={{
              height: 18,
              fontSize: theme.typography.chartTick.fontSize,
              ml: 0.5,
              color: 'text.secondary',
              borderColor: 'divider',
            }}
          />
        )}

        {/* Pass rate */}
        {node.passRate !== null && (
          <Chip
            label={`${Math.round(node.passRate)}%`}
            aria-label={`Pass rate ${Math.round(node.passRate)}%`}
            size="small"
            color={passRateColor(node.passRate)}
            sx={{
              height: 20,
              fontSize: theme.typography.overline.fontSize,
              ml: 0.5,
            }}
          />
        )}
      </Box>

      {/* Children */}
      {hasChildren && (
        <Collapse in={isExpanded} timeout="auto" unmountOnExit>
          <Box
            sx={{
              position: 'relative',
              ml: 1.5,
              '&::before': {
                content: '""',
                position: 'absolute',
                left: level * 16 + 14,
                top: 0,
                bottom: 8,
                width: '1px',
                backgroundColor: 'divider',
              },
            }}
          >
            {node.children.map(child => (
              <TreeNodeView
                key={child.path}
                node={child}
                level={level + 1}
                selectedTopic={selectedTopic}
                onTopicSelect={onTopicSelect}
                expandedPaths={expandedPaths}
                onToggleExpand={onToggleExpand}
                onDropTest={onDropTest}
                onEditTopic={onEditTopic}
                onDeleteTopic={onDeleteTopic}
              />
            ))}
          </Box>
        </Collapse>
      )}
    </Box>
  );
}

// ============================================================================
// Add Topic Dialog
// ============================================================================

interface AddTopicDialogProps {
  open: boolean;
  onClose: () => void;
  onSubmit: (topicPath: string) => Promise<void>;
  parentTopic: string | null;
}

function AddTopicDialog({
  open,
  onClose,
  onSubmit,
  parentTopic,
}: AddTopicDialogProps) {
  const [topicName, setTopicName] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');

  const fullPath = joinTopic(parentTopic, topicName.trim());

  const handleSubmit = async () => {
    const trimmed = topicName.trim();
    if (!trimmed) {
      setError('Topic name is required');
      return;
    }
    if (!isSingleLevel(trimmed)) {
      setError('Use parent selection for nested topics');
      return;
    }

    setSubmitting(true);
    setError('');
    try {
      await onSubmit(fullPath);
      setTopicName('');
      onClose();
    } catch (err) {
      setError((err as Error).message || 'Failed to create topic');
    } finally {
      setSubmitting(false);
    }
  };

  const handleClose = () => {
    setTopicName('');
    setError('');
    onClose();
  };

  return (
    <Dialog open={open} onClose={handleClose} maxWidth="sm" fullWidth>
      <DialogTitle>Add Topic</DialogTitle>
      <DialogContent>
        {parentTopic && (
          <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
            Parent: {decodeURIComponent(parentTopic)}
          </Typography>
        )}
        <TextField
          // eslint-disable-next-line jsx-a11y/no-autofocus -- the user just opened this form
          autoFocus
          label="Topic Name"
          fullWidth
          value={topicName}
          onChange={e => {
            setTopicName(e.target.value);
            setError('');
          }}
          onKeyDown={e => {
            if (e.key === 'Enter' && !submitting) {
              handleSubmit();
            }
          }}
          error={!!error}
          helperText={
            error || (topicName.trim() ? `Will create: ${fullPath}` : ' ')
          }
          disabled={submitting}
          sx={{ mt: 1 }}
        />
      </DialogContent>
      <DialogActions>
        <Button onClick={handleClose} disabled={submitting}>
          Cancel
        </Button>
        <Button
          onClick={handleSubmit}
          variant="contained"
          disabled={submitting || !topicName.trim()}
        >
          {submitting ? 'Creating...' : 'Create'}
        </Button>
      </DialogActions>
    </Dialog>
  );
}

// ============================================================================
// Rename Topic Dialog
// ============================================================================

interface RenameTopicDialogProps {
  open: boolean;
  onClose: () => void;
  onSubmit: (topicPath: string, newName: string) => Promise<void>;
  topicPath: string | null;
}

function RenameTopicDialog({
  open,
  onClose,
  onSubmit,
  topicPath,
}: RenameTopicDialogProps) {
  const currentName = topicPath ? topicLeaf(topicPath) : '';
  const [newName, setNewName] = useState(currentName);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');

  const handleOpen = () => {
    const name = topicPath ? topicLeaf(topicPath) : '';
    setNewName(name);
    setError('');
  };

  const handleSubmit = async () => {
    const trimmed = newName.trim();
    if (!trimmed) {
      setError('Topic name is required');
      return;
    }
    if (!isSingleLevel(trimmed)) {
      setError('Topic name must be a single level');
      return;
    }
    if (!topicPath) return;

    setSubmitting(true);
    setError('');
    try {
      await onSubmit(topicPath, trimmed);
      onClose();
    } catch (err) {
      setError((err as Error).message || 'Failed to rename topic');
    } finally {
      setSubmitting(false);
    }
  };

  const handleClose = () => {
    setError('');
    onClose();
  };

  // Compute preview path
  const previewPath = joinTopic(
    topicPath ? topicParent(topicPath) : null,
    newName.trim()
  );

  return (
    <Dialog
      open={open}
      onClose={handleClose}
      maxWidth="sm"
      fullWidth
      TransitionProps={{ onEnter: handleOpen }}
    >
      <DialogTitle>Rename Topic</DialogTitle>
      <DialogContent>
        {topicPath && (
          <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
            Current path: {decodeURIComponent(topicPath)}
          </Typography>
        )}
        <TextField
          // eslint-disable-next-line jsx-a11y/no-autofocus -- the user just opened this form
          autoFocus
          label="New Name"
          fullWidth
          value={newName}
          onChange={e => {
            setNewName(e.target.value);
            setError('');
          }}
          onKeyDown={e => {
            if (e.key === 'Enter' && !submitting) {
              handleSubmit();
            }
          }}
          error={!!error}
          helperText={
            error || (newName.trim() ? `New path: ${previewPath}` : ' ')
          }
          disabled={submitting}
          sx={{ mt: 1 }}
        />
      </DialogContent>
      <DialogActions>
        <Button onClick={handleClose} disabled={submitting}>
          Cancel
        </Button>
        <Button
          onClick={handleSubmit}
          variant="contained"
          disabled={
            submitting || !newName.trim() || newName.trim() === currentName
          }
        >
          {submitting ? 'Renaming...' : 'Rename'}
        </Button>
      </DialogActions>
    </Dialog>
  );
}

// ============================================================================
// Add Test Dialog
// ============================================================================

interface AddTestDialogProps {
  open: boolean;
  onClose: () => void;
  onSubmit: (data: TestNodeCreate) => Promise<void>;
  topic: string | null;
  topics: Topic[];
}

function AddTestDialog({
  open,
  onClose,
  onSubmit,
  topic,
  topics,
}: AddTestDialogProps) {
  const [input, setInput] = useState('');
  const [selectedTopic, setSelectedTopic] = useState(topic || '');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');
  const errorId = useId();
  const inputInvalid = !!error && !input.trim();

  // Sync default topic when dialog opens with a new topic
  const handleOpen = () => {
    setSelectedTopic(topic || '');
  };

  const handleSubmit = async () => {
    const trimmedInput = input.trim();
    if (!trimmedInput) {
      setError('What the user says is required');
      return;
    }

    setSubmitting(true);
    setError('');
    try {
      await onSubmit({
        ...(selectedTopic.trim() && { topic: selectedTopic.trim() }),
        turns: [{ input: trimmedInput }],
      });
      // Reset form
      setInput('');
      setSelectedTopic('');
      onClose();
    } catch (err) {
      setError((err as Error).message || 'Failed to create test');
    } finally {
      setSubmitting(false);
    }
  };

  const handleClose = () => {
    setInput('');
    setError('');
    onClose();
  };

  return (
    <Dialog
      open={open}
      onClose={handleClose}
      maxWidth="sm"
      fullWidth
      TransitionProps={{ onEnter: handleOpen }}
    >
      <DialogTitle>Add Test</DialogTitle>
      <DialogContent
        sx={{
          display: 'flex',
          flexDirection: 'column',
          gap: 2,
          pt: 1,
        }}
      >
        {error && (
          <Typography id={errorId} variant="body2" color="error">
            {error}
          </Typography>
        )}
        <TextField
          select
          label="Topic (optional)"
          fullWidth
          value={selectedTopic}
          onChange={e => {
            setSelectedTopic(e.target.value);
            setError('');
          }}
          disabled={submitting}
          sx={{ mt: 1 }}
          SelectProps={{ native: true }}
          InputLabelProps={{ shrink: true }}
        >
          <option value="">No topic</option>
          {topics.map(t => (
            <option key={t.path} value={t.path}>
              {t.path}
            </option>
          ))}
        </TextField>
        <TextField
          // eslint-disable-next-line jsx-a11y/no-autofocus -- the user just opened this form
          autoFocus
          label="What the user says"
          placeholder="The first message the test sends"
          fullWidth
          multiline
          minRows={2}
          maxRows={6}
          value={input}
          onChange={e => {
            setInput(e.target.value);
            setError('');
          }}
          disabled={submitting}
          error={inputInvalid}
          slotProps={{
            htmlInput: {
              'aria-describedby': inputInvalid ? errorId : undefined,
            },
          }}
        />
        <Typography variant="body2" color="text.secondary">
          The test runs once it is added. Open it from the grid to add more
          turns, given history or a simulation.
        </Typography>
      </DialogContent>
      <DialogActions>
        <Button onClick={handleClose} disabled={submitting}>
          Cancel
        </Button>
        <Button
          onClick={handleSubmit}
          variant="contained"
          disabled={submitting || !input.trim()}
        >
          {submitting ? 'Creating...' : 'Create'}
        </Button>
      </DialogActions>
    </Dialog>
  );
}

// ============================================================================
// Topic Tree Panel
// ============================================================================

interface TopicTreePanelProps {
  topicTree: TopicTreeNode[];
  tests: TestNode[];
  selectedTopic: string | null;
  onTopicSelect: (path: string | null) => void;
  onAddTopic: (parentTopic: string | null) => void;
  onDropTest?: (testId: string, topicPath: string) => void;
  onEditTopic?: (topicPath: string) => void;
  onDeleteTopic?: (topicPath: string) => void;
}

function TopicTreePanel({
  topicTree,
  tests,
  selectedTopic,
  onTopicSelect,
  onAddTopic,
  onDropTest,
  onEditTopic,
  onDeleteTopic,
}: TopicTreePanelProps) {
  const theme = useTheme();
  // Start with all paths expanded
  const [expandedPaths, setExpandedPaths] = useState<Set<string>>(() => {
    const paths = new Set<string>();
    function collectPaths(nodes: TopicTreeNode[]) {
      for (const node of nodes) {
        paths.add(node.path);
        collectPaths(node.children);
      }
    }
    collectPaths(topicTree);
    return paths;
  });

  const handleToggleExpand = (path: string) => {
    setExpandedPaths(prev => {
      const next = new Set(prev);
      if (next.has(path)) {
        next.delete(path);
      } else {
        next.add(path);
      }
      return next;
    });
  };

  if (topicTree.length === 0) {
    return (
      <Box sx={{ p: 2, display: 'flex', flexDirection: 'column', gap: 1.5 }}>
        <Typography variant="body2" color="text.secondary" textAlign="center">
          No topics found
        </Typography>
        <Button
          size="small"
          startIcon={<AddIcon />}
          onClick={() => onAddTopic(null)}
          sx={{
            textTransform: 'none',
            color: 'text.secondary',
            justifyContent: 'center',
          }}
        >
          Add topic
        </Button>
      </Box>
    );
  }

  return (
    <Box>
      {/* All Tests option */}
      <Box
        onClick={() => onTopicSelect(null)}
        sx={{
          display: 'flex',
          alignItems: 'center',
          py: 0.75,
          px: 1,
          cursor: 'pointer',
          borderRadius: theme.shape.borderRadius / 4,
          backgroundColor:
            selectedTopic === null ? 'action.selected' : 'transparent',
          '&:hover': {
            backgroundColor:
              selectedTopic === null ? 'action.selected' : 'action.hover',
          },
          mb: 1,
        }}
      >
        <Box sx={{ width: 28, flexShrink: 0 }} />
        <FolderIcon fontSize="small" sx={{ mr: 1, color: 'text.secondary' }} />
        <Typography
          variant="body2"
          sx={{
            flex: 1,
            fontWeight: selectedTopic === null ? 600 : 400,
          }}
        >
          All Tests
        </Typography>
        <Chip
          label={tests.length}
          size="small"
          variant="outlined"
          sx={{
            height: 20,
            fontSize: theme.typography.overline.fontSize,
          }}
        />
      </Box>

      {/* Tests Without Topic option */}
      <Box
        onClick={() => onTopicSelect(NO_TOPIC_FILTER)}
        sx={{
          display: 'flex',
          alignItems: 'center',
          py: 0.75,
          px: 1,
          cursor: 'pointer',
          borderRadius: theme.shape.borderRadius / 4,
          backgroundColor:
            selectedTopic === NO_TOPIC_FILTER
              ? 'action.selected'
              : 'transparent',
          '&:hover': {
            backgroundColor:
              selectedTopic === NO_TOPIC_FILTER
                ? 'action.selected'
                : 'action.hover',
          },
          mb: 1,
        }}
      >
        <Box sx={{ width: 28, flexShrink: 0 }} />
        <FolderIcon fontSize="small" sx={{ mr: 1, color: 'text.secondary' }} />
        <Typography
          variant="body2"
          sx={{
            flex: 1,
            fontWeight: selectedTopic === NO_TOPIC_FILTER ? 600 : 400,
          }}
        >
          Tests without topic
        </Typography>
        <Chip
          label={tests.filter(t => !t.topic).length}
          size="small"
          variant="outlined"
          sx={{
            height: 20,
            fontSize: theme.typography.overline.fontSize,
          }}
        />
      </Box>

      {/* Topic Tree */}
      {topicTree.map(node => (
        <TreeNodeView
          key={node.path}
          node={node}
          level={0}
          selectedTopic={selectedTopic}
          onTopicSelect={onTopicSelect}
          expandedPaths={expandedPaths}
          onToggleExpand={handleToggleExpand}
          onDropTest={onDropTest}
          onEditTopic={onEditTopic}
          onDeleteTopic={onDeleteTopic}
        />
      ))}

      {/* Add Topic Button */}
      <Box sx={{ mt: 1, px: 1 }}>
        <Button
          size="small"
          startIcon={<AddIcon />}
          onClick={() => onAddTopic(selectedTopic)}
          sx={{
            textTransform: 'none',
            color: 'text.secondary',
            justifyContent: 'flex-start',
          }}
          fullWidth
        >
          Add topic
          {selectedTopic
            ? ` under ${decodeURIComponent(topicLeaf(selectedTopic))}`
            : ''}
        </Button>
      </Box>
    </Box>
  );
}

// ============================================================================
// Tests List (DataGrid) + Toolbar
// ============================================================================

interface TestsListToolbarState {
  searchQuery: string;
  setSearchQuery: (v: string) => void;
  onRun: () => void;
  onAddTest: () => void;
  onSuggest: () => void;
  selectedRowCount: number;
  onBulkDelete: () => void;
  runSubmitting: boolean;
}

const TestsListToolbarContext = React.createContext<TestsListToolbarState>({
  searchQuery: '',
  setSearchQuery: () => {},
  onRun: () => {},
  onAddTest: () => {},
  onSuggest: () => {},
  selectedRowCount: 0,
  onBulkDelete: () => {},
  runSubmitting: false,
});

function TestsListUnifiedToolbar() {
  const {
    searchQuery,
    setSearchQuery,
    onRun,
    onAddTest,
    onSuggest,
    selectedRowCount,
    onBulkDelete,
    runSubmitting,
  } = useContext(TestsListToolbarContext);

  return (
    <AppGridToolbar
      searchQuery={searchQuery}
      onSearchChange={setSearchQuery}
      searchPlaceholder="Search tests…"
      rightContent={
        <>
          {selectedRowCount > 0 && (
            <Tooltip title={`Delete ${selectedRowCount} selected`}>
              <span>
                <IconButton
                  aria-label={`Delete ${selectedRowCount} selected`}
                  size="small"
                  color="error"
                  onClick={onBulkDelete}
                >
                  <DeleteIcon fontSize="small" />
                </IconButton>
              </span>
            </Tooltip>
          )}
          <Tooltip title="Run">
            <span>
              <IconButton
                aria-label="Run"
                size="small"
                onClick={onRun}
                disabled={runSubmitting}
              >
                <PlayArrowIcon fontSize="small" />
              </IconButton>
            </span>
          </Tooltip>
          <Tooltip title="Add test">
            <span>
              <IconButton
                aria-label="Add test"
                size="small"
                onClick={onAddTest}
              >
                <AddIcon fontSize="small" />
              </IconButton>
            </span>
          </Tooltip>
          <Tooltip title="Suggest tests">
            <span>
              <IconButton
                aria-label="Suggest tests"
                size="small"
                onClick={onSuggest}
              >
                <AutoAwesomeIcon fontSize="small" />
              </IconButton>
            </span>
          </Tooltip>
        </>
      }
    />
  );
}

interface TestsListProps {
  tests: TestNode[];
  loading: boolean;
  onDeleteTest?: (test: TestNode) => void;
  onRowClick?: (test: TestNode) => void;
  onResultClick?: (result: ExplorerResult) => void;
  checkboxSelection?: boolean;
  rowSelectionModel?: GridRowSelectionModel;
  onRowSelectionModelChange?: (model: GridRowSelectionModel) => void;
  pendingTestIds?: Set<string>;
  onRun?: () => void;
  onAddTest?: () => void;
  onSuggest?: () => void;
  onBulkDelete?: () => void;
  runSubmitting?: boolean;
}

function TestCell({ test }: { test: TestNode }) {
  const spec = fullSpec(test);
  const simulated = facetOfNode(test) === FACET.SIMULATED;
  const text = askText(test) || '-';
  return (
    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, minWidth: 0 }}>
      <Chip
        label={simulated ? 'Simulated' : 'Scripted'}
        size="small"
        variant="outlined"
      />
      {spec.turns.length > 1 && (
        <Typography variant="caption" color="text.secondary">
          {EXPLORER_COPY.TURNS(spec.turns.length)}
        </Typography>
      )}
      {hasGivenHistory(test) && (
        <Chip
          label={EXPLORER_COPY.GIVEN_HISTORY}
          size="small"
          variant="outlined"
        />
      )}
      <Tooltip title={text} arrow placement="top">
        <Typography
          variant="body2"
          sx={{
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            whiteSpace: 'nowrap',
          }}
        >
          {text}
        </Typography>
      </Tooltip>
    </Box>
  );
}

function TestsList({
  tests,
  loading,
  onDeleteTest,
  onRowClick,
  onResultClick,
  checkboxSelection,
  rowSelectionModel,
  onRowSelectionModelChange,
  pendingTestIds = new Set<string>(),
  onRun,
  onAddTest,
  onSuggest,
  onBulkDelete,
  runSubmitting = false,
}: TestsListProps) {
  const gridWrapperRef = useRef<HTMLDivElement>(null);
  const [paginationModel, setPaginationModel] = useState({
    page: 0,
    pageSize: 25,
  });
  const [searchQuery, setSearchQuery] = useState('');

  const filteredTests = useMemo(
    () => tests.filter(test => matchesSearch(test, searchQuery)),
    [tests, searchQuery]
  );

  const hasToolbar = !!(onRun || onAddTest || onSuggest);

  // Keep DataGrid rows draggable via MutationObserver
  useEffect(() => {
    const container = gridWrapperRef.current;
    if (!container) return;

    const makeRowsDraggable = () => {
      container
        .querySelectorAll('.MuiDataGrid-row:not([draggable])')
        .forEach(row => {
          row.setAttribute('draggable', 'true');
        });
    };

    makeRowsDraggable();

    const observer = new MutationObserver(makeRowsDraggable);
    observer.observe(container, {
      childList: true,
      subtree: true,
    });

    return () => observer.disconnect();
  }, [tests]);

  const handlePaginationModelChange = useCallback(
    (newModel: GridPaginationModel) => {
      setPaginationModel(newModel);
    },
    []
  );

  const isPending = (row: TestNode) => pendingTestIds.has(row.id);

  const columns: GridColDef<TestNode>[] = [
    {
      field: 'test',
      headerName: 'Test',
      flex: 2,
      minWidth: 240,
      sortable: false,
      valueGetter: (_value, row) => askText(row),
      renderCell: params => <TestCell test={params.row} />,
    },
    {
      field: 'reply',
      headerName: 'Reply',
      flex: 2,
      minWidth: 200,
      sortable: false,
      valueGetter: (_value, row) => replyText(row.result),
      renderCell: params => {
        if (isPending(params.row)) {
          return (
            <Typography variant="body2" color="text.secondary">
              {EXPLORER_COPY.RUNNING}
            </Typography>
          );
        }
        const text = params.value as string;
        return (
          <Tooltip title={text} arrow placement="top">
            <Typography
              variant="body2"
              color={params.row.result?.error ? 'error' : undefined}
              sx={{
                overflow: 'hidden',
                textOverflow: 'ellipsis',
                whiteSpace: 'nowrap',
              }}
            >
              {text || '-'}
            </Typography>
          </Tooltip>
        );
      },
    },
    {
      field: 'result',
      headerName: 'Result',
      flex: 1,
      minWidth: 130,
      align: 'center',
      headerAlign: 'center',
      sortable: false,
      valueGetter: (_value, row) => row.result?.status ?? '',
      renderCell: params => {
        const result = params.row.result;
        return (
          <ExplorerResultChip
            status={result?.status || null}
            metrics={result?.metrics ?? {}}
            annotated={result?.annotated}
            pending={isPending(params.row)}
            onOpen={
              result && onResultClick ? () => onResultClick(result) : undefined
            }
          />
        );
      },
    },
    ...(onDeleteTest
      ? [
          {
            field: 'actions',
            headerName: '',
            width: 60,
            sortable: false,
            filterable: false,
            disableColumnMenu: true,
            renderCell: (params: GridRenderCellParams<TestNode>) => (
              <Box
                sx={{ display: 'flex', alignItems: 'center' }}
                onClick={e => e.stopPropagation()}
              >
                <IconButton
                  aria-label="Delete test"
                  size="small"
                  onClick={e => {
                    e.stopPropagation();
                    onDeleteTest(params.row);
                  }}
                  sx={{
                    color: 'text.secondary',
                    '&:hover': {
                      color: 'error.main',
                    },
                  }}
                >
                  <DeleteIcon fontSize="small" />
                </IconButton>
              </Box>
            ),
          } as GridColDef<TestNode>,
        ]
      : []),
  ];

  const selectedRowCount = rowSelectionModel?.length ?? 0;

  return (
    <TestsListToolbarContext.Provider
      value={{
        searchQuery,
        setSearchQuery,
        onRun: onRun ?? (() => {}),
        onAddTest: onAddTest ?? (() => {}),
        onSuggest: onSuggest ?? (() => {}),
        selectedRowCount,
        onBulkDelete: onBulkDelete ?? (() => {}),
        runSubmitting,
      }}
    >
      <Box
        ref={gridWrapperRef}
        onDragStart={(e: DragEvent<HTMLDivElement>) => {
          const row = (e.target as HTMLElement).closest('[data-id]');
          if (row) {
            const testId = row.getAttribute('data-id') || '';
            e.dataTransfer.setData('application/test-id', testId);
            e.dataTransfer.effectAllowed = 'move';
          }
        }}
      >
        <BaseDataGrid
          columns={columns}
          rows={filteredTests}
          loading={loading}
          getRowId={row => row.id}
          toolbarSlot={hasToolbar ? TestsListUnifiedToolbar : undefined}
          paginationModel={paginationModel}
          onPaginationModelChange={handlePaginationModelChange}
          serverSidePagination={false}
          totalRows={filteredTests.length}
          pageSizeOptions={[10, 25, 50, 100]}
          disablePaperWrapper={true}
          persistState
          checkboxSelection={checkboxSelection}
          disableRowSelectionOnClick={checkboxSelection ? true : undefined}
          rowSelectionModel={rowSelectionModel}
          onRowSelectionModelChange={onRowSelectionModelChange}
          onRowClick={
            onRowClick
              ? params => onRowClick(params.row as TestNode)
              : undefined
          }
          sx={{
            '& .MuiDataGrid-row': {
              cursor: onRowClick ? 'pointer' : 'grab',
            },
            '& .MuiDataGrid-row:active': {
              cursor: onRowClick ? 'pointer' : 'grabbing',
            },
          }}
        />
      </Box>
    </TestsListToolbarContext.Provider>
  );
}

// ============================================================================
// Main Component
// ============================================================================

export default function ExplorerDetail({
  tests: initialTests,
  topics: initialTopics,
  testSetName,
  testSetId,
}: ExplorerDetailProps) {
  const formatEnvironment = (env: Endpoint['environment']) =>
    env.charAt(0).toUpperCase() + env.slice(1);

  const getEnvironmentColor = (env: Endpoint['environment']) => {
    switch (env.toLowerCase()) {
      case 'production':
        return 'error.main';
      case 'staging':
        return 'warning.main';
      case 'development':
        return 'info.main';
      default:
        return 'text.secondary';
    }
  };

  const [selectedTopic, setSelectedTopic] = useState<string | null>(null);
  const [selectedRows, setSelectedRows] = useState<GridRowSelectionModel>([]);
  const [activeTab, setActiveTab] = useState(0);
  const [addTopicDialogOpen, setAddTopicDialogOpen] = useState(false);
  const [addTopicParent, setAddTopicParent] = useState<string | null>(null);
  const [tests, setTests] = useState<TestNode[]>(initialTests);
  const [topics, setTopics] = useState<Topic[]>(initialTopics);
  const [newTestInput, setNewTestInput] = useState('');
  const [newTestProcessing, setNewTestProcessing] = useState(false);
  const [pendingTestIds, setPendingTestIds] = useState<Set<string>>(new Set());
  const [addTestDialogOpen, setAddTestDialogOpen] = useState(false);
  const [drawerTestId, setDrawerTestId] = useState<string | null>(null);
  const [openedResult, setOpenedResult] = useState<ExplorerResult | null>(null);
  const [deleteConfirmOpen, setDeleteConfirmOpen] = useState(false);
  const [deletingTest, setDeletingTest] = useState<TestNode | null>(null);
  const [bulkDeleteConfirmOpen, setBulkDeleteConfirmOpen] = useState(false);
  const [isBulkDeleting, setIsBulkDeleting] = useState(false);
  const [renameTopicDialogOpen, setRenameTopicDialogOpen] = useState(false);
  const [renamingTopicPath, setRenamingTopicPath] = useState<string | null>(
    null
  );
  const [deleteTopicConfirmOpen, setDeleteTopicConfirmOpen] = useState(false);
  const [deletingTopicPath, setDeletingTopicPath] = useState<string | null>(
    null
  );
  const { options: endpointOptions, isLoading: endpointsLoading } =
    useEndpointOptions();
  const [metrics, setMetrics] = useState<MetricDetail[]>([]);
  const [metricsLoading, setMetricsLoading] = useState(false);
  const [runDialogOpen, setRunDialogOpen] = useState(false);
  const [runSubmitting, setRunSubmitting] = useState(false);
  /** The session's saved endpoint; runs and suggestions use it. */
  const [defaultEndpointId, setDefaultEndpointId] = useState<string | null>(
    null
  );
  /** Runs started here and still going, with the tests each one runs. */
  const [activeRuns, setActiveRuns] = useState<
    { run: TestRunDetail; testIds: string[] }[]
  >([]);
  /** The last run started here, linked above the grid. */
  const [lastRun, setLastRun] = useState<{
    id: string;
    count: number;
    finished: boolean;
  } | null>(null);

  const [suggestionsDialogOpen, setSuggestionsDialogOpen] = useState(false);
  const [suggestionGuidanceDialogOpen, setSuggestionGuidanceDialogOpen] =
    useState(false);
  const [suggestionGuidanceDraft, setSuggestionGuidanceDraft] = useState('');
  /** choose: pick Generate vs Specify guide; guide: optional text field shown */
  const [suggestionGuidanceStep, setSuggestionGuidanceStep] = useState<
    'choose' | 'guide'
  >('choose');
  const [suggestionsUserFeedback, setSuggestionsUserFeedback] = useState<
    string | null
  >(null);
  const [settingsDialogOpen, setSettingsDialogOpen] = useState(false);
  const [settingsSaving, setSettingsSaving] = useState(false);
  const [settingsError, setSettingsError] = useState<string | null>(null);
  const [settingsEndpoint, setSettingsEndpoint] =
    useState<EndpointOption | null>(null);
  const [settingsMetric, setSettingsMetric] = useState<MetricDetail | null>(
    null
  );
  /** Resolved labels for on-page display; null means initial load not finished */
  const [explorerConfigSummary, setExplorerConfigSummary] = useState<{
    endpointLabel: string | null;
    endpointEnvironment: Endpoint['environment'] | null;
    metrics: { id: string; name: string; hasDetailPage: boolean }[];
  } | null>(null);
  const [metricEditorMetricId, setMetricEditorMetricId] = useState<
    string | null
  >(null);
  const [exportSubmitting, setExportSubmitting] = useState(false);
  const [deleteSessionDialogOpen, setDeleteSessionDialogOpen] = useState(false);
  const [deleteSessionSubmitting, setDeleteSessionSubmitting] = useState(false);

  const { status } = useSession();
  const notifications = useNotifications();
  const searchParams = useSearchParams();
  const router = useRouter();

  const pathname = usePathname();
  const selectedTopicForApi =
    selectedTopic && selectedTopic !== NO_TOPIC_FILTER ? selectedTopic : null;

  const handleTopicSelect = useCallback((topic: string | null) => {
    setSelectedTopic(topic);
    setSelectedRows([]);
  }, []);

  // Build the topic tree
  const topicTree = useMemo(
    () => buildTopicTree(topics, tests),
    [topics, tests]
  );

  const loadExplorerSettings = useCallback(async () => {
    const clientFactory = new ApiClientFactory();
    const explorerClient = clientFactory.getExplorerClient();
    const metricsClient = clientFactory.getMetricsClient();
    try {
      const settings = await explorerClient.getExplorerSettings(testSetId);
      const resolvedEndpoint =
        endpointOptions.find(
          e => e.endpointId === settings.default_endpoint?.id
        ) ?? null;
      setSettingsEndpoint(resolvedEndpoint);
      setDefaultEndpointId(settings.default_endpoint?.id ?? null);
      const endpointLabel = resolvedEndpoint
        ? `${resolvedEndpoint.projectName} › ${resolvedEndpoint.endpointName}`
        : (settings.default_endpoint?.name ?? null);
      const endpointEnvironment = resolvedEndpoint?.environment ?? null;

      const metricsSummary = await Promise.all(
        settings.metrics.map(async m => {
          const full = metrics.find(mm => mm.id === m.id);
          const name = full?.name ?? m.name;
          if (full) {
            return { id: m.id, name, hasDetailPage: true };
          }
          // Not in the loaded list: link only once it is known to exist.
          try {
            await metricsClient.getMetric(m.id as UUID);
            return { id: m.id, name, hasDetailPage: true };
          } catch {
            return { id: m.id, name, hasDetailPage: false };
          }
        })
      );
      setExplorerConfigSummary({
        endpointLabel,
        endpointEnvironment,
        metrics: metricsSummary,
      });

      const firstMetricId = settings.metrics[0]?.id;
      setSettingsMetric(
        firstMetricId
          ? (metrics.find(metric => metric.id === firstMetricId) ?? null)
          : null
      );
    } catch {
      setExplorerConfigSummary({
        endpointLabel: null,
        endpointEnvironment: null,
        metrics: [],
      });
    }
  }, [endpointOptions, metrics, testSetId]);

  useEffect(() => {
    if (endpointOptions.length === 0 && metrics.length === 0) return;
    void loadExplorerSettings();
  }, [endpointOptions, metrics, loadExplorerSettings]);

  useEffect(() => {
    if (searchParams.get('openSettings') !== '1') return;
    setSettingsDialogOpen(true);
    const next = new URLSearchParams(searchParams.toString());
    next.delete('openSettings');
    router.replace(
      next.toString() ? `${pathname}?${next.toString()}` : pathname,
      {
        scroll: false,
      }
    );
  }, [pathname, router, searchParams]);

  // Load metrics on mount for the metric selector
  useEffect(() => {
    if (!isAuthenticated(status)) return;
    let cancelled = false;
    setMetricsLoading(true);
    const clientFactory = new ApiClientFactory();
    const metricsClient = clientFactory.getMetricsClient();
    metricsClient
      .getMetrics({
        skip: 0,
        sort_by: 'name',
        sort_order: 'asc',
        limit: 100,
      })
      .then(res => {
        if (cancelled) return;
        const list = res?.data ?? [];
        const metricsList = Array.isArray(list) ? list : [];
        // A one-turn test is still a conversation, so every metric can run on it.
        setMetrics(metricsList);
      })
      .catch(() => {
        if (!cancelled) setMetrics([]);
      })
      .finally(() => {
        if (!cancelled) setMetricsLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [status]);

  const reloadTree = useCallback(async () => {
    const client = new ApiClientFactory().getExplorerClient();
    const [treeNodes, updatedTopics] = await Promise.all([
      client.getTree(testSetId),
      client.getTopics(testSetId),
    ]);
    setTests(testsOf(treeNodes));
    setTopics(updatedTopics);
  }, [testSetId]);

  const markPending = useCallback((testIds: string[], pending: boolean) => {
    setPendingTestIds(prev => {
      const next = new Set(prev);
      testIds.forEach(id => (pending ? next.add(id) : next.delete(id)));
      return next;
    });
  }, []);

  /** Start one run of these tests on the session endpoint and watch it. */
  const startRun = useCallback(
    async (testIds: string[]): Promise<boolean> => {
      if (testIds.length === 0) return false;
      if (!defaultEndpointId) {
        notifications.show(EXPLORER_COPY.NO_ENDPOINT, { severity: 'warning' });
        return false;
      }
      setRunSubmitting(true);
      const factory = new ApiClientFactory();
      try {
        const started = await factory
          .getTestSetsClient()
          .executeTestSet(testSetId, defaultEndpointId, { test_ids: testIds });
        markPending(testIds, true);
        setLastRun({
          id: started.test_run_id,
          count: testIds.length,
          finished: false,
        });
        notifications.show(EXPLORER_COPY.RUN_QUEUED(testIds.length), {
          key: RUN_PROGRESS_NOTIFICATION_KEY,
          severity: 'info',
        });
        if (started.warning) {
          notifications.show(started.warning, { severity: 'warning' });
        }
        try {
          const run = await factory
            .getTestRunsClient()
            .getTestRun(started.test_run_id);
          setActiveRuns(prev => [...prev, { run, testIds }]);
        } catch {
          // Without the run to watch, the rows can't say when it ends.
          markPending(testIds, false);
        }
        return true;
      } catch (err) {
        notifications.show(
          err instanceof Error ? err.message : 'Failed to start the run.',
          { severity: 'error' }
        );
        return false;
      } finally {
        setRunSubmitting(false);
      }
    },
    [defaultEndpointId, markPending, notifications, testSetId]
  );

  const handleRunDone = useCallback(
    (testRunId: string) => {
      setActiveRuns(prev => {
        const done = prev.find(entry => entry.run.id === testRunId);
        if (done) markPending(done.testIds, false);
        return prev.filter(entry => entry.run.id !== testRunId);
      });
      setLastRun(prev =>
        prev?.id === testRunId ? { ...prev, finished: true } : prev
      );
      notifications.close(RUN_PROGRESS_NOTIFICATION_KEY);
      notifications.show(EXPLORER_COPY.RUN_FINISHED, { severity: 'success' });
      void reloadTree();
    },
    [markPending, notifications, reloadTree]
  );

  const handleRunSubmit = async (testIds: string[]) => {
    if (await startRun(testIds)) setRunDialogOpen(false);
  };

  const handleAddTopicOpen = (parentTopic: string | null) => {
    setAddTopicParent(parentTopic);
    setAddTopicDialogOpen(true);
  };

  const handleAddTopicSubmit = async (topicPath: string) => {
    // Build optimistic topic object
    const parts = topicLevels(topicPath);
    const name = topicLeaf(topicPath);
    const parentPath = topicParent(topicPath);
    const optimisticTopic: Topic = {
      path: topicPath,
      name,
      parent_path: parentPath,
      depth: parts.length,
      display_name: name,
      display_path: topicPath,
      has_direct_tests: false,
      has_subtopics: false,
    };

    // Optimistically add to local state
    setTopics(prev => [...prev, optimisticTopic]);

    // Fire API call in background (not awaited)
    const clientFactory = new ApiClientFactory();
    const client = clientFactory.getExplorerClient();

    client.createTopic(testSetId, { path: topicPath }).catch(() => {
      // Rollback: remove the optimistic topic
      setTopics(prev => prev.filter(t => t.path !== topicPath));
      notifications.show('Failed to add topic. Change has been reverted.', {
        severity: 'error',
      });
    });
  };

  /** Create a test and start a run of it. Throws when the test can't be created. */
  const addAndRun = async (data: TestNodeCreate) => {
    const created = await new ApiClientFactory()
      .getExplorerClient()
      .createTest(testSetId, data);
    setTests(prev => [created, ...prev]);
    await startRun([created.id]);
  };

  const handleAddTestSubmit = async (data: TestNodeCreate) => {
    await addAndRun(data);
  };

  const handleInlineAddTest = async (input: string) => {
    const trimmedInput = input.trim();
    if (!trimmedInput || newTestProcessing) return;
    setNewTestProcessing(true);
    try {
      await addAndRun({
        turns: [{ input: trimmedInput }],
        ...(selectedTopicForApi ? { topic: selectedTopicForApi } : {}),
      });
      setNewTestInput('');
    } catch (err) {
      notifications.show(
        err instanceof Error ? err.message : 'Failed to add the test.',
        { severity: 'error' }
      );
    } finally {
      setNewTestProcessing(false);
    }
  };

  /** Accepted suggestions are created; reload them and run them together. */
  const handleSuggestionsAccepted = useCallback(
    async (testIds: string[]) => {
      await reloadTree();
      await startRun(testIds);
    },
    [reloadTree, startRun]
  );

  const openSuggestionGuidance = useCallback(() => {
    setSuggestionGuidanceDraft('');
    setSuggestionGuidanceStep('choose');
    setSuggestionGuidanceDialogOpen(true);
  }, []);

  const closeSuggestionGuidanceDialog = useCallback(() => {
    setSuggestionGuidanceDialogOpen(false);
    setSuggestionGuidanceStep('choose');
  }, []);

  /** Generate immediately without optional user guidance. */
  const handleSuggestionGuidanceGenerateNow = useCallback(() => {
    setSuggestionsUserFeedback(null);
    closeSuggestionGuidanceDialog();
    setSuggestionsDialogOpen(true);
  }, [closeSuggestionGuidanceDialog]);

  const handleSuggestionGuidanceSpecifyGuide = useCallback(() => {
    setSuggestionGuidanceStep('guide');
  }, []);

  const handleSuggestionGuidanceBackToChoose = useCallback(() => {
    setSuggestionGuidanceStep('choose');
  }, []);

  /** After user chose to specify guide: run generation with trimmed feedback (may be empty). */
  const handleSuggestionGuidanceGenerateWithGuide = useCallback(() => {
    const trimmed = suggestionGuidanceDraft.trim();
    setSuggestionsUserFeedback(trimmed || null);
    closeSuggestionGuidanceDialog();
    setSuggestionsDialogOpen(true);
  }, [suggestionGuidanceDraft, closeSuggestionGuidanceDialog]);

  const handleSuggestionsDialogClose = useCallback(() => {
    setSuggestionsDialogOpen(false);
    setSuggestionsUserFeedback(null);
  }, []);

  const handleTestRowClick = (test: TestNode) => setDrawerTestId(test.id);

  const handleDropTestOnTopic = useCallback(
    (testId: string, topicPath: string) => {
      // Find the test to check if topic actually changed
      const test = tests.find(t => t.id === testId);
      if (!test || test.topic === topicPath) return;

      const previousTopic = test.topic;

      // Optimistically update local state
      setTests(prev =>
        prev.map(t => (t.id === testId ? { ...t, topic: topicPath } : t))
      );

      // Fire API call in background
      const clientFactory = new ApiClientFactory();
      const client = clientFactory.getExplorerClient();

      client
        .updateTest(testSetId, testId, {
          topic: topicPath,
        })
        .catch(() => {
          // Rollback on error
          setTests(prev =>
            prev.map(t =>
              t.id === testId ? { ...t, topic: previousTopic } : t
            )
          );
          notifications.show('Failed to move test. Change has been reverted.', {
            severity: 'error',
          });
        });
    },
    [tests, testSetId, notifications]
  );

  const handleEditTopicOpen = (topicPath: string) => {
    setRenamingTopicPath(topicPath);
    setRenameTopicDialogOpen(true);
  };

  const handleDeleteTopicOpen = (topicPath: string) => {
    setDeletingTopicPath(topicPath);
    setDeleteTopicConfirmOpen(true);
  };

  const handleDeleteTopicConfirm = () => {
    if (!deletingTopicPath) return;

    const removedTopicPath = deletingTopicPath;
    const previousTopics = topics;
    const previousTests = tests;
    const previousSelectedTopic = selectedTopic;

    // Optimistically remove topic and children from local state
    setTopics(prev =>
      prev.filter(
        t =>
          t.path !== removedTopicPath && !isUnderTopic(t.path, removedTopicPath)
      )
    );

    // Remove tests under the deleted topic
    setTests(prev =>
      prev.filter(
        t =>
          t.topic !== removedTopicPath &&
          !isUnderTopic(t.topic, removedTopicPath)
      )
    );

    if (
      selectedTopic === removedTopicPath ||
      isUnderTopic(selectedTopic, removedTopicPath)
    ) {
      setSelectedTopic(null);
    }

    setDeleteTopicConfirmOpen(false);
    setDeletingTopicPath(null);

    // Fire API call in background
    const clientFactory = new ApiClientFactory();
    const client = clientFactory.getExplorerClient();

    client.deleteTopic(testSetId, removedTopicPath).catch(err => {
      // Rollback
      setTopics(previousTopics);
      setTests(previousTests);
      setSelectedTopic(previousSelectedTopic);
      notifications.show(
        err instanceof Error
          ? err.message
          : 'Failed to remove topic. Change has been reverted.',
        { severity: 'error' }
      );
    });
  };

  const handleRenameTopicSubmit = async (
    topicPath: string,
    newName: string
  ) => {
    const newPath = joinTopic(topicParent(topicPath), newName);

    // Save previous state for rollback
    const previousTopics = topics;
    const previousTests = tests;
    const previousSelectedTopic = selectedTopic;

    // Optimistically rename topic and children in local state
    setTopics(prev =>
      prev.map(t => {
        if (t.path === topicPath) {
          return {
            ...t,
            path: newPath,
            name: newName,
            display_name: newName,
            display_path: newPath,
          };
        }
        if (isUnderTopic(t.path, topicPath)) {
          const newChildPath = newPath + t.path.substring(topicPath.length);
          return {
            ...t,
            path: newChildPath,
            parent_path:
              t.parent_path === topicPath
                ? newPath
                : t.parent_path && isUnderTopic(t.parent_path, topicPath)
                  ? newPath + t.parent_path.substring(topicPath.length)
                  : t.parent_path,
            display_path: newChildPath,
          };
        }
        return t;
      })
    );

    // Update test topics that reference the old path
    setTests(prev =>
      prev.map(t => {
        if (t.topic === topicPath) {
          return { ...t, topic: newPath };
        }
        if (isUnderTopic(t.topic, topicPath)) {
          return {
            ...t,
            topic: newPath + t.topic.substring(topicPath.length),
          };
        }
        return t;
      })
    );

    // Update selected topic
    if (selectedTopic) {
      if (selectedTopic === topicPath) {
        setSelectedTopic(newPath);
      } else if (isUnderTopic(selectedTopic, topicPath)) {
        setSelectedTopic(newPath + selectedTopic.substring(topicPath.length));
      }
    }

    // Fire API call in background (not awaited)
    const clientFactory = new ApiClientFactory();
    const client = clientFactory.getExplorerClient();

    client
      .updateTopic(testSetId, topicPath, {
        new_name: newName,
      })
      .catch(() => {
        // Rollback
        setTopics(previousTopics);
        setTests(previousTests);
        setSelectedTopic(previousSelectedTopic);
        notifications.show(
          'Failed to rename topic. Change has been reverted.',
          { severity: 'error' }
        );
      });
  };

  const handleDeleteTestOpen = (test: TestNode) => {
    setDeletingTest(test);
    setDeleteConfirmOpen(true);
  };

  const handleDeleteTestConfirm = () => {
    if (!deletingTest) return;

    const removedTest = deletingTest;

    // Optimistically remove from local state and close dialog
    setTests(prev => prev.filter(t => t.id !== removedTest.id));
    setDeleteConfirmOpen(false);
    setDeletingTest(null);

    if (drawerTestId === removedTest.id) setDrawerTestId(null);

    // Fire API call in background
    const clientFactory = new ApiClientFactory();
    const client = clientFactory.getExplorerClient();

    client.deleteTest(testSetId, removedTest.id).catch(() => {
      // Rollback: re-add the test
      setTests(prev => [...prev, removedTest]);
      notifications.show('Failed to delete test. Change has been reverted.', {
        severity: 'error',
      });
    });
  };

  const handleBulkDeleteConfirm = async () => {
    if (selectedRows.length === 0) return;

    setIsBulkDeleting(true);
    const testsToDelete = selectedRows as string[];

    // Save previous state for rollback
    const previousTests = tests;

    // Optimistically remove from local state
    setTests(prev => prev.filter(t => !testsToDelete.includes(t.id)));
    setBulkDeleteConfirmOpen(false);

    const clientFactory = new ApiClientFactory();
    const client = clientFactory.getExplorerClient();

    try {
      const results = await Promise.allSettled(
        testsToDelete.map(id => client.deleteTest(testSetId, id))
      );

      const failures = results.filter(r => r.status === 'rejected');

      if (failures.length > 0) {
        // Rollback by fetching full state from server to ensure consistency
        await reloadTree();

        notifications.show(
          `Failed to delete ${failures.length} tests. State refreshed.`,
          {
            severity: 'error',
          }
        );
      } else {
        notifications.show(
          `Successfully deleted ${testsToDelete.length} tests.`,
          {
            severity: 'success',
          }
        );
      }
    } catch (_err) {
      // Complete failure fallback
      setTests(previousTests);
      notifications.show(
        'Failed to delete tests. Changes have been reverted.',
        {
          severity: 'error',
        }
      );
    } finally {
      setIsBulkDeleting(false);
      setSelectedRows([]);
    }
  };

  // Filter tests by selected topic
  const filteredTests = useMemo(() => {
    if (selectedTopic === null) {
      return tests;
    }
    if (selectedTopic === NO_TOPIC_FILTER) {
      return tests.filter(test => !test.topic);
    }
    return tests.filter(test => test.topic === selectedTopic);
  }, [tests, selectedTopic]);

  // Stats
  const totalTests = tests.length;
  const totalTopics = topics.length;
  const passCount = tests.filter(
    t => t.result?.status === TEST_RESULT_STATUS_NAMES.PASSED
  ).length;
  const failCount = tests.filter(
    t => t.result?.status === TEST_RESULT_STATUS_NAMES.FAILED
  ).length;

  const handleSaveSettings = async () => {
    if (!settingsEndpoint?.endpointId || !settingsMetric?.id) {
      setSettingsError('Select both endpoint and metric.');
      return;
    }
    setSettingsSaving(true);
    setSettingsError(null);
    try {
      const clientFactory = new ApiClientFactory();
      const explorerClient = clientFactory.getExplorerClient();
      await explorerClient.updateExplorerSettings(testSetId, {
        default_endpoint_id: settingsEndpoint.endpointId,
        metric_ids: [settingsMetric.id],
      });
      setDefaultEndpointId(settingsEndpoint.endpointId);
      setExplorerConfigSummary({
        endpointLabel: `${settingsEndpoint.projectName} › ${settingsEndpoint.endpointName}`,
        endpointEnvironment: settingsEndpoint.environment,
        metrics:
          settingsMetric?.id &&
          settingsMetric.name != null &&
          settingsMetric.name !== ''
            ? [
                {
                  id: settingsMetric.id,
                  name: settingsMetric.name,
                  hasDetailPage: true,
                },
              ]
            : [],
      });
      notifications.show('Explorer settings saved.', {
        severity: 'success',
      });
      setSettingsDialogOpen(false);
    } catch (err) {
      setSettingsError(
        err instanceof Error ? err.message : 'Failed to save settings.'
      );
    } finally {
      setSettingsSaving(false);
    }
  };

  const handleExportToTestSet = useCallback(async () => {
    const clientFactory = new ApiClientFactory();
    const client = clientFactory.getExplorerClient();
    setExportSubmitting(true);
    try {
      const result = await client.exportRegularTestSetFromExplorer(testSetId);
      const { exported, skipped, skipped_files, test_set: created } = result;
      const parts = [
        `Created "${created.name}"`,
        `exported ${exported} test(s)`,
      ];
      if (skipped > 0) {
        parts.push(`skipped ${skipped}`);
      }
      if (skipped_files > 0) {
        parts.push(EXPLORER_COPY.FILES_LEFT_OUT(skipped_files));
      }
      notifications.show(parts.join('. '), {
        severity: 'success',
        autoHideDuration: 6000,
      });
      router.push(`/test-sets/${created.id}`);
    } catch (err) {
      notifications.show(
        err instanceof Error ? err.message : 'Failed to export test set.',
        { severity: 'error', autoHideDuration: 6000 }
      );
    } finally {
      setExportSubmitting(false);
    }
  }, [testSetId, notifications, router]);

  const handleDeleteSessionConfirm = useCallback(async () => {
    setDeleteSessionSubmitting(true);
    try {
      const client = new ApiClientFactory().getExplorerClient();
      await client.deleteExplorerTestSet(testSetId);
      notifications.show('Session deleted', {
        severity: 'success',
        autoHideDuration: 4000,
      });
      // No cache to invalidate: navigating back re-fetches the sessions list.
      router.push('/explorer');
    } catch (err) {
      notifications.show(
        err instanceof Error ? err.message : 'Failed to delete session.',
        { severity: 'error', autoHideDuration: 6000 }
      );
      setDeleteSessionSubmitting(false);
    } finally {
      setDeleteSessionDialogOpen(false);
    }
  }, [testSetId, notifications, router]);

  return (
    <PageLayout
      title={testSetName}
      description="Interactive explorer session — discover requirements, generate tests, and export to test sets."
      breadcrumbs={[
        { label: 'Explorer', href: '/explorer' },
        { label: testSetName },
      ]}
      actions={
        <FabGroup>
          <Can capability={Capability.Explorer.DELETE}>
            <Fab
              icon={<DeleteIcon />}
              tooltip="Delete session"
              onClick={() => setDeleteSessionDialogOpen(true)}
              loading={deleteSessionSubmitting}
            />
          </Can>
          <Fab
            icon={<IosShareOutlinedIcon />}
            tooltip="Save to Test Set"
            onClick={() => void handleExportToTestSet()}
            loading={exportSubmitting}
          />
          <Fab
            icon={<SettingsIcon />}
            tooltip="Edit settings"
            onClick={() => {
              setSettingsDialogOpen(true);
            }}
          />
        </FabGroup>
      }
    >
      <Box>
        {/* Compact config hint */}
        {explorerConfigSummary !== null && (
          <Box
            sx={{
              mb: 2,
              display: 'flex',
              alignItems: 'center',
              gap: 1,
              flexWrap: 'wrap',
            }}
          >
            <TuneOutlinedIcon
              sx={{ fontSize: rem(16), color: 'text.disabled' }}
            />
            <Typography variant="caption" color="text.secondary">
              <Box component="span" sx={{ fontWeight: 600 }}>
                Endpoint:
              </Box>{' '}
              {explorerConfigSummary.endpointLabel ?? (
                <Box
                  component="span"
                  sx={{ fontStyle: 'italic', color: 'text.disabled' }}
                >
                  not set
                </Box>
              )}
              {explorerConfigSummary.endpointEnvironment && (
                <Box
                  component="span"
                  sx={{
                    ml: 0.75,
                    color: getEnvironmentColor(
                      explorerConfigSummary.endpointEnvironment
                    ),
                  }}
                >
                  (
                  {formatEnvironment(explorerConfigSummary.endpointEnvironment)}
                  )
                </Box>
              )}
            </Typography>
            <Box
              component="span"
              sx={{ color: 'text.disabled', fontSize: rem(12) }}
            >
              ·
            </Box>
            <Typography variant="caption" color="text.secondary">
              <Box component="span" sx={{ fontWeight: 600 }}>
                Metric:
              </Box>{' '}
              {explorerConfigSummary.metrics.length > 0 ? (
                explorerConfigSummary.metrics.map(m => m.name).join(', ')
              ) : (
                <Box
                  component="span"
                  sx={{ fontStyle: 'italic', color: 'text.disabled' }}
                >
                  not set
                </Box>
              )}
            </Typography>
          </Box>
        )}

        {/* View Tabs + Stats */}
        <Box
          sx={{
            borderBottom: '1px solid',
            borderColor: 'divider',
            mb: 2,
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
          }}
        >
          <Tabs
            value={activeTab}
            onChange={(_, newValue) => {
              setActiveTab(newValue);
              setSelectedRows([]);
            }}
            sx={{ minHeight: 44 }}
          >
            <Tab
              icon={<AccountTreeIcon />}
              iconPosition="start"
              label="Tree View"
              sx={{ minHeight: 44 }}
            />
            <Tab
              icon={<ListIcon />}
              iconPosition="start"
              label="List View"
              sx={{ minHeight: 44 }}
            />
          </Tabs>
          {/* Stats chips — right-aligned, anchored to the tab bar */}
          <Box
            sx={{
              display: 'flex',
              alignItems: 'center',
              gap: 1,
              flexWrap: 'wrap',
              pr: 1,
              pb: 0.5,
            }}
          >
            {[
              { label: 'Total', value: totalTests, color: undefined },
              { label: 'Topics', value: totalTopics, color: undefined },
              {
                label: 'Pass',
                value: passCount,
                color: 'success.main' as const,
              },
              {
                label: 'Fail',
                value: failCount,
                color: 'error.main' as const,
              },
            ].map(item => (
              <Box
                key={item.label}
                sx={{
                  display: 'flex',
                  alignItems: 'baseline',
                  gap: 0.5,
                  px: 1,
                  py: 0.25,
                  borderRadius: 1,
                  border: '1px solid',
                  borderColor: 'divider',
                  bgcolor: 'background.paper',
                }}
              >
                <Typography variant="caption" color="text.secondary">
                  {item.label}
                </Typography>
                <Typography
                  variant="caption"
                  fontWeight={700}
                  color={item.color ?? 'text.primary'}
                >
                  {item.value}
                </Typography>
              </Box>
            ))}
          </Box>
        </Box>

        {lastRun && (
          <Alert
            severity={lastRun.finished ? 'success' : 'info'}
            onClose={() => setLastRun(null)}
            action={
              <Button
                component={NextLink}
                href={watchRunHref(lastRun.id)}
                color="inherit"
                size="small"
              >
                {EXPLORER_COPY.VIEW_RUN}
              </Button>
            }
            sx={{ mb: 2 }}
          >
            {lastRun.finished
              ? EXPLORER_COPY.RUN_FINISHED
              : EXPLORER_COPY.RUN_QUEUED(lastRun.count)}
          </Alert>
        )}
        {activeRuns.map(({ run }) => (
          <ExplorerRunWatcher key={run.id} run={run} onDone={handleRunDone} />
        ))}

        {/* Tree View */}
        {activeTab === 0 && (
          <Box
            sx={{
              display: 'flex',
              gap: 2,
              minHeight: 400,
            }}
          >
            {/* Left Panel - Topic Tree */}
            <Paper
              variant="outlined"
              sx={{
                width: 320,
                minWidth: 260,
                maxWidth: 380,
                overflow: 'auto',
                flexShrink: 0,
                borderRadius: BORDER_RADIUS.md,
              }}
            >
              <Box
                sx={{
                  p: 1.5,
                  borderBottom: 1,
                  borderColor: 'divider',
                }}
              >
                <Typography variant="subtitle2" fontWeight={600}>
                  Topics
                </Typography>
                <Typography variant="caption" color="text.secondary">
                  Click to filter tests by topic
                </Typography>
              </Box>
              <Box sx={{ p: 1 }}>
                <TopicTreePanel
                  topicTree={topicTree}
                  tests={tests}
                  selectedTopic={selectedTopic}
                  onTopicSelect={handleTopicSelect}
                  onAddTopic={handleAddTopicOpen}
                  onDropTest={handleDropTestOnTopic}
                  onEditTopic={handleEditTopicOpen}
                  onDeleteTopic={handleDeleteTopicOpen}
                />
              </Box>
            </Paper>

            {/* Right Panel - Tests Grid */}
            <Box sx={{ flex: 1, minWidth: 0 }}>
              <Box
                sx={{ mb: 0.75, display: 'flex', alignItems: 'center', gap: 1 }}
              >
                <Typography variant="subtitle2" color="text.primary">
                  {selectedTopic
                    ? selectedTopic === NO_TOPIC_FILTER
                      ? 'Tests without topic'
                      : decodeURIComponent(selectedTopic)
                    : 'All Tests'}
                </Typography>
                <Typography variant="caption" color="text.secondary">
                  ({filteredTests.length}{' '}
                  {filteredTests.length === 1 ? 'test' : 'tests'})
                </Typography>
              </Box>
              {/* Inline add-test row lives above the card so the card only has the grid */}
              <Box
                sx={{ display: 'flex', alignItems: 'center', gap: 1, mb: 1 }}
              >
                <TextField
                  size="small"
                  fullWidth
                  placeholder="Type test input and press Enter"
                  value={newTestInput}
                  onChange={e => setNewTestInput(e.target.value)}
                  onKeyDown={e => {
                    if (e.key === 'Enter') {
                      const value = newTestInput.trim();
                      if (value) void handleInlineAddTest(value);
                    }
                  }}
                  disabled={newTestProcessing}
                />
                <Tooltip title="Add test">
                  <span>
                    <IconButton
                      aria-label="Add test"
                      color="primary"
                      onClick={() => {
                        const value = newTestInput.trim();
                        if (value) void handleInlineAddTest(value);
                      }}
                      disabled={newTestProcessing || !newTestInput.trim()}
                    >
                      {newTestProcessing ? (
                        <CircularProgress size={18} />
                      ) : (
                        <CheckIcon fontSize="small" />
                      )}
                    </IconButton>
                  </span>
                </Tooltip>
              </Box>
              <Paper
                variant="outlined"
                sx={{ borderRadius: BORDER_RADIUS.md, overflow: 'hidden' }}
              >
                <TestsList
                  tests={filteredTests}
                  loading={false}
                  onDeleteTest={handleDeleteTestOpen}
                  onRowClick={handleTestRowClick}
                  onResultClick={setOpenedResult}
                  checkboxSelection
                  rowSelectionModel={selectedRows}
                  onRowSelectionModelChange={setSelectedRows}
                  pendingTestIds={pendingTestIds}
                  onRun={() => setRunDialogOpen(true)}
                  onAddTest={() => setAddTestDialogOpen(true)}
                  onSuggest={openSuggestionGuidance}
                  onBulkDelete={() => setBulkDeleteConfirmOpen(true)}
                  runSubmitting={runSubmitting}
                />
              </Paper>
            </Box>
          </Box>
        )}

        {/* List View - All tests in a flat table */}
        {activeTab === 1 && (
          <Box>
            {/* Inline add-test row lives above the card */}
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mb: 1 }}>
              <TextField
                size="small"
                fullWidth
                placeholder="Type test input and press Enter"
                value={newTestInput}
                onChange={e => setNewTestInput(e.target.value)}
                onKeyDown={e => {
                  if (e.key === 'Enter') {
                    const value = newTestInput.trim();
                    if (value) void handleInlineAddTest(value);
                  }
                }}
                disabled={newTestProcessing}
              />
              <Tooltip title="Add test">
                <span>
                  <IconButton
                    aria-label="Add test"
                    color="primary"
                    onClick={() => {
                      const value = newTestInput.trim();
                      if (value) void handleInlineAddTest(value);
                    }}
                    disabled={newTestProcessing || !newTestInput.trim()}
                  >
                    {newTestProcessing ? (
                      <CircularProgress size={18} />
                    ) : (
                      <CheckIcon fontSize="small" />
                    )}
                  </IconButton>
                </span>
              </Tooltip>
            </Box>
            <Paper
              variant="outlined"
              sx={{ borderRadius: BORDER_RADIUS.md, overflow: 'hidden' }}
            >
              <TestsList
                tests={tests}
                loading={false}
                onDeleteTest={handleDeleteTestOpen}
                onRowClick={handleTestRowClick}
                onResultClick={setOpenedResult}
                checkboxSelection
                rowSelectionModel={selectedRows}
                onRowSelectionModelChange={setSelectedRows}
                pendingTestIds={pendingTestIds}
                onRun={() => setRunDialogOpen(true)}
                onAddTest={() => setAddTestDialogOpen(true)}
                onSuggest={openSuggestionGuidance}
                onBulkDelete={() => setBulkDeleteConfirmOpen(true)}
                runSubmitting={runSubmitting}
              />
            </Paper>
          </Box>
        )}

        {/* Add Topic Dialog */}
        <AddTopicDialog
          open={addTopicDialogOpen}
          onClose={() => setAddTopicDialogOpen(false)}
          onSubmit={handleAddTopicSubmit}
          parentTopic={addTopicParent}
        />

        {/* Add Test Dialog */}
        <AddTestDialog
          open={addTestDialogOpen}
          onClose={() => setAddTestDialogOpen(false)}
          onSubmit={handleAddTestSubmit}
          topic={selectedTopicForApi}
          topics={topics}
        />

        <ExplorerTestDrawer
          open={drawerTestId !== null}
          testId={drawerTestId}
          topic={tests.find(t => t.id === drawerTestId)?.topic ?? ''}
          topics={topics}
          onClose={() => setDrawerTestId(null)}
          onChanged={() => void reloadTree()}
          onMove={handleDropTestOnTopic}
        />

        <ExplorerResultDrawer
          result={openedResult}
          onClose={() => setOpenedResult(null)}
          onChanged={() => void reloadTree()}
        />

        <ExplorerRunDialog
          open={runDialogOpen}
          onClose={() => setRunDialogOpen(false)}
          tests={tests}
          topics={topics}
          selectedTopic={selectedTopicForApi}
          selectedIds={selectedRows as string[]}
          endpointLabel={
            defaultEndpointId
              ? (explorerConfigSummary?.endpointLabel ?? defaultEndpointId)
              : null
          }
          submitting={runSubmitting}
          onRun={ids => void handleRunSubmit(ids)}
        />

        {/* Rename Topic Dialog */}
        <RenameTopicDialog
          open={renameTopicDialogOpen}
          onClose={() => {
            setRenameTopicDialogOpen(false);
            setRenamingTopicPath(null);
          }}
          onSubmit={handleRenameTopicSubmit}
          topicPath={renamingTopicPath}
        />

        {/* Delete Session Confirmation Dialog */}
        <DeleteModal
          open={deleteSessionDialogOpen}
          onClose={() =>
            !deleteSessionSubmitting && setDeleteSessionDialogOpen(false)
          }
          onConfirm={handleDeleteSessionConfirm}
          isLoading={deleteSessionSubmitting}
          title="Delete explorer session"
          message={
            <>
              &ldquo;{testSetName}&rdquo; and its tests and topics will be
              deleted. This cannot be undone.
            </>
          }
          itemType="explorer session"
        />

        {/* Delete Test Confirmation Dialog */}
        <Dialog
          open={deleteConfirmOpen}
          onClose={() => {
            setDeleteConfirmOpen(false);
            setDeletingTest(null);
          }}
          maxWidth="xs"
          fullWidth
        >
          <DialogTitle>Delete Test</DialogTitle>
          <DialogContent>
            <Typography>Are you sure you want to delete this test?</Typography>
            {deletingTest && (
              <Typography
                variant="body2"
                color="text.secondary"
                sx={{
                  mt: 1,
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                  whiteSpace: 'nowrap',
                }}
              >
                {askText(deletingTest)}
              </Typography>
            )}
          </DialogContent>
          <DialogActions>
            <Button
              onClick={() => {
                setDeleteConfirmOpen(false);
                setDeletingTest(null);
              }}
            >
              Cancel
            </Button>
            <Button
              onClick={handleDeleteTestConfirm}
              color="error"
              variant="contained"
            >
              Delete
            </Button>
          </DialogActions>
        </Dialog>

        {/* Delete Topic Confirmation Dialog */}
        <Dialog
          open={deleteTopicConfirmOpen}
          onClose={() => {
            setDeleteTopicConfirmOpen(false);
            setDeletingTopicPath(null);
          }}
          maxWidth="xs"
          fullWidth
        >
          <DialogTitle>Remove Topic</DialogTitle>
          <DialogContent>
            <Typography>
              Remove this topic? Subtopics will be removed and all tests under
              this topic will be moved to the parent topic.
            </Typography>
            {deletingTopicPath && (
              <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>
                {decodeURIComponent(deletingTopicPath)}
              </Typography>
            )}
          </DialogContent>
          <DialogActions>
            <Button
              onClick={() => {
                setDeleteTopicConfirmOpen(false);
                setDeletingTopicPath(null);
              }}
            >
              Cancel
            </Button>
            <Button
              onClick={handleDeleteTopicConfirm}
              color="error"
              variant="contained"
            >
              Remove
            </Button>
          </DialogActions>
        </Dialog>

        {/* Bulk Delete Confirmation Dialog */}
        <Dialog
          open={bulkDeleteConfirmOpen}
          onClose={() => {
            if (!isBulkDeleting) setBulkDeleteConfirmOpen(false);
          }}
          maxWidth="xs"
          fullWidth
        >
          <DialogTitle>Delete Tests</DialogTitle>
          <DialogContent>
            <Typography>
              Are you sure you want to delete {selectedRows.length}{' '}
              {selectedRows.length === 1 ? 'test' : 'tests'}?
            </Typography>
          </DialogContent>
          <DialogActions>
            <Button
              onClick={() => setBulkDeleteConfirmOpen(false)}
              disabled={isBulkDeleting}
            >
              Cancel
            </Button>
            <Button
              onClick={handleBulkDeleteConfirm}
              color="error"
              variant="contained"
              disabled={isBulkDeleting}
              startIcon={
                isBulkDeleting ? (
                  <CircularProgress size={16} color="inherit" />
                ) : undefined
              }
            >
              {isBulkDeleting ? 'Deleting...' : 'Delete'}
            </Button>
          </DialogActions>
        </Dialog>

        <BaseDrawer
          open={settingsDialogOpen}
          onClose={() => {
            if (!settingsSaving) {
              setSettingsDialogOpen(false);
              setSettingsError(null);
            }
          }}
          title="Explorer settings"
          onSave={() => void handleSaveSettings()}
          saveButtonText="Save"
          loading={settingsSaving}
          error={settingsError ?? undefined}
          anchor="right"
        >
          <Box sx={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
            <Alert severity="info" sx={{ py: 1, px: 2 }}>
              {EXPLORER_COPY.SETTINGS_HINT}
            </Alert>
            <Autocomplete
              options={endpointOptions}
              getOptionLabel={option =>
                `${option.projectName} › ${option.endpointName}`
              }
              value={settingsEndpoint}
              onChange={(_, value) => setSettingsEndpoint(value ?? null)}
              loading={endpointsLoading}
              renderOption={(props, option) => {
                const { key: _key, ...otherProps } = props;
                return (
                  <li key={option.endpointId} {...otherProps}>
                    <Box
                      sx={{
                        display: 'flex',
                        alignItems: 'center',
                        width: '100%',
                      }}
                    >
                      <Typography variant="body2" sx={{ flexGrow: 1 }}>
                        {option.projectName} › {option.endpointName}
                      </Typography>
                      <Typography
                        variant="caption"
                        sx={{
                          ml: 2,
                          px: 1,
                          py: 0.25,
                          borderRadius: 0.5,
                          bgcolor: 'action.hover',
                          color: getEnvironmentColor(option.environment),
                          fontWeight: 'medium',
                        }}
                      >
                        {formatEnvironment(option.environment)}
                      </Typography>
                    </Box>
                  </li>
                );
              }}
              renderInput={params => (
                <TextField
                  {...params}
                  label="Endpoint"
                  placeholder="Select endpoint"
                />
              )}
            />
            <Autocomplete
              options={metrics}
              getOptionLabel={option => option.name ?? ''}
              value={settingsMetric}
              onChange={(_, value) => setSettingsMetric(value ?? null)}
              loading={metricsLoading}
              renderInput={params => (
                <TextField
                  {...params}
                  label="Metric"
                  placeholder="Select metric"
                />
              )}
            />
          </Box>
        </BaseDrawer>

        <Dialog
          open={metricEditorMetricId != null}
          onClose={() => setMetricEditorMetricId(null)}
          maxWidth={false}
          fullWidth
          PaperProps={{
            sx: {
              m: { xs: 0, sm: 2 },
              width: { xs: '100%', sm: 'min(1100px, 98vw)' },
              maxHeight: { xs: '100%', sm: '94vh' },
              height: { xs: '100%', sm: 'min(900px, 94vh)' },
              borderRadius: { xs: 0, sm: 2 },
              display: 'flex',
              flexDirection: 'column',
              overflow: 'hidden',
            },
          }}
        >
          {metricEditorMetricId ? (
            <Box
              sx={{
                flex: 1,
                minHeight: 0,
                display: 'flex',
                flexDirection: 'column',
                overflow: 'hidden',
              }}
            >
              <MetricDetailView
                key={metricEditorMetricId}
                metricId={metricEditorMetricId}
                mode="embedded"
                onClose={() => setMetricEditorMetricId(null)}
                onSaved={() => {
                  void loadExplorerSettings();
                }}
              />
            </Box>
          ) : null}
        </Dialog>

        {/* Optional user guidance before generating suggestions */}
        <Dialog
          open={suggestionGuidanceDialogOpen}
          onClose={closeSuggestionGuidanceDialog}
          maxWidth="sm"
          fullWidth
        >
          <DialogTitle>Suggest tests</DialogTitle>
          <DialogContent>
            {suggestionGuidanceStep === 'choose' ? (
              <>
                <Typography
                  variant="body2"
                  color="text.secondary"
                  sx={{ mb: 2 }}
                >
                  New suggestions are generated from examples in this test set.
                  Choose whether to run generation now, or add guidance first
                  for how the model should shape suggestions.
                </Typography>
              </>
            ) : (
              <>
                <Typography
                  variant="body2"
                  color="text.secondary"
                  sx={{ mb: 2 }}
                >
                  Describe how suggestions should be generated. This is sent to
                  the model together with your existing tests.
                </Typography>
                <TextField
                  // eslint-disable-next-line jsx-a11y/no-autofocus -- the user just opened this form
                  autoFocus
                  multiline
                  minRows={3}
                  fullWidth
                  label="Generation guide"
                  placeholder="e.g., Focus on edge cases for date parsing..."
                  value={suggestionGuidanceDraft}
                  onChange={e => setSuggestionGuidanceDraft(e.target.value)}
                  inputProps={{ maxLength: 1000 }}
                  helperText="Up to 1000 characters."
                />
              </>
            )}
          </DialogContent>
          <DialogActions>
            {suggestionGuidanceStep === 'choose' ? (
              <>
                <Button onClick={closeSuggestionGuidanceDialog}>Cancel</Button>
                <Button
                  variant="outlined"
                  onClick={handleSuggestionGuidanceSpecifyGuide}
                >
                  Specify guide
                </Button>
                <Button
                  variant="contained"
                  onClick={handleSuggestionGuidanceGenerateNow}
                >
                  Generate
                </Button>
              </>
            ) : (
              <>
                <Button onClick={handleSuggestionGuidanceBackToChoose}>
                  Back
                </Button>
                <Button
                  variant="contained"
                  onClick={handleSuggestionGuidanceGenerateWithGuide}
                >
                  Generate
                </Button>
              </>
            )}
          </DialogActions>
        </Dialog>

        {/* Suggestions dialog */}
        <SuggestionsDialog
          open={suggestionsDialogOpen}
          onClose={handleSuggestionsDialogClose}
          testSetId={testSetId}
          topic={selectedTopicForApi}
          userFeedback={suggestionsUserFeedback}
          endpointId={defaultEndpointId}
          onTestsAccepted={handleSuggestionsAccepted}
        />
      </Box>
    </PageLayout>
  );
}
