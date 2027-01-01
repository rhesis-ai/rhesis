"""WebSocket connection management utilities."""

import asyncio
import json
import logging
import os
import re
import ssl
import time
from collections.abc import Coroutine
from typing import Any, Callable, Dict, Optional

import websockets
from tenacity import (
    AsyncRetrying,
    RetryError,
    stop_after_attempt,
    wait_exponential,
)
from websockets.asyncio.client import ClientConnection

from rhesis.sdk.connector.network_thread import NetworkThread
from rhesis.sdk.connector.types import (
    ConnectionState,
    ErrorClassification,
    MessageType,
    RetryConfig,
    WebSocketCloseCode,
)

logger = logging.getLogger(__name__)

# A metric that reads the trace receives it whole, and an agent's trace runs to megabytes.
# websockets' 1 MiB default would close the connection on such a message.
MAX_INBOUND_MESSAGE_BYTES = 64 * 1024 * 1024


class PermanentConnectionError(Exception):
    """Exception for permanent connection failures that should not be retried."""

    pass


class TransientConnectionError(Exception):
    """Exception for transient connection failures that should be retried."""

    pass


def _classify_by_close_code(exception: Exception) -> tuple[bool, str] | None:
    """
    Classify error by WebSocket close code.

    Args:
        exception: The exception to classify

    Returns:
        Tuple of (is_retryable, error_message) or None if not applicable
    """
    if not hasattr(exception, "rcvd") or not exception.rcvd:
        return None

    close_code = exception.rcvd.code
    close_reason = exception.rcvd.reason

    # Check for specific close code rules
    if close_code in ErrorClassification.WS_CLOSE_CODE_RULES:
        is_retryable, template = ErrorClassification.WS_CLOSE_CODE_RULES[close_code]
        message = f"{template}: {close_reason}" if close_reason else template
        return is_retryable, message

    # Check if it's in permanent codes
    if close_code in WebSocketCloseCode.PERMANENT_CODES:
        message = (
            f"Connection closed (code {close_code}): {close_reason}"
            if close_reason
            else f"Connection closed (code {close_code})"
        )
        return False, message

    return None


def _classify_by_exception_type(exception: Exception) -> tuple[bool, str] | None:
    """
    Classify error by exception type.

    Returns:
        Tuple of (is_retryable, error_message) or None if not applicable
    """
    # A trust-store failure never fixes itself. Without this it falls through to the transient
    # default below and retries forever, because the message carries no HTTP status and none of
    # the TRANSIENT_KEYWORDS.
    if isinstance(exception, ssl.SSLCertVerificationError):
        return False, (
            f"TLS certificate verification failed: {exception}\n"
            "The server certificate could not be verified against any trusted CA. Check:\n"
            "  - SSL_CERT_FILE / SSL_CERT_DIR, if you set either\n"
            "  - a corporate proxy re-signing TLS traffic (add its root CA)\n"
            "  - your system clock"
        )
    return None


def _classify_by_http_status(error_str: str) -> tuple[bool, str] | None:
    """
    Classify error by HTTP status code.

    Args:
        error_str: Error string that may contain HTTP status code

    Returns:
        Tuple of (is_retryable, error_message) or None if not applicable
    """
    http_status_match = re.search(r"HTTP (\d{3})", error_str)
    if not http_status_match:
        return None

    status_code = int(http_status_match.group(1))

    # Check known status codes
    if status_code in ErrorClassification.HTTP_STATUS_RULES:
        is_retryable, message = ErrorClassification.HTTP_STATUS_RULES[status_code]
        return is_retryable, message

    # Server errors are retryable
    if status_code >= 500:
        return True, f"Server error (HTTP {status_code}). Retrying..."

    return None


def classify_websocket_error(exception: Exception) -> tuple[bool, str]:
    """
    Classify WebSocket errors as retryable or permanent.

    Args:
        exception: The exception to classify

    Returns:
        Tuple of (is_retryable, error_message)
    """
    error_str = str(exception)

    # Try classification by close code
    if result := _classify_by_close_code(exception):
        return result

    # Try classification by HTTP status
    if result := _classify_by_http_status(error_str):
        return result

    # Try classification by exception type
    if result := _classify_by_exception_type(exception):
        return result

    # Check for transient keywords in error message
    if any(kw in error_str.lower() for kw in ErrorClassification.TRANSIENT_KEYWORDS):
        return True, f"Network error: {error_str}. Retrying..."

    # Default: treat as transient
    return True, f"Connection error: {error_str}. Retrying..."


