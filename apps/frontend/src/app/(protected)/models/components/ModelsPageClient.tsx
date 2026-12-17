'use client';

import React, { useState, useEffect, useCallback } from 'react';
import { Box, Alert, CircularProgress, Typography } from '@mui/material';
import Menu from '@mui/material/Menu';
import MenuItem from '@mui/material/MenuItem';
import { PageLayout } from '@/components/layout/PageLayout';
import { Fab, FabAddIcon, FabGroup } from '@/components/common/Fab';
import GridToolbar, {
  ToolbarPillTabs,
  directoryToolbarProps,
} from '@/components/common/GridToolbar';
import { useSession } from 'next-auth/react';
import { useQueryClient } from '@tanstack/react-query';
import { userSettingsKeys } from '@/constants/query-keys';
import { fetchUserSettings } from '@/hooks/useUserSettings';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import { useOrganization } from '@/contexts/OrganizationContext';
import { Model, ModelCreate } from '@/utils/api-client/interfaces/model';
import { TypeLookup } from '@/utils/api-client/interfaces/type-lookup';
import { UserSettings } from '@/utils/api-client/interfaces/user';
import type { Status } from '@/utils/api-client/interfaces/status';
import { DeleteModal } from '@/components/common/DeleteModal';
import { UUID } from 'crypto';
import VpnKeyIcon from '@mui/icons-material/VpnKey';
import {
  ConnectedModelCard,
  ConnectedModelCardPlaceholders,
  PlatformKeyDrawer,
} from '.';
import { useSkeletonMode } from '@/components/loading/SkeletonMode';
import { ModelConnectionDrawer } from './ModelConnectionDrawer';
import CloudLinkPrompt from './CloudLinkPrompt';
import ModelFilterDrawer, {
  EMPTY_MODEL_FILTERS,
  hasActiveModelFilters,
  countActiveModelFilters,
  type ModelFilters,
} from './ModelFilterDrawer';
import { filterUniqueValidOptions } from '@/components/common/BaseDrawer';
import PolyphemusAccessModal from '@/components/common/PolyphemusAccessModal';
import { Can, useCan } from '@/components/common/Can';
import { usePageAuthGate } from '@/hooks/usePageAuthGate';
import { Capability } from '@/constants/capabilities';
import { type ValidationStatus } from '../types';
import { isAuthenticated } from '@/hooks/useIsAuthenticated';
import {
  useEmbeddingsEnabled,
  useRefreshFeatures,
  useRhesisKeyEnabled,
} from '@/contexts/FeaturesContext';
import {
  MODEL_TYPES,
  PROVIDER_TYPE_LOOKUP_FILTER,
  type ModelType,
} from '@/constants/model-types';
import { useCreateModel } from '@/hooks/useCreateModel';
import { PAGE_HEADERS, modelsDescription } from '@/constants/page-headers';

type ModelTypeFilter = 'all' | 'language' | 'embedding';

/** Everything the first paint needs, fetched together on the server. */
export interface ModelsPageInitialData {
  models: Model[];
  providerTypes: TypeLookup[];
  userSettings: UserSettings | null;
  statuses: Status[] | null;
}

interface ModelsPageClientProps {
  /** Server-fetched data -- when present, skips the initial client fetch. */
  initialData?: ModelsPageInitialData;
}

