'use client';

import React, { useState, useCallback } from 'react';
import { Box } from '@mui/material';
import UploadIcon from '@mui/icons-material/Upload';
import DeleteOutlineIcon from '@mui/icons-material/DeleteOutline';
import { PageLayout } from '@/components/layout/PageLayout';
import { Fab, FabGroup } from '@/components/common/Fab';
import { Can, useCan } from '@/components/common/Can';
import { Capability } from '@/constants/capabilities';
import CloudDownloadIcon from '@mui/icons-material/CloudDownload';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { useBulkActionsBridge } from '@/hooks/useBulkActionsBridge';
import SourcesGrid from './SourcesGrid';
import UploadSourceDrawer from './UploadSourceDrawer';
import ToolImportDrawer from './ToolImportDrawer';
import type { Source } from '@/utils/api-client/interfaces/source';
import { rem } from '@/styles/theme-constants';
import { PAGE_HEADERS } from '@/constants/page-headers';
import { usePageAuthGate } from '@/hooks/usePageAuthGate';
import { sourcesList } from './list';

interface KnowledgeClientWrapperProps {
  /** Server-fetched first page — when present, skips the initial client fetch. */
  initialData?: Source[];
  initialTotalCount?: number;
}

export default function KnowledgeClientWrapper({
  initialData,
  initialTotalCount,
}: KnowledgeClientWrapperProps) {
  const gate = usePageAuthGate(sourcesList);
  const canCreateSource = useCan(Capability.Source.CREATE);
  const [uploadDrawerOpen, setUploadDrawerOpen] = useState(false);
  const [toolImportDrawerOpen, setToolImportDrawerOpen] = useState(false);
  const [refreshTrigger, setRefreshTrigger] = useState(0);
  const { bulkActionsVisible, onBulkDelete, handleBulkActionsChange } =
    useBulkActionsBridge();

  useDocumentTitle('Knowledge');

  const handleUploadSuccess = useCallback(() => {
    setUploadDrawerOpen(false);
    setRefreshTrigger(prev => prev + 1);
  }, []);

  const handleMcpImportSuccess = useCallback(() => {
    setToolImportDrawerOpen(false);
    setRefreshTrigger(prev => prev + 1);
  }, []);

  if (!gate.ready) return gate.node;

  return (
    <>
      <PageLayout
        title={PAGE_HEADERS.knowledge.title}
        description={PAGE_HEADERS.knowledge.description}
        breadcrumbs={[]}
        actions={
          <FabGroup>
            {bulkActionsVisible && (
              <Can capability={Capability.Source.DELETE}>
                <Fab
                  icon={<DeleteOutlineIcon sx={{ fontSize: rem(28) }} />}
                  tooltip="Delete Sources"
                  aria-label="Delete Sources"
                  onClick={onBulkDelete}
                  sx={{
                    bgcolor: 'error.main',
                    '&:hover': { bgcolor: 'error.dark' },
                  }}
                />
              </Can>
            )}
            <Can capability={Capability.Source.CREATE}>
              <Fab
                icon={<UploadIcon />}
                tooltip="Upload Source"
                aria-label="Upload Source"
                onClick={() => setUploadDrawerOpen(true)}
              />
            </Can>
            <Can capability={Capability.Source.CREATE}>
              <Fab
                icon={<CloudDownloadIcon />}
                tooltip="Import from Tool"
                aria-label="Import from Tool"
                onClick={() => setToolImportDrawerOpen(true)}
              />
            </Can>
          </FabGroup>
        }
      >
        <Box sx={{ mt: 2, mb: 2 }}>
          <SourcesGrid
            canCreate={canCreateSource}
            onCreateClick={() => setUploadDrawerOpen(true)}
            onImportClick={() => setToolImportDrawerOpen(true)}
            onBulkActionsChange={handleBulkActionsChange}
            initialData={initialData}
            initialTotalCount={initialTotalCount}
            refreshTrigger={refreshTrigger}
          />
        </Box>
      </PageLayout>

      <UploadSourceDrawer
        open={uploadDrawerOpen}
        onClose={() => setUploadDrawerOpen(false)}
        onSuccess={handleUploadSuccess}
      />

      <ToolImportDrawer
        open={toolImportDrawerOpen}
        onClose={() => setToolImportDrawerOpen(false)}
        onSuccess={handleMcpImportSuccess}
      />
    </>
  );
}
