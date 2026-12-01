'use client';

import { useMemo, useId } from 'react';
import { useCan } from '@/components/common/Can';
import { Capability } from '@/constants/capabilities';
import {
  Box,
  FormControlLabel,
  FormHelperText,
  Grid,
  MenuItem,
  Select,
  Switch,
  TextField,
  FormControl,
  InputLabel,
} from '@mui/material';
import { SECTION_GRID } from '@/styles/theme-constants';
import GridBadge from '@/components/common/GridBadge';
import EditableSection from '@/components/common/EditableSection';
import EditableField from '@/components/common/EditableField';
import ViewField from '@/components/common/ViewField';
import { Endpoint } from '@/utils/api-client/interfaces/endpoint';
import { useEndpointDetailContext } from './EndpointDetailContext';
import { useMaxEndpointTimeoutSeconds } from '@/contexts/FeaturesContext';
import {
  parseTimeoutSeconds,
  timeoutSecondsError,
} from '../../components/timeoutSeconds';
import { ENVIRONMENTS } from './endpoint-detail-shared';
import EndpointReportPanel from './EndpointReportPanel';
import {
  formatConfigSource,
  formatEnvironment,
} from './endpoint-overview-utils';

interface EndpointDetailsDraft {
  name: string;
  description: string;
  environment: string;
  timeout_seconds: string;
  disable_tracing: boolean;
  propagate_trace_context: boolean;
}

// Only REST and WebSocket calls carry trace context in a header.
const HEADER_TRACED_CONNECTIONS: ReadonlyArray<Endpoint['connection_type']> = [
  'REST',
  'WebSocket',
];

function detailsFromEndpoint(endpoint: {
  name: string;
  description?: string;
  environment: string;
  timeout_seconds?: number | null;
  disable_tracing?: boolean;
  endpoint_metadata?: Endpoint['endpoint_metadata'];
}): EndpointDetailsDraft {
  return {
    name: endpoint.name,
    description: endpoint.description || '',
    environment: endpoint.environment,
    timeout_seconds: endpoint.timeout_seconds
      ? String(endpoint.timeout_seconds)
      : '',
    disable_tracing: endpoint.disable_tracing ?? false,
    propagate_trace_context:
      endpoint.endpoint_metadata?.propagate_trace_context !== false,
  };
}

