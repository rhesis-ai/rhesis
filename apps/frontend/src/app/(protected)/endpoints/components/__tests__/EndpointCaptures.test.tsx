import React from 'react';
import { render, screen } from '@testing-library/react';
import '@testing-library/jest-dom';
import EndpointCaptures from '../EndpointCaptures';
import type {
  Endpoint,
  EndpointCapabilities,
} from '@/utils/api-client/interfaces/endpoint';

const endpoint = (capabilities: EndpointCapabilities) =>
  ({ capabilities }) as Endpoint;

describe('EndpointCaptures', () => {
  it('shows every capture as available', () => {
    render(
      <EndpointCaptures
        endpoint={endpoint({
          tracing: true,
          trace_context: true,
          connection_type: 'REST',
          mapped: ['output', 'tool_calls', 'context'],
          multi_turn: true,
          takes_history: false,
        })}
      />
    );
    expect(screen.getByLabelText('Tracing: yes')).toBeInTheDocument();
    expect(screen.getByLabelText('Tool calls: yes')).toBeInTheDocument();
    expect(screen.getByLabelText('Conversations: yes')).toBeInTheDocument();
    expect(screen.getByLabelText('Context: yes')).toBeInTheDocument();
  });

  it('shows every capture as missing', () => {
    render(
      <EndpointCaptures
        endpoint={endpoint({
          tracing: false,
          trace_context: true,
          connection_type: 'REST',
          mapped: ['output'],
          multi_turn: false,
          takes_history: false,
        })}
      />
    );
    expect(screen.getByLabelText('Tracing: no')).toBeInTheDocument();
    expect(screen.getByLabelText('Tool calls: no')).toBeInTheDocument();
    expect(screen.getByLabelText('Conversations: no')).toBeInTheDocument();
    expect(screen.getByLabelText('Context: no')).toBeInTheDocument();
  });
});
