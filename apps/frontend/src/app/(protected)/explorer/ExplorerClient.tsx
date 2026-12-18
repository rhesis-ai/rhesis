'use client';

import * as React from 'react';
import { useRouter } from 'next/navigation';
import Box from '@mui/material/Box';
import FileUploadIcon from '@mui/icons-material/FileUploadOutlined';
import DeleteOutlineIcon from '@mui/icons-material/DeleteOutline';
import IosShareOutlinedIcon from '@mui/icons-material/IosShareOutlined';
import { PageLayout } from '@/components/layout/PageLayout';
import { Fab, FabAddIcon, FabGroup } from '@/components/common/Fab';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { Can, useCan } from '@/components/common/Can';
import { usePageAuthGate } from '@/hooks/usePageAuthGate';
import { PAGE_HEADERS } from '@/constants/page-headers';
import { Capability } from '@/constants/capabilities';
import { useNotifications } from '@/components/common/NotificationContext';
import type {
  ExplorerTestSetDetail,
  ImportExplorerTestSetResponse,
} from '@/utils/api-client/interfaces/explorer';
import ExplorerGrid, {
  type ExplorerBulkActionsState,
} from './components/ExplorerGrid';
import ExplorerCreateDrawer from './components/ExplorerCreateDrawer';
import { explorerList } from './components/list';
import ImportExplorerTestSetDialog from './components/ImportExplorerTestSetDialog';
import { rem } from '@/styles/theme-constants';
import { EXPLORER_COPY } from './[identifier]/components/explorer-tests';

interface ExplorerClientProps {
  /** Server-fetched first page — when present, skips the initial client fetch. */
  initialData?: ExplorerTestSetDetail[];
  initialTotalCount?: number;
}

const HIDDEN_BULK_ACTIONS: ExplorerBulkActionsState = {
  visible: false,
  onDelete: () => {},
  onSave: () => {},
  saveDisabled: true,
};

export default function ExplorerClient({
  initialData,
  initialTotalCount,
}: ExplorerClientProps) {
  const router = useRouter();
  const notifications = useNotifications();

  const [createDialogOpen, setCreateDialogOpen] = React.useState(false);
  const [importDialogOpen, setImportDialogOpen] = React.useState(false);
  const [refreshTrigger, setRefreshTrigger] = React.useState(0);
  const [bulkActions, setBulkActions] =
    React.useState<ExplorerBulkActionsState>(HIDDEN_BULK_ACTIONS);

  useDocumentTitle('Explorer');

  const canCreateSession = useCan(Capability.Explorer.CREATE);
  const gate = usePageAuthGate(explorerList);

  const bumpRefresh = React.useCallback(
    () => setRefreshTrigger(prev => prev + 1),
    []
  );

  const handleImportedExplorerSet = React.useCallback(
    (result: ImportExplorerTestSetResponse) => {
      const { imported, skipped, skipped_files, test_set: created } = result;
      const parts = [`Imported ${imported} test(s)`];
      if (skipped > 0) {
        parts.push(`skipped ${skipped}`);
      }
      if (skipped_files > 0) {
        parts.push(EXPLORER_COPY.FILES_LEFT_OUT(skipped_files));
      }
      notifications.show(parts.join(', '), {
        severity: 'success',
        autoHideDuration: 5000,
      });
      setImportDialogOpen(false);
      bumpRefresh();
      router.push(`/explorer/${created.id}?openSettings=1`);
    },
    [bumpRefresh, notifications, router]
  );

  if (!gate.ready) return gate.node;

  return (
    <>
      <PageLayout
        title={PAGE_HEADERS.explorer.title}
        description={PAGE_HEADERS.explorer.description}
        breadcrumbs={[]}
        actions={
          <FabGroup>
            {bulkActions.visible && !bulkActions.saveDisabled && (
              <Fab
                icon={<IosShareOutlinedIcon />}
                tooltip="Save to Test Set"
                aria-label="Save to Test Set"
                onClick={bulkActions.onSave}
              />
            )}
            {bulkActions.visible && (
              <Can capability={Capability.Explorer.DELETE}>
                <Fab
                  icon={<DeleteOutlineIcon sx={{ fontSize: rem(28) }} />}
                  tooltip="Delete sessions"
                  aria-label="Delete sessions"
                  onClick={bulkActions.onDelete}
                  sx={{
                    bgcolor: 'error.main',
                    '&:hover': { bgcolor: 'error.dark' },
                  }}
                />
              </Can>
            )}
            <Can capability={Capability.Explorer.CREATE}>
              <Fab
                icon={<FileUploadIcon />}
                tooltip="Load test set"
                onClick={() => setImportDialogOpen(true)}
              />
              <Fab
                icon={<FabAddIcon />}
                tooltip="New session"
                onClick={() => setCreateDialogOpen(true)}
              />
            </Can>
          </FabGroup>
        }
      >
        <Box sx={{ mt: 2, mb: 2 }}>
          <ExplorerGrid
            canCreate={canCreateSession}
            onCreateClick={() => setCreateDialogOpen(true)}
            onBulkActionsChange={setBulkActions}
            refreshTrigger={refreshTrigger}
            initialData={initialData}
            initialTotalCount={initialTotalCount}
          />
        </Box>
      </PageLayout>

      <ExplorerCreateDrawer
        open={createDialogOpen}
        onClose={() => setCreateDialogOpen(false)}
        onCreated={bumpRefresh}
        onNavigateToSession={sessionId => {
          router.push(`/explorer/${sessionId}?openSettings=1`);
        }}
      />

      <ImportExplorerTestSetDialog
        open={importDialogOpen}
        onClose={() => setImportDialogOpen(false)}
        onImported={handleImportedExplorerSet}
      />
    </>
  );
}