export default function EndpointOverviewTab() {
  const a11yId = useId();
  const { endpoint, projects, saveFields } = useEndpointDetailContext();
  const canEditEndpoint = useCan(Capability.Endpoint.UPDATE);
  const maxTimeoutSeconds = useMaxEndpointTimeoutSeconds();

  const detailsInitial = useMemo(
    () => detailsFromEndpoint(endpoint),
    [endpoint]
  );

  const sendsTraceContext = HEADER_TRACED_CONNECTIONS.includes(
    endpoint.connection_type
  );

  // timeout_seconds is saved on its own; a stale copy here must not compete with it.
  const { timeout_seconds: _timeout, ...metadataWithoutTimeout } =
    endpoint.endpoint_metadata ?? {};

  const projectName = endpoint.project_id
    ? projects[endpoint.project_id]?.name ||
      endpoint.project?.name ||
      'Loading project...'
    : 'No project assigned';

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 0 }}>
      <EditableSection
        editable={canEditEndpoint}
        title="Endpoint details"
        initialValue={detailsInitial}
        onSave={async draft => {
          // Stay in edit mode; the field shows why.
          if (timeoutSecondsError(draft.timeout_seconds, maxTimeoutSeconds)) {
            return false;
          }
          await saveFields({
            name: draft.name,
            description: draft.description,
            environment: draft.environment as Endpoint['environment'],
            timeout_seconds:
              parseTimeoutSeconds(draft.timeout_seconds, maxTimeoutSeconds) ??
              null,
            disable_tracing: draft.disable_tracing,
            ...(sendsTraceContext && {
              endpoint_metadata: {
                ...metadataWithoutTimeout,
                propagate_trace_context: draft.propagate_trace_context,
              },
            }),
          });
        }}
      >
        {({ draft, setDraft, isEditing }) => (
          <Grid
            container
            columnSpacing={SECTION_GRID.columnSpacing}
            rowSpacing={SECTION_GRID.rowSpacing}
          >
            <Grid size={{ xs: 12, md: 6 }}>
              <EditableField
                fullWidth
                editing={isEditing}
                label="Name"
                value={isEditing ? draft.name : endpoint.name}
                onChange={e =>
                  setDraft(prev => ({ ...prev, name: e.target.value }))
                }
              />
            </Grid>
            <Grid size={{ xs: 12, md: 6 }}>
              <EditableField
                fullWidth
                editing={false}
                label="Project"
                value={projectName}
              />
            </Grid>

            <Grid size={12}>
              <EditableField
                fullWidth
                editing={isEditing}
                label="Description"
                value={
                  isEditing
                    ? draft.description
                    : endpoint.description || 'No description provided'
                }
                onChange={e =>
                  setDraft(prev => ({
                    ...prev,
                    description: e.target.value,
                  }))
                }
                multiline
                minRows={3}
              />
            </Grid>

            <Grid size={{ xs: 12, md: 6 }}>
              {isEditing ? (
                <FormControl fullWidth>
                  <InputLabel id={`${a11yId}-environment`}>
                    Environment
                  </InputLabel>
                  <Select
                    labelId={`${a11yId}-environment`}
                    value={draft.environment}
                    label="Environment"
                    onChange={e =>
                      setDraft(prev => ({
                        ...prev,
                        environment: e.target.value,
                      }))
                    }
                  >
                    {ENVIRONMENTS.map(env => (
                      <MenuItem key={env} value={env}>
                        {formatEnvironment(env)}
                      </MenuItem>
                    ))}
                  </Select>
                </FormControl>
              ) : (
                <ViewField label="Environment">
                  <GridBadge
                    size="detail"
                    label={formatEnvironment(endpoint.environment)}
                  />
                </ViewField>
              )}
            </Grid>
            <Grid size={{ xs: 12, md: 6 }}>
              {isEditing ? (
                <TextField
                  fullWidth
                  label="Timeout (seconds)"
                  type="number"
                  value={draft.timeout_seconds}
                  onChange={e =>
                    setDraft(prev => ({
                      ...prev,
                      timeout_seconds: e.target.value,
                    }))
                  }
                  placeholder="30"
                  error={Boolean(
                    timeoutSecondsError(
                      draft.timeout_seconds,
                      maxTimeoutSeconds
                    )
                  )}
                  helperText={
                    timeoutSecondsError(
                      draft.timeout_seconds,
                      maxTimeoutSeconds
                    ) ??
                    'Leave empty for the system default (30s for REST, 120s for SDK endpoints)'
                  }
                  slotProps={{
                    input: {
                      inputProps: { min: 1, max: maxTimeoutSeconds, step: 1 },
                    },
                  }}
                />
              ) : (
                <ViewField
                  label="Timeout"
                  value={
                    endpoint.timeout_seconds
                      ? `${endpoint.timeout_seconds}s`
                      : 'System default'
                  }
                />
              )}
            </Grid>
            <Grid size={{ xs: 12, md: 6 }}>
              {isEditing ? (
                <Box>
                  <FormControlLabel
                    control={
                      <Switch
                        checked={draft.disable_tracing}
                        slotProps={{
                          input: {
                            'aria-describedby': `${a11yId}-tracing-help`,
                          },
                        }}
                        onChange={e =>
                          setDraft(prev => ({
                            ...prev,
                            disable_tracing: e.target.checked,
                          }))
                        }
                      />
                    }
                    label="Disable tracing"
                  />
                  <FormHelperText id={`${a11yId}-tracing-help`}>
                    When enabled, invocations will not generate traces or
                    telemetry
                  </FormHelperText>
                </Box>
              ) : (
                <ViewField label="Tracing">
                  <GridBadge
                    size="detail"
                    label={endpoint.disable_tracing ? 'Disabled' : 'Enabled'}
                  />
                </ViewField>
              )}
            </Grid>
            {sendsTraceContext && (
              <Grid size={{ xs: 12, md: 6 }}>
                {isEditing ? (
                  <Box>
                    <FormControlLabel
                      control={
                        <Switch
                          checked={draft.propagate_trace_context}
                          slotProps={{
                            input: {
                              'aria-describedby': `${a11yId}-trace-context-help`,
                            },
                          }}
                          onChange={e =>
                            setDraft(prev => ({
                              ...prev,
                              propagate_trace_context: e.target.checked,
                            }))
                          }
                        />
                      }
                      label="Send trace context"
                    />
                    <FormHelperText id={`${a11yId}-trace-context-help`}>
                      Adds a traceparent header to each call, so the
                      service&apos;s own spans join its Rhesis traces
                    </FormHelperText>
                  </Box>
                ) : (
                  <ViewField label="Trace context">
                    <GridBadge
                      size="detail"
                      label={
                        endpoint.disable_tracing ||
                        endpoint.endpoint_metadata?.propagate_trace_context ===
                          false
                          ? 'Not sent'
                          : 'Sent'
                      }
                    />
                  </ViewField>
                )}
              </Grid>
            )}

            <Grid size={{ xs: 12, sm: 6, md: 4 }}>
              <ViewField label="Connection type">
                <GridBadge size="detail" label={endpoint.connection_type} />
              </ViewField>
            </Grid>
            <Grid size={{ xs: 12, sm: 6, md: 4 }}>
              <ViewField label="Status">
                <GridBadge
                  size="detail"
                  label={endpoint.status?.name ?? 'Unknown'}
                />
              </ViewField>
            </Grid>
            <Grid size={{ xs: 12, sm: 6, md: 4 }}>
              <ViewField label="Config source">
                <GridBadge
                  size="detail"
                  label={formatConfigSource(endpoint.config_source)}
                />
              </ViewField>
            </Grid>
          </Grid>
        )}
      </EditableSection>
      <EndpointReportPanel />
    </Box>
  );
}
