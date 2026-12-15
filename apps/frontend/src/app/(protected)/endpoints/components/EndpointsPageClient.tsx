'use client';

import * as React from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import Box from '@mui/material/Box';
import DeleteOutlineIcon from '@mui/icons-material/DeleteOutline';
import { PageLayout } from '@/components/layout/PageLayout';
import { Fab, FabAddIcon, FabGroup } from '@/components/common/Fab';
import { useBulkActionsBridge } from '@/hooks/useBulkActionsBridge';
import EndpointsGrid from './EndpointsGrid';
import EndpointCreateDrawer from './EndpointCreateDrawer';
import EndpointTypeMenu from './EndpointTypeMenu';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';
import { Can, useCan } from '@/components/common/Can';
import { Capability } from '@/constants/capabilities';
import { useInvalidateUsage } from '@/hooks/useInvalidateUsage';
import type { Endpoint } from '@/utils/api-client/interfaces/endpoint';
import { rem } from '@/styles/theme-constants';
import { PAGE_HEADERS } from '@/constants/page-headers';
import { useSkeletonMode } from '@/components/loading/SkeletonMode';
import { usePageAuthGate } from '@/hooks/usePageAuthGate';
import { endpointsList } from './list';

interface EndpointsPageClientProps {
  /** Server-fetched first page — when present, skips the initial client fetch. */
  initialData?: Endpoint[];
  initialTotalCount?: number;
}

export default function EndpointsPageClient({
  initialData,
  initialTotalCount = 0,
}: EndpointsPageClientProps) {
  const router = useRouter();
  const searchParams = useSearchParams();
  const skeleton = useSkeletonMode();
  const gate = usePageAuthGate(endpointsList);
  const canCreate = useCan(Capability.Endpoint.CREATE);
  const [createDrawerOpen, setCreateDrawerOpen] = React.useState(false);
  const [createProjectId, setCreateProjectId] = React.useState<
    string | undefined
  >();
  const [refreshTrigger, setRefreshTrigger] = React.useState(0);
  const [typeMenuAnchor, setTypeMenuAnchor] =
    React.useState<HTMLElement | null>(null);
  const { bulkActionsVisible, onBulkDelete, handleBulkActionsChange } =
    useBulkActionsBridge();

  useDocumentTitle('Endpoints');

  React.useEffect(() => {
    // The loading view leaves ?create=1 for the real page to act on.
    if (skeleton || searchParams.get('create') !== '1') return;

    const projectId = searchParams.get('projectId') ?? undefined;
    setCreateProjectId(projectId || undefined);
    setCreateDrawerOpen(true);
    router.replace('/endpoints', { scroll: false });
  }, [skeleton, searchParams, router]);

  const handleCreate = React.useCallback(() => {
    setCreateProjectId(undefined);
    setCreateDrawerOpen(true);
  }, []);

  const invalidateUsage = useInvalidateUsage();

  const handleCreateSuccess = React.useCallback(() => {
    setCreateDrawerOpen(false);
    setCreateProjectId(undefined);
    setRefreshTrigger(prev => prev + 1);
    // Endpoints are a stock resource, so the cached /usage count is now stale.
    invalidateUsage();
  }, [invalidateUsage]);

  if (!gate.ready) return gate.node;

  return (
    <>
      <PageLayout
        title={PAGE_HEADERS.endpoints.title}
        description={PAGE_HEADERS.endpoints.description}
        breadcrumbs={[]}
        actions={
          <FabGroup>
            {bulkActionsVisible && (
              <Can capability={Capability.Endpoint.DELETE}>
                <Fab
                  icon={<DeleteOutlineIcon sx={{ fontSize: rem(28) }} />}
                  tooltip="Delete Endpoints"
                  aria-label="Delete Endpoints"
                  onClick={onBulkDelete}
                  sx={{
                    bgcolor: 'error.main',
                    '&:hover': { bgcolor: 'error.dark' },
                  }}
                />
              </Can>
            )}
            <Can capability={Capability.Endpoint.CREATE}>
              <Fab
                icon={<FabAddIcon />}
                tooltip="New Endpoint"
                onClick={e => setTypeMenuAnchor(e.currentTarget)}
                data-tour="create-endpoint-button"
              />
              <EndpointTypeMenu
                anchorEl={typeMenuAnchor}
                onClose={() => setTypeMenuAnchor(null)}
                onCreateRest={handleCreate}
              />
            </Can>
          </FabGroup>
        }
      >
        <Box sx={{ mt: 2, mb: 2 }}>
          <EndpointsGrid
            canCreate={canCreate}
            onCreateClick={handleCreate}
            onBulkActionsChange={handleBulkActionsChange}
            initialData={initialData}
            initialTotalCount={initialTotalCount}
            refreshTrigger={refreshTrigger}
          />
        </Box>
      </PageLayout>

      <EndpointCreateDrawer
        open={createDrawerOpen}
        onClose={() => {
          setCreateDrawerOpen(false);
          setCreateProjectId(undefined);
        }}
        onCreated={handleCreateSuccess}
        projectId={createProjectId}
      />
    </>
  );
}
