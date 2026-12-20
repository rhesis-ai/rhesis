'use client';

import React from 'react';
import { Box, Tooltip } from '@mui/material';
import type { SvgIconProps } from '@mui/material/SvgIcon';
import { BuildIcon, ForumIcon, MenuBookIcon } from '@/components/icons';
import TracesIcon from '@/components/TracesIcon';
import { MAPPED_FIELDS } from '@/constants/endpoint-report';
import type { Endpoint } from '@/utils/api-client/interfaces/endpoint';

function CaptureIcon({
  label,
  on,
  tooltip,
  Icon,
}: {
  label: string;
  on: boolean;
  tooltip: string;
  Icon: React.ComponentType<SvgIconProps>;
}) {
  return (
    <Tooltip
      title={
        <>
          <strong>{label}</strong>: {tooltip}
        </>
      }
    >
      <Box
        component="span"
        role="img"
        aria-label={`${label}: ${on ? 'yes' : 'no'}`}
        sx={{ display: 'inline-flex' }}
      >
        <Icon
          fontSize="small"
          sx={{ color: on ? 'success.main' : 'text.disabled' }}
        />
      </Box>
    </Tooltip>
  );
}

/** What the endpoint can report, as the backend works it out (`capabilities`). */
export function endpointCaptures(endpoint: Endpoint) {
  const { capabilities } = endpoint;
  return {
    tracing: capabilities.tracing,
    toolCalls: capabilities.mapped.includes(MAPPED_FIELDS.TOOL_CALLS),
    multiTurn: capabilities.multi_turn,
    context: capabilities.mapped.includes(MAPPED_FIELDS.CONTEXT),
  };
}

/** What an endpoint gives Rhesis beyond its output; grey means not set up. */
export default function EndpointCaptures({ endpoint }: { endpoint: Endpoint }) {
  const { tracing, toolCalls, multiTurn, context } = endpointCaptures(endpoint);
  return (
    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5 }}>
      <CaptureIcon
        label="Tracing"
        Icon={TracesIcon}
        on={tracing}
        tooltip={
          tracing
            ? 'on, calls to this endpoint create traces.'
            : 'off, calls to this endpoint create no traces.'
        }
      />
      <CaptureIcon
        label="Tool calls"
        Icon={BuildIcon}
        on={toolCalls}
        tooltip={
          toolCalls
            ? 'mapped, so tool-use metrics can read them.'
            : 'not in the response mapping, so tool-use metrics have nothing to read.'
        }
      />
      <CaptureIcon
        label="Conversations"
        Icon={ForumIcon}
        on={multiTurn}
        tooltip={
          multiTurn
            ? 'the endpoint keeps a conversation, so tests with several turns or a simulated user can run.'
            : 'no conversation id or message history is mapped, so tests stop after their first turn.'
        }
      />
      <CaptureIcon
        label="Context"
        Icon={MenuBookIcon}
        on={context}
        tooltip={
          context
            ? 'mapped, so context metrics such as faithfulness can read it.'
            : 'not in the response mapping, so context metrics have nothing to read.'
        }
      />
    </Box>
  );
}