def _default_trust_store_is_usable() -> bool:
    """Whether this interpreter can verify TLS with its default trust store.

    ``cafile`` is the resolved bundle -- ``SSL_CERT_FILE`` if that path exists, else the
    compiled-in default if *that* exists, else ``None``. ``openssl_cafile`` is the compiled-in
    path whether or not anything is there, so testing it would report success on exactly the
    broken installs this guards against.
    """
    paths = ssl.get_default_verify_paths()
    if paths.cafile:
        return True
    return bool(paths.capath and os.path.isdir(paths.capath))


def _fallback_ssl_context(url: str) -> ssl.SSLContext | None:
    """A certifi-backed context, but only when the interpreter has no trust store of its own.

    Some builds ship a CA path that does not exist -- a python.org macOS install whose
    ``Install Certificates.command`` was never run is the common case. Trace export survives it
    because ``requests`` bundles certifi, while ``websockets`` uses the default context, so the
    connector alone fails TLS and it reads like a platform outage.

    Returns ``None`` whenever the default store works, so healthy machines keep their system and
    corporate roots and a genuine verification error still surfaces. Also ``None`` for a plain
    ``ws://`` URL: there is no TLS to verify, and ``websockets`` raises ``ValueError`` on an
    ``ssl`` argument for a non-TLS URI, which would break local development on exactly the
    interpreters this is meant to rescue.
    """
    if not url.lower().startswith("wss://"):
        return None
    if _default_trust_store_is_usable():
        return None
    try:
        import certifi
    except ImportError:  # pragma: no cover - certifi ships with requests, a hard dependency
        return None

    logger.warning(
        "This interpreter has no usable default CA bundle (%s does not exist); "
        "verifying the connector's TLS connection with certifi instead.",
        ssl.get_default_verify_paths().openssl_cafile,
    )
    return ssl.create_default_context(cafile=certifi.where())


