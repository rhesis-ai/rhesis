'use client';

import React, {
  createContext,
  useContext,
  useState,
  useEffect,
  useCallback,
  useRef,
} from 'react';
import {
  WebSocketClient,
  EventType,
  WebSocketMessage,
  EventHandler,
} from '@/utils/websocket';
import { getWebSocketUrl } from '@/utils/url-resolver';
import { WebSocketTokenClient } from '@/utils/api-client/websocket-token-client';
import { useHasOrganization } from '@/hooks/useIsAuthenticated';

/**
 * Context value interface for WebSocket functionality.
 */
interface WebSocketContextValue {
  /** Whether the WebSocket is connected */
  isConnected: boolean;
  /** Connection ID assigned by the server */
  connectionId?: string;
  /** Send a message to the server */
  send: (message: WebSocketMessage) => boolean;
  /** Subscribe to a specific event type */
  subscribe: (
    eventType: EventType | string,
    handler: EventHandler
  ) => () => void;
  /** Subscribe to a backend channel */
  subscribeToChannel: (channel: string, projectId?: string | null) => void;
  /** Unsubscribe from a backend channel */
  unsubscribeFromChannel: (channel: string) => void;
  /** Manually trigger a reconnection attempt */
  reconnect: () => void;
}

const WebSocketContext = createContext<WebSocketContextValue | null>(null);

interface WebSocketProviderProps {
  children: React.ReactNode;
}

/**
 * Returns a `tokenProvider` function that mints a fresh WS token per attempt.
 *
 * Each call fetches a fresh short-lived WS token from `POST /ws/token` (routed
 * through the `/api/backend` proxy, which injects `Authorization` from the
 * httpOnly session cookie — this client never holds the access token itself),
 * so every connection attempt (including auto-reconnects) uses a valid
 * single-use credential.
 */
function makeWsTokenProvider(): () => Promise<string> {
  return async () => {
    const client = new WebSocketTokenClient();
    const { token } = await client.getWebSocketToken();
    return token;
  };
}

/**
 * Survive React Strict Mode's mount → unmount → remount without minting a
 * second `POST /ws/token`: keep one client and defer disconnect by a tick so
 * the remount can cancel teardown. Real unmount/logout still disconnects.
 */
let sharedClient: WebSocketClient | null = null;
let teardownTimer: ReturnType<typeof setTimeout> | null = null;
let onConnectionChange: ((connected: boolean) => void) | null = null;

function clearTeardownTimer(): void {
  if (teardownTimer) {
    clearTimeout(teardownTimer);
    teardownTimer = null;
  }
}

function disposeSharedClient(): void {
  clearTeardownTimer();
  sharedClient?.disconnect();
  sharedClient = null;
  onConnectionChange = null;
}

/**
 * WebSocket provider component.
 *
 * This provider manages a WebSocket connection to the backend and
 * exposes it through context for use in child components.
 *
 * The connection is automatically established when a user session
 * is available and torn down on logout.
 */