export default function ModelsPageClient({
  initialData,
}: ModelsPageClientProps) {
  const { data: session, status } = useSession();
  // As the route's loading view: no fetches, cards drawn as placeholders.
  const skeleton = useSkeletonMode();
  const queryClient = useQueryClient();
  const rhesisKeyEnabled = useRhesisKeyEnabled();
  const embeddingsEnabled = useEmbeddingsEnabled();
  // Model readiness rides on `GET /features`, so every change to the models
  // or the defaults refetches it.
  const refreshFeatures = useRefreshFeatures();
  const createModel = useCreateModel();
  const userScope = session?.user?.id ?? '';
  const gate = usePageAuthGate({
    capability: Capability.Model.READ,
    resource: 'models',
    title: PAGE_HEADERS.models.title,
    description: modelsDescription(embeddingsEnabled),
  });
  const canEditModel = useCan(Capability.Model.UPDATE);
  const canDeleteModel = useCan(Capability.Model.DELETE);

  const [connectedModels, setConnectedModels] = useState<Model[]>(
    initialData?.models ?? []
  );
  const [providerTypes, setProviderTypes] = useState<TypeLookup[]>(
    initialData?.providerTypes ?? []
  );
  const [userSettings, setUserSettings] = useState<UserSettings | null>(
    initialData?.userSettings ?? null
  );
  const [loading, setLoading] = useState(initialData === undefined);
  const [error, setError] = useState<string | null>(null);
  const [modelValidationStatus, setModelValidationStatus] = useState<
    Map<string, ValidationStatus>
  >(new Map());
  const [addModelDrawerOpen, setAddModelDrawerOpen] = useState(false);
  const [modelToEdit, setModelToEdit] = useState<Model | null>(null);
  const [deleteDialogOpen, setDeleteDialogOpen] = useState(false);
  const [modelToDelete, setModelToDelete] = useState<Model | null>(null);
  const [selectedModelType, setSelectedModelType] = useState<ModelType>(
    MODEL_TYPES.LANGUAGE
  );
  const [polyphemusModalOpen, setPolyphemusModalOpen] = useState(false);
  const [platformKeyDrawerOpen, setPlatformKeyDrawerOpen] = useState(false);
  const { organization } = useOrganization();

  // Toolbar state
  const [searchQuery, setSearchQuery] = useState('');
  const [modelTypeFilter, setModelTypeFilter] =
    useState<ModelTypeFilter>('all');
  const [filterDrawerOpen, setFilterDrawerOpen] = useState(false);
  const [drawerFilters, setDrawerFilters] =
    useState<ModelFilters>(EMPTY_MODEL_FILTERS);
  const [statusOptions, setStatusOptions] = useState<string[]>(() =>
    initialData?.statuses
      ? filterUniqueValidOptions(initialData.statuses).map(s => s.name)
      : []
  );

  // FAB menu anchor
  const [fabAnchorEl, setFabAnchorEl] = useState<null | HTMLElement>(null);
  const fabMenuOpen = Boolean(fabAnchorEl);

  useEffect(() => {
    if (skeleton || initialData !== undefined) return;
    if (status === 'unauthenticated') {
      setLoading(false);
      return;
    }
    if (!isAuthenticated(status)) return;

    async function loadData() {
      try {
        setLoading(true);
        const apiFactory = new ApiClientFactory();
        const modelsClient = apiFactory.getModelsClient();
        const typeLookupClient = apiFactory.getTypeLookupClient();

        const [types, settings, modelsResponse, statuses] = await Promise.all([
          typeLookupClient.getTypeLookups({
            $filter: PROVIDER_TYPE_LOOKUP_FILTER,
            limit: 100,
          }),
          fetchUserSettings(queryClient, userScope).catch(() => null),
          modelsClient.getModels().catch(() => null),
          apiFactory
            .getStatusClient()
            .getStatuses({
              sort_by: 'name',
              sort_order: 'asc',
              entity_type: 'Model',
            })
            .catch(() => null),
        ]);

        setProviderTypes(types);
        if (settings) setUserSettings(settings);
        if (modelsResponse) setConnectedModels(modelsResponse.data);
        if (statuses)
          setStatusOptions(
            filterUniqueValidOptions(statuses).map(status => status.name)
          );
      } catch (err) {
        setError(
          err instanceof Error ? err.message : 'Failed to load providers'
        );
      } finally {
        setLoading(false);
      }
    }

    loadData();
  }, [initialData, queryClient, userScope, status, skeleton]);

  const handleFabClick = (event: React.MouseEvent<HTMLElement>) => {
    setFabAnchorEl(event.currentTarget);
  };

  const handleFabMenuClose = () => {
    setFabAnchorEl(null);
  };

  const handleAddLanguageModel = () => {
    handleFabMenuClose();
    setSelectedModelType('language');
    setModelToEdit(null);
    setAddModelDrawerOpen(true);
  };

  const handleAddEmbeddingModel = () => {
    handleFabMenuClose();
    setSelectedModelType('embedding');
    setModelToEdit(null);
    setAddModelDrawerOpen(true);
  };

  const refreshUserSettings = async () => {
    if (!isAuthenticated(status)) return;
    void refreshFeatures();
    try {
      const settings = await fetchUserSettings(queryClient, userScope);
      setUserSettings(settings);
    } catch (error) {
      console.error('Failed to refresh user settings:', error);
    }
  };

  // Re-fetch models so availability greying re-resolves after the platform key
  // is set or cleared (the grid reads from local state, not the models query).
  const reloadModels = useCallback(async () => {
    if (!isAuthenticated(status)) return;
    try {
      const modelsResponse = await new ApiClientFactory()
        .getModelsClient()
        .getModels();
      setConnectedModels(modelsResponse.data);
    } catch (err) {
      console.error('Failed to reload models:', err);
    }
  }, [status]);

  const validateModel = useCallback(
    async (modelId: UUID) => {
      if (!isAuthenticated(status)) return;

      setModelValidationStatus(prev =>
        new Map(prev).set(modelId, { isValid: false, isValidating: true })
      );

      try {
        const apiFactory = new ApiClientFactory();
        const modelsClient = apiFactory.getModelsClient();
        const result = await modelsClient.testModelConnection(modelId);

        setModelValidationStatus(prev =>
          new Map(prev).set(modelId, {
            isValid: result.status === 'success',
            isValidating: false,
            errorMessage:
              result.status === 'success' ? undefined : result.message,
          })
        );
      } catch (error) {
        console.error('[MODEL_VALIDATION] Error:', error);
        const errorMessage =
          error instanceof Error
            ? error.message
            : 'Failed to validate model configuration';
        setModelValidationStatus(prev =>
          new Map(prev).set(modelId, {
            isValid: false,
            isValidating: false,
            errorMessage,
          })
        );
      }
    },
    [status]
  );

  // Validate default models whenever they change
  useEffect(() => {
    if (!isAuthenticated(status) || connectedModels.length === 0) return;

    const defaultGenerationId = userSettings?.models?.generation?.model_id;
    const defaultEvaluationId = userSettings?.models?.evaluation?.model_id;
    const defaultExecutionId = userSettings?.models?.execution?.model_id;
    const defaultEmbeddingId = embeddingsEnabled
      ? userSettings?.models?.embedding?.model_id
      : undefined;

    setModelValidationStatus(prev => {
      const newStatus = new Map(prev);
      connectedModels.forEach(model => {
        const isDefault =
          model.id === defaultGenerationId ||
          model.id === defaultEvaluationId ||
          model.id === defaultExecutionId ||
          model.id === defaultEmbeddingId;
        if (!isDefault && newStatus.has(model.id)) {
          newStatus.delete(model.id);
        }
      });
      return newStatus;
    });

    if (defaultGenerationId) {
      const m = connectedModels.find(m => m.id === defaultGenerationId);
      if (m) validateModel(m.id);
    }
    if (defaultEvaluationId) {
      const m = connectedModels.find(m => m.id === defaultEvaluationId);
      if (m && m.id !== defaultGenerationId) validateModel(m.id);
    }
    if (defaultExecutionId) {
      const m = connectedModels.find(m => m.id === defaultExecutionId);
      if (m && m.id !== defaultGenerationId && m.id !== defaultEvaluationId)
        validateModel(m.id);
    }
    if (defaultEmbeddingId) {
      const m = connectedModels.find(m => m.id === defaultEmbeddingId);
      if (
        m &&
        m.id !== defaultGenerationId &&
        m.id !== defaultEvaluationId &&
        m.id !== defaultExecutionId
      )
        validateModel(m.id);
    }
  }, [
    connectedModels,
    userSettings?.models?.generation?.model_id,
    userSettings?.models?.evaluation?.model_id,
    userSettings?.models?.execution?.model_id,
    userSettings?.models?.embedding?.model_id,
    embeddingsEnabled,
    validateModel,
    status,
  ]);

  const handleConnect = async (
    _providerId: string,
    modelData: ModelCreate
  ): Promise<Model> => {
    const model = await createModel(modelData);
    setConnectedModels(prev => [...prev, model]);
    void refreshFeatures();
    return model;
  };

  const handleCardClick = (model: Model) => {
    setModelToEdit(model);
    setSelectedModelType(model.model_type || 'language');
    setAddModelDrawerOpen(true);
  };

  const handleUpdate = async (modelId: UUID, updates: Partial<ModelCreate>) => {
    if (!isAuthenticated(status)) return;
    const apiFactory = new ApiClientFactory();
    const modelsClient = apiFactory.getModelsClient();
    const updatedModel = await modelsClient.updateModel(modelId, updates);
    setConnectedModels(prev =>
      prev.map(model => (model.id === modelId ? updatedModel : model))
    );
    void refreshFeatures();
    if (
      userSettings?.models?.generation?.model_id === modelId ||
      userSettings?.models?.evaluation?.model_id === modelId ||
      userSettings?.models?.execution?.model_id === modelId ||
      userSettings?.models?.embedding?.model_id === modelId
    ) {
      validateModel(modelId);
    }
  };

  const handleDeleteClick = (model: Model) => {
    setModelToDelete(model);
    setDeleteDialogOpen(true);
  };

  const handleDeleteConfirm = async () => {
    if (!isAuthenticated(status) || !modelToDelete) return;
    try {
      const apiFactory = new ApiClientFactory();
      const modelsClient = apiFactory.getModelsClient();
      await modelsClient.deleteModel(modelToDelete.id);
      setConnectedModels(prev =>
        prev.filter(model => model.id !== modelToDelete.id)
      );
      setDeleteDialogOpen(false);
      setModelToDelete(null);
      // The backend may have moved a default off the deleted model, and the
      // cached settings would hide that from the "Default for" chips.
      await queryClient.invalidateQueries({
        queryKey: userSettingsKeys.all(userScope),
      });
      await refreshUserSettings();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to delete model');
    }
  };

  const handleRequestPolyphemusAccess = (_model: Model) => {
    setPolyphemusModalOpen(true);
  };

  const handlePolyphemusAccessSuccess = async () => {
    await refreshUserSettings();
  };

  // Filter models by type and search query
  const typeFilterOptions: { value: ModelTypeFilter; label: string }[] = [
    { value: 'all', label: 'All' },
    { value: 'language', label: 'Language' },
    { value: 'embedding', label: 'Embedding' },
  ];

  // Embedding models stay in the database but are not shown while embeddings are off.
  const visibleModels = embeddingsEnabled
    ? connectedModels
    : connectedModels.filter(
        model => model.model_type !== MODEL_TYPES.EMBEDDING
      );

  const filteredModels = visibleModels.filter(model => {
    const typeMatch =
      modelTypeFilter === 'all' ||
      // Decision models (Jev) are added through the language flow, so they list here too
      (modelTypeFilter === 'language'
        ? model.model_type !== MODEL_TYPES.EMBEDDING
        : model.model_type === modelTypeFilter);

    const q = searchQuery.toLowerCase();
    const searchMatch =
      !q ||
      model.name?.toLowerCase().includes(q) ||
      model.description?.toLowerCase().includes(q) ||
      model.model_name?.toLowerCase().includes(q);

    const providerMatch =
      drawerFilters.providers.length === 0 ||
      (model.provider_type?.type_value &&
        drawerFilters.providers.includes(model.provider_type.type_value));

    const statusMatch =
      drawerFilters.status === '' ||
      model.status?.name?.toLowerCase() === drawerFilters.status.toLowerCase();

    return typeMatch && searchMatch && providerMatch && statusMatch;
  });

  if (!gate.ready) return gate.node;

  return (
    <PageLayout
      title={PAGE_HEADERS.models.title}
      description={modelsDescription(embeddingsEnabled)}
      breadcrumbs={[]}
      actions={
        <FabGroup>
          {rhesisKeyEnabled && (
            <Fab
              icon={<VpnKeyIcon />}
              tooltip="Rhesis Platform API Key"
              aria-label="Rhesis Platform API Key"
              onClick={() => setPlatformKeyDrawerOpen(true)}
            />
          )}
          <Can capability={Capability.Model.CREATE}>
            <Fab
              icon={<FabAddIcon />}
              tooltip="Add model"
              aria-label="Add model"
              onClick={
                embeddingsEnabled ? handleFabClick : handleAddLanguageModel
              }
            />
            <Menu
              anchorEl={fabAnchorEl}
              open={fabMenuOpen}
              onClose={handleFabMenuClose}
              anchorOrigin={{ vertical: 'bottom', horizontal: 'right' }}
              transformOrigin={{ vertical: 'top', horizontal: 'right' }}
            >
              <MenuItem onClick={handleAddLanguageModel}>
                Language model
              </MenuItem>
              <MenuItem onClick={handleAddEmbeddingModel}>
                Embedding model
              </MenuItem>
            </Menu>
          </Can>
        </FabGroup>
      }
    >
      {error && (
        <Alert severity="error" sx={{ mb: 3 }}>
          {error}
        </Alert>
      )}

      {!skeleton && <CloudLinkPrompt />}

      <GridToolbar
        searchQuery={searchQuery}
        onSearchChange={setSearchQuery}
        searchPlaceholder="Search models..."
        onFilterClick={() => setFilterDrawerOpen(true)}
        hasActiveFilters={hasActiveModelFilters(drawerFilters)}
        activeFilterCount={countActiveModelFilters(drawerFilters)}
        {...directoryToolbarProps}
        middleContent={
          embeddingsEnabled ? (
            <ToolbarPillTabs
              tabs={typeFilterOptions}
              activeValue={modelTypeFilter}
              onChange={v => setModelTypeFilter(v as ModelTypeFilter)}
            />
          ) : undefined
        }
      />

      {loading && !skeleton ? (
        <Box sx={{ display: 'flex', justifyContent: 'center', p: 4 }}>
          <CircularProgress />
        </Box>
      ) : filteredModels.length === 0 && !skeleton ? (
        <Box sx={{ py: 4, textAlign: 'center' }}>
          <Typography color="text.secondary">
            {visibleModels.length === 0
              ? 'No models connected yet. Use the + button to add one.'
              : 'No models match your search.'}
          </Typography>
        </Box>
      ) : (
        <Box
          sx={{
            display: 'grid',
            gridTemplateColumns: {
              xs: '1fr',
              sm: 'repeat(2, 1fr)',
              md: 'repeat(3, 1fr)',
            },
            gap: '24px',
          }}
        >
          {skeleton && (
            <ConnectedModelCardPlaceholders canDelete={canDeleteModel} />
          )}
          {filteredModels.map(model => (
            <ConnectedModelCard
              key={model.id}
              model={model}
              userSettings={userSettings}
              isVerified={userSettings?.is_verified}
              validationStatus={modelValidationStatus.get(model.id)}
              onCardClick={canEditModel ? handleCardClick : undefined}
              onDelete={canDeleteModel ? handleDeleteClick : undefined}
              onRequestAccess={handleRequestPolyphemusAccess}
            />
          ))}
        </Box>
      )}

      <ModelFilterDrawer
        open={filterDrawerOpen}
        onClose={() => setFilterDrawerOpen(false)}
        filters={drawerFilters}
        providerOptions={providerTypes}
        statusOptions={statusOptions}
        onApply={setDrawerFilters}
      />

      <ModelConnectionDrawer
        open={addModelDrawerOpen}
        onClose={() => {
          setAddModelDrawerOpen(false);
          setTimeout(() => {
            setModelToEdit(null);
          }, 200);
        }}
        providers={providerTypes}
        modelType={selectedModelType}
        model={modelToEdit}
        mode={modelToEdit ? 'edit' : 'create'}
        userSettings={userSettings}
        onConnect={handleConnect}
        onUpdate={handleUpdate}
        onUserSettingsUpdate={refreshUserSettings}
      />

      <DeleteModal
        open={deleteDialogOpen}
        onClose={() => {
          setDeleteDialogOpen(false);
          setModelToDelete(null);
        }}
        onConfirm={handleDeleteConfirm}
        itemType="model connection"
        itemName={modelToDelete?.name}
        title="Delete Model Connection"
      />

      {rhesisKeyEnabled && !skeleton && (
        <PlatformKeyDrawer
          open={platformKeyDrawerOpen}
          onClose={() => setPlatformKeyDrawerOpen(false)}
          onChange={reloadModels}
        />
      )}

      <PolyphemusAccessModal
        open={polyphemusModalOpen}
        onClose={() => setPolyphemusModalOpen(false)}
        onSuccess={handlePolyphemusAccessSuccess}
        userEmail={session?.user?.email || ''}
        organization={organization ?? undefined}
      />
    </PageLayout>
  );
}
