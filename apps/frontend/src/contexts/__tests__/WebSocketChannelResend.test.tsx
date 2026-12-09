/**
 * A SUBSCRIBE frame sent before the socket is open goes nowhere, and the
 * effects that subscribe only re-run when `isConnected` flips -- which it
 * doesn't when the socket was already up. The channel has to be resent once
 * a socket is usable, or the consumer waits forever for ticks that the
 * server was never asked to send.
 */
import React from 'react';
import { render, waitFor, act } from '@/test-utils';

import { WebSocketProvider, useWebSocketContext } from '../WebSocketContext';

type Handler = (msg: unknown) => void;

class FakeClient {
  isConnected = false;
  connectionId: string | undefined = undefined;
  /** Channels the server actually heard about. */
  sent: string[] = [];
  handlers = new Map<string, Set<Handler>>();

  connect = jest.fn();
  disconnect = jest.fn();
  reconnect = jest.fn();
  send = jest.fn();

  subscribe = (eventType: string, handler: Handler) => {
    const set = this.handlers.get(eventType) ?? new Set<Handler>();
    set.add(handler);
    this.handlers.set(eventType, set);
    return () => set.delete(handler);
  };

  // Mirrors the real client: a frame sent while the socket is down is dropped.
  subscribeToChannel = (channel: string) => {
    if (!this.isConnected) return;
    this.sent.push(channel);
  };

  unsubscribeFromChannel = jest.fn();

  emitConnected() {
    this.isConnected = true;
    for (const handler of this.handlers.get('connected') ?? []) {
      handler({ payload: { connection_id: 'ws_1' } });
    }
  }
}

let instance: FakeClient;

jest.mock('@/utils/websocket', () => {
  const actual = jest.requireActual('@/utils/websocket');
  return {
    ...actual,
    WebSocketClient: jest.fn().mockImplementation(() => instance),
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

describe('channel subscriptions survive a socket that is not ready', () => {
  beforeEach(() => {
    instance = new FakeClient();
    context = undefined;
  });

  it('resends the channel once the socket connects', async () => {
    render(
      <WebSocketProvider>
        <Probe />
      </WebSocketProvider>
    );
    await waitFor(() => expect(context).toBeDefined());
    const ws = context as NonNullable<typeof context>;

    ws.subscribeToChannel('test_run:run-1', 'project-a');
    expect(instance.sent).toEqual([]);

    act(() => instance.emitConnected());
    expect(instance.sent).toEqual(['test_run:run-1']);
  });

  it('does not resend a channel its last watcher let go of', async () => {
    render(
      <WebSocketProvider>
        <Probe />
      </WebSocketProvider>
    );
    await waitFor(() => expect(context).toBeDefined());
    const ws = context as NonNullable<typeof context>;

    ws.subscribeToChannel('test_run:run-1', 'project-a');
    ws.unsubscribeFromChannel('test_run:run-1');

    act(() => instance.emitConnected());
    expect(instance.sent).toEqual([]);
  });
});