export function WebSocketProvider({ children }: WebSocketProviderProps) {
  // The backend refuses a socket token until onboarding has created an organization.
  const canConnect = useHasOrganization();
  const [isConnected, setIsConnected] = useState(false);
  const [connectionId, setConnectionId] = useState<string | undefined>();
  const clientRef = useRef<WebSocketClient | null>(null);
  const connectionIdHandlerRef = useRef<(id?: string) => void>(() => {});
  const flushChannelsRef = useRef<() => void>(() => {});

  connectionIdHandlerRef.current = id => setConnectionId(id);

  useEffect(() => {
    if (!canConnect) {
      // Logout, session loss or no organization yet: drop the shared socket.
      disposeSharedClient();
      clientRef.current = null;
      setIsConnected(false);
      setConnectionId(undefined);
      return;
    }

    clearTeardownTimer();

    onConnectionChange = connected => {
      setIsConnected(connected);
      if (!connected) setConnectionId(undefined);
    };

    if (!sharedClient) {
      sharedClient = new WebSocketClient({
        url: getWebSocketUrl(),
        token: '',
        tokenProvider: makeWsTokenProvider(),
        onConnectionChange: connected => onConnectionChange?.(connected),
      });
      sharedClient.connect();
    }

    clientRef.current = sharedClient;
    setIsConnected(sharedClient.isConnected);
    if (sharedClient.connectionId) {
      setConnectionId(sharedClient.connectionId);
    }
    // Picks up channels a consumer asked for while the client was away: on a
    // remount the children's effects run before this one.
    flushChannelsRef.current();

    const unsubscribe = sharedClient.subscribe(EventType.CONNECTED, msg => {
      const payload = msg.payload as { connection_id?: string } | undefined;
      connectionIdHandlerRef.current(payload?.connection_id);
      flushChannelsRef.current();
    });

    return () => {
      unsubscribe();
      clientRef.current = null;
      // Defer so Strict Mode remount can reuse `sharedClient` instead of
      // disconnecting and minting another token.
      teardownTimer = setTimeout(() => {
        disposeSharedClient();
      }, 0);
    };
  }, [canConnect]);

  const send = useCallback((message: WebSocketMessage): boolean => {
    if (!clientRef.current) {
      console.warn('WebSocket client not initialized');
      return false;
    }
    return clientRef.current.send(message);
  }, []);

  const subscribe = useCallback(
    (eventType: EventType | string, handler: EventHandler): (() => void) => {
      if (!clientRef.current) {
        console.warn('WebSocket client not initialized');
        return () => {};
      }
      return clientRef.current.subscribe(eventType, handler);
    },
    []
  );

  // Several hooks can watch one channel (a run's grid and its status); the
  // channel is left only when the last of them lets go.
  const channelUsers = useRef(
    new Map<string, { users: number; projectId?: string | null }>()
  );

  // The channels this page wants, resent whenever a socket becomes usable.
  //
  // A SUBSCRIBE frame is dropped on the floor when the socket is not open
  // yet, and on a remount the consumer's effect runs before the provider's,
  // so `clientRef` is briefly null -- both leave the consumer believing it
  // subscribed while the server never heard. Nothing re-sent it: the effects
  // that subscribe only re-run when `isConnected` flips, which it doesn't
  // when the socket was already up. The run then sat there with its grid
  // frozen, since a connected socket also turns the backstop polling off.
  const flushChannels = useCallback((): void => {
    const client = clientRef.current;
    if (!client?.isConnected) return;
    for (const [channel, entry] of channelUsers.current) {
      client.subscribeToChannel(channel, entry.projectId);
    }
  }, []);
  flushChannelsRef.current = flushChannels;

  const subscribeToChannel = useCallback(
    (channel: string, projectId?: string | null): void => {
      const users = channelUsers.current;
      const entry = users.get(channel);
      users.set(channel, {
        users: (entry?.users ?? 0) + 1,
        projectId: projectId ?? entry?.projectId,
      });
      // Sent every time: after a reconnect the server has forgotten it.
      // When it can't be sent, flushChannels sends it once a socket is up.
      clientRef.current?.subscribeToChannel(channel, projectId);
    },
    []
  );

  const unsubscribeFromChannel = useCallback((channel: string): void => {
    const users = channelUsers.current;
    const entry = users.get(channel);
    const left = (entry?.users ?? 1) - 1;
    if (left > 0) {
      users.set(channel, { ...entry, users: left });
      return;
    }
    users.delete(channel);
    if (!clientRef.current) return;
    clientRef.current.unsubscribeFromChannel(channel);
  }, []);

  const reconnect = useCallback((): void => {
    if (!clientRef.current) {
      console.warn('WebSocket client not initialized');
      return;
    }
    clientRef.current.reconnect();
  }, []);

  // Reconnect when page becomes visible (handles mobile/laptop sleep)
  useEffect(() => {
    const handleVisibilityChange = () => {
      if (
        document.visibilityState === 'visible' &&
        clientRef.current &&
        !clientRef.current.isConnected
      ) {
        clientRef.current.reconnect();
      }
    };

    document.addEventListener('visibilitychange', handleVisibilityChange);
    return () => {
      document.removeEventListener('visibilitychange', handleVisibilityChange);
    };
  }, []);

  const value: WebSocketContextValue = {
    isConnected,
    connectionId,
    send,
    subscribe,
    subscribeToChannel,
    unsubscribeFromChannel,
    reconnect,
  };

  return (
    <WebSocketContext.Provider value={value}>
      {children}
    </WebSocketContext.Provider>
  );
}

/**
 * Hook to access the WebSocket context.
 *
 * @throws Error if used outside of WebSocketProvider
 */
export function useWebSocketContext(): WebSocketContextValue {
  const context = useContext(WebSocketContext);
  if (context === null) {
    throw new Error(
      'useWebSocketContext must be used within a WebSocketProvider'
    );
  }
  return context;
}