class WebSocketConnection:
    """Manages WebSocket connection with auto-reconnect."""

    def __init__(
        self,
        url: str,
        headers: Dict[str, str],
        on_message: Callable[[Dict[str, Any]], Coroutine[Any, Any, None]],
        on_connect: Optional[Callable[[], Coroutine[Any, Any, None]]] = None,
        on_connection_failed: Optional[Callable[[str], None]] = None,
        ping_interval: int = RetryConfig.DEFAULT_PING_INTERVAL,
        ping_timeout: int = RetryConfig.DEFAULT_PING_TIMEOUT,
        max_retries: int = RetryConfig.DEFAULT_MAX_RETRIES,
    ):
        """
        Initialize WebSocket connection manager.

        Args:
            url: WebSocket URL to connect to
            headers: Headers to send with connection request
            on_message: Callback for handling incoming messages
            on_connect: Optional callback called when connection is established (or re-established)
            on_connection_failed: Optional callback called when connection permanently fails
            ping_interval: Interval between ping messages (seconds)
            ping_timeout: Timeout for pong response (seconds)
            max_retries: Maximum number of connection retry attempts (default: 10)
        """
        self.url = url
        self.headers = headers
        self.on_message = on_message
        self.on_connect = on_connect
        self.on_connection_failed = on_connection_failed
        self.ping_interval = ping_interval
        self.ping_timeout = ping_timeout
        self.max_retries = max_retries

        self.state = ConnectionState.DISCONNECTED
        self.websocket: Optional[ClientConnection] = None
        # Where the message came from that is being handled: by then, `websocket` may be a new one.
        self.received_on: Optional[ClientConnection] = None
        self._connection_task: Optional[asyncio.Task] = None
        self._thread: Optional[NetworkThread] = None
        self._should_reconnect = True
        self._failure_reason: Optional[str] = None
        # When the current socket came up (monotonic), or None.
        self._connected_at: Optional[float] = None

    def _log_state_change(self, new_state: ConnectionState, context: str = "") -> None:
        """
        Log connection state changes with context.

        Args:
            new_state: The new connection state
            context: Additional context about the state change
        """
        old_state = self.state
        if old_state != new_state:
            context_msg = f" ({context})" if context else ""
            logger.info(
                f"Connection state: {old_state.value} -> {new_state.value}{context_msg} "
                f"[url={self.url}, ping_interval={self.ping_interval}s, "
                f"ping_timeout={self.ping_timeout}s]"
            )
        self.state = new_state

    async def connect(self) -> None:
        """Establish WebSocket connection."""
        if self.state in (ConnectionState.CONNECTED, ConnectionState.CONNECTING):
            logger.warning("Connection already active")
            return

        self._log_state_change(ConnectionState.CONNECTING, "initiating connection")
        if self._thread:
            await self._thread.end()  # the last steps of an earlier connection
            self._log_state_change(ConnectionState.CONNECTING, "initiating connection")
        self._should_reconnect = True

        self._thread = NetworkThread()
        self._connection_task = asyncio.create_task(
            self._thread.run(self._maintain_connection, self._close_socket)
        )

    async def disconnect(self) -> None:
        """Close WebSocket connection gracefully."""
        self._should_reconnect = False
        self._log_state_change(ConnectionState.CLOSED, "user requested disconnect")

        if self._connection_task:
            self._connection_task.cancel()
            try:
                await self._connection_task
            except (asyncio.CancelledError, Exception):
                # Ignore all exceptions from connection task
                pass
            self._connection_task = None
        # The thread may have reported on its last steps meanwhile.
        self._log_state_change(ConnectionState.CLOSED, "disconnected")

    async def _close_socket(self, for_good: bool) -> None:
        """Say goodbye properly, so that what is still being sent arrives."""
        if for_good:
            self._should_reconnect = False
        if self.websocket:
            try:
                await self.websocket.close()
            except Exception:
                pass  # Ignore errors during close

    async def send(self, message: Dict[str, Any]) -> None:
        """
        Send a message through the WebSocket.

        Args:
            message: Message dictionary to send
        """
        websocket = self.websocket  # the thread can replace it at any moment
        if not websocket or self.state != ConnectionState.CONNECTED:
            logger.error(f"Cannot send message: not connected (state={self.state.value})")
            raise RuntimeError("WebSocket not connected")

        try:
            message_type = message.get("type", "unknown")
            sending = websocket.send(json.dumps(message))
            await (self._thread.call(sending) if self._thread else sending)
            logger.debug(f"Message sent successfully: type={message_type}")
        except Exception as e:
            logger.error(f"Error sending message: {e}")
            raise

    async def _maintain_connection(self) -> None:
        """Maintain persistent connection with auto-reconnect using tenacity."""
        logger.info("Starting connection maintenance loop")

        # Outer loop: restart tenacity after successful connections or exhausted retries
        # This ensures the retry counter resets after each successful connection
        while self._should_reconnect:
            attempt_number = 0

            try:
                async for attempt in AsyncRetrying(
                    stop=stop_after_attempt(self.max_retries),
                    wait=wait_exponential(
                        multiplier=RetryConfig.BACKOFF_MULTIPLIER,
                        min=RetryConfig.BACKOFF_MIN,
                        max=RetryConfig.BACKOFF_MAX,
                    ),
                    reraise=False,  # Don't reraise - we want to catch RetryError
                ):
                    with attempt:
                        attempt_number = attempt.retry_state.attempt_number
                        if attempt_number > 1:
                            self._log_state_change(
                                ConnectionState.RECONNECTING,
                                f"attempt {attempt_number}/{self.max_retries}",
                            )

                        try:
                            await self._attempt_single_connection()
                            # If we get here, connection was successful and closed gracefully
                            if attempt_number > 1:
                                logger.info(
                                    f"Successfully reconnected after {attempt_number} attempt(s)"
                                )
                            logger.info("Connection closed gracefully")
                            # Break from tenacity loop - outer while will create fresh retry counter
                            break
                        except Exception as e:
                            # Classify the error
                            is_retryable, error_message = classify_websocket_error(e)

                            if not is_retryable:
                                # Permanent error - don't retry
                                logger.error(f"Permanent connection failure:\n{error_message}")
                                logger.error("Not retrying: this will not resolve on its own.")
                                self._log_state_change(ConnectionState.FAILED, "permanent error")
                                self._failure_reason = error_message

                                # Call failure callback if provided
                                if self.on_connection_failed:
                                    try:
                                        self.on_connection_failed(error_message)
                                    except Exception as callback_error:
                                        logger.error(f"Error in failure callback: {callback_error}")

                                # Exit completely for permanent failures
                                return

                            if self._dropped_after_stable_connection():
                                # A healthy connection dropped: reconnect now with a
                                # fresh retry counter, not where earlier drops left it.
                                logger.warning(f"{error_message} Reconnecting.")
                                break

                            # Transient error - will retry
                            if attempt_number == 1:
                                # First failure - log the full message
                                logger.error(error_message)
                            else:
                                # Subsequent failures - shorter message
                                logger.warning(
                                    f"Attempt {attempt_number}/{self.max_retries} failed. "
                                    "Retrying..."
                                )

                            # Re-raise to trigger retry
                            raise TransientConnectionError(error_message) from e

                # If we broke out successfully, continue outer loop with fresh counter
                continue

            except RetryError as e:
                # Fast retries exhausted - enter slow retry mode
                self._log_state_change(
                    ConnectionState.RECONNECTING,
                    f"fast retries ({self.max_retries}) exhausted, entering slow retry mode",
                )
                last_error = (
                    e.last_attempt.exception()
                    if e.last_attempt and e.last_attempt.exception()
                    else None
                )

                if last_error:
                    _, error_message = classify_websocket_error(last_error)
                else:
                    error_message = "Connection failed after maximum retries"

                logger.warning(
                    f"Failed {self.max_retries} consecutive attempts. "
                    f"Last error: {error_message}\n"
                    f"Entering slow retry mode (will retry every "
                    f"{RetryConfig.SLOW_RETRY_INTERVAL}s)..."
                )

                # Wait before retrying with fresh counter
                await asyncio.sleep(RetryConfig.SLOW_RETRY_INTERVAL)
                # Outer while loop will restart with fresh tenacity counter

        # Only reached if self._should_reconnect becomes False
        if self.state not in (ConnectionState.FAILED, ConnectionState.CLOSED):
            self._log_state_change(ConnectionState.DISCONNECTED, "connection closed")
        logger.info("Connection maintenance loop ended")

    def _dropped_after_stable_connection(self) -> bool:
        """Whether the socket that just failed had stayed up for a while.

        A socket that fails right after connecting does not count, so a server that
        accepts and then drops at once still gets the growing backoff.
        """
        connected_at, self._connected_at = self._connected_at, None
        if connected_at is None:
            return False
        return time.monotonic() - connected_at >= RetryConfig.STABLE_CONNECTION_SECONDS

    async def _attempt_single_connection(self) -> None:
        """Attempt a single WebSocket connection."""
        if self._thread:
            await self._thread.app_running()
        logger.debug(f"Attempting WebSocket connection to {self.url}")
        # Omit the kwarg entirely when the default store works, so healthy machines keep
        # websockets' own context untouched.
        ssl_context = _fallback_ssl_context(self.url)
        extra = {"ssl": ssl_context} if ssl_context else {}
        async with websockets.connect(
            self.url,
            additional_headers=self.headers,
            ping_interval=self.ping_interval,
            ping_timeout=self.ping_timeout,
            max_size=MAX_INBOUND_MESSAGE_BYTES,
            **extra,
        ) as websocket:
            self.websocket = websocket
            self._connected_at = time.monotonic()
            self._log_state_change(ConnectionState.CONNECTED, "websocket established")

            # Trigger on_connect callback (for registration)
            if self.on_connect:
                await self._call_back(self.on_connect)

            # Listen for messages (blocks until connection closes)
            logger.debug("Starting message listener loop")
            try:
                await self._listen_for_messages(websocket)
            finally:
                # Sends during the reconnect backoff fail fast instead of on a dead socket.
                if self.websocket is websocket:
                    self.websocket = None
                if self.state == ConnectionState.CONNECTED:
                    self._log_state_change(ConnectionState.RECONNECTING, "socket closed")
            logger.debug("Message listener loop ended")

    async def _listen_for_messages(self, websocket: ClientConnection) -> None:
        """Listen for incoming messages."""
        async for message in websocket:
            try:
                data = json.loads(message)
                if data.get("type") == MessageType.PING.value:
                    # Here, not in a handler: it must not wait for an agent that blocks the app.
                    await websocket.send(json.dumps({"type": MessageType.PONG.value}))
                else:
                    await self._call_back(self._receive, websocket, data)
            except json.JSONDecodeError as e:
                logger.error(f"Failed to decode message: {e}")
            except Exception as e:
                logger.error(f"Error handling message: {e}")

    async def _receive(self, websocket: ClientConnection, data: Dict[str, Any]) -> None:
        self.received_on = websocket
        await self.on_message(data)

    async def _call_back(self, handler: Callable[..., Coroutine], *args: Any) -> None:
        if self._thread:
            self._thread.on_app(handler, *args)
        else:
            await handler(*args)
