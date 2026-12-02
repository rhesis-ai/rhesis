/**
 * A run's grid and its status both watch `test_run:<id>`. Leaving the Summary
 * tab unmounted the grid, whose unsubscribe also cut the status off.
 */
import React from 'react';
import { render, waitFor } from '@/test-utils';

import { WebSocketProvider, useWebSocketContext } from '../WebSocketContext';

const mockSubscribeToChannel = jest.fn();
const mockUnsubscribeFromChannel = jest.fn();

jest.mock('@/utils/websocket', () => {
  const actual = jest.requireActual('@/utils/websocket');
  return {
    ...actual,
    WebSocketClient: jest.fn().mockImplementation(() => ({
      isConnected: false,
      connectionId: undefined,
      connect: jest.fn(),
      disconnect: jest.fn(),
      subscribe: jest.fn(() => () => {}),
      subscribeToChannel: mockSubscribeToChannel,
      unsubscribeFromChannel: mockUnsubscribeFromChannel,
      reconnect: jest.fn(),
      send: jest.fn(),
    })),
  };
});

jest.mock('next-auth/react', () => ({
  useSession: () => ({
    data: { user: { id: 'user-1', organization_id: 'org-1' } },
    status: 'authenticated',
  }),
}));

jest.mock('../ActiveProjectContext', () => ({
  useActiveProject: () => ({ activeProject: { id: 'project-a' } }),
}));

jest.mock('@/utils/api-client/websocket-token-client', () => ({
  WebSocketTokenClient: jest.fn().mockImplementation(() => ({
    getWebSocketToken: jest.fn().mockResolvedValue({ token: 'ws-token' }),
  })),
}));

let context: ReturnType<typeof useWebSocketContext> | undefined;

function Probe() {
  context = useWebSocketContext();
  return null;
}

describe('channel subscriptions', () => {
  it('leaves a channel only when its last watcher lets go', async () => {
    render(
      <WebSocketProvider>
        <Probe />
      </WebSocketProvider>
    );
    await waitFor(() => expect(context).toBeDefined());
    const ws = context as NonNullable<typeof context>;

    ws.subscribeToChannel('test_run:run-1', 'project-a');
    ws.subscribeToChannel('test_run:run-1', 'project-a');
    ws.unsubscribeFromChannel('test_run:run-1');
    expect(mockUnsubscribeFromChannel).not.toHaveBeenCalled();

    ws.unsubscribeFromChannel('test_run:run-1');
    expect(mockUnsubscribeFromChannel).toHaveBeenCalledWith('test_run:run-1');
    expect(mockSubscribeToChannel).toHaveBeenCalledTimes(2);
  });
});
