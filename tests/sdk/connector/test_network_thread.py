"""The connection outlives an agent that blocks the app's event loop."""

import asyncio
import contextlib
import contextvars
import gc
import json
import threading
import time

import pytest
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed

from rhesis.sdk.connector.connection import WebSocketConnection
from rhesis.sdk.connector.network_thread import NetworkThread
from rhesis.sdk.connector.types import ConnectionState


class Platform:
    """A server that, like the real one, closes a connection that leaves its pings unanswered."""

    def __init__(self):
        self.connections = 0
        self.greeting = None
        self.received = []
        self.closed = []
        self._ready = threading.Event()
        self._loop = asyncio.new_event_loop()
        threading.Thread(target=self._loop.run_until_complete, args=[self._run()]).start()
        assert self._ready.wait(5)

    async def _run(self):
        self._stop = asyncio.Event()
        async with serve(
            self._serve, "127.0.0.1", 0, ping_interval=0.2, ping_timeout=0.2, max_size=None
        ) as srv:
            self.url = f"ws://127.0.0.1:{srv.sockets[0].getsockname()[1]}"
            self._ready.set()
            await self._stop.wait()

    async def _serve(self, socket):
        self.connections += 1
        self._socket = socket
        try:
            await socket.send(json.dumps(self.greeting or {"n": self.connections}))
            async for message in socket:
                self.received.append(json.loads(message))
                # The client may have closed already, with messages still to read here.
                with contextlib.suppress(ConnectionClosed):
                    await socket.send(json.dumps({"ack": True}))
        except ConnectionClosed:
            pass
        self.closed.append(socket.close_code)

    def drop(self):
        self._loop.call_soon_threadsafe(self._socket.transport.abort)

    def stop(self):
        self._loop.call_soon_threadsafe(self._stop.set)


@pytest.fixture
def platform():
    server = Platform()
    yield server
    server.stop()


async def _until(condition, seconds=5):
    end = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < end, "waited too long"
        await asyncio.sleep(0.01)


def _connection(platform, handler):
    return WebSocketConnection(url=platform.url, headers={}, on_message=handler)


@pytest.mark.asyncio
async def test_an_agent_that_blocks_keeps_its_connection_and_sends_its_reply(platform):
    async def agent(message):
        if "n" in message:
            time.sleep(1)
            await connection.send({"reply": message["n"]})

    connection = _connection(platform, agent)
    await connection.connect()
    await _until(lambda: platform.received)
    assert platform.received == [{"reply": 1}]
    assert (platform.connections, platform.closed) == (1, [])
    await connection.disconnect()
    assert connection.state == ConnectionState.CLOSED


@pytest.mark.asyncio
async def test_messages_are_handled_on_the_apps_loop_in_order_with_its_context(platform):
    tenant = contextvars.ContextVar("tenant", default=None)
    tenant.set("acme")
    seen = []

    async def handler(message):
        seen.append((list(message), asyncio.get_running_loop(), tenant.get()))

    connection = _connection(platform, handler)
    await connection.connect()
    await _until(lambda: seen)
    await connection.send({})
    await _until(lambda: len(seen) == 2)
    loop = asyncio.get_running_loop()
    assert seen == [(["n"], loop, "acme"), (["ack"], loop, "acme")]
    await connection.disconnect()


def _connector_threads():
    return [t for t in threading.enumerate() if t.name == "rhesis-connector"]


@pytest.mark.parametrize("ending", ["disconnect", "app ends", "loop is closed"])
def test_the_connection_ends_with_the_app(platform, ending):
    async def handler(message):
        pass

    connection = _connection(platform, handler)

    async def app():
        await connection.connect()
        await _until(lambda: platform.connections)
        await _until(lambda: connection.state == ConnectionState.CONNECTED)
        if ending == "disconnect":
            await connection.disconnect()

    if ending == "loop is closed":
        loop = asyncio.new_event_loop()
        loop.run_until_complete(app())
        loop.close()
    else:
        asyncio.run(app())
    asyncio.run(_until(lambda: platform.closed and not _connector_threads()))
    assert platform.closed == [1000]


@pytest.mark.asyncio
async def test_a_handler_that_fails_does_not_end_the_connection(platform, caplog):
    async def handler(message):
        raise ValueError("bad message")

    connection = _connection(platform, handler)
    await connection.connect()
    await _until(lambda: "bad message" in caplog.text)
    await connection.send({"still": "here"})
    await _until(lambda: platform.received)
    await connection.disconnect()


@pytest.mark.asyncio
async def test_what_is_being_sent_arrives_before_the_connection_closes(platform):
    async def handler(message):
        pass

    connection = _connection(platform, handler)
    await connection.connect()
    await _until(lambda: connection.state == ConnectionState.CONNECTED)
    sending = [asyncio.create_task(connection.send({"text": "x" * 900_000})) for _ in range(6)]
    await asyncio.gather(*sending)
    await connection.disconnect()
    await _until(lambda: platform.closed)
    assert (len(platform.received), platform.closed) == (6, [1000])


@pytest.mark.asyncio
@pytest.mark.parametrize("delay", [None, 0, 0.001, 0.005, 0.02])
async def test_disconnecting_at_any_moment_leaves_nothing_behind(platform, delay, recwarn):
    async def handler(message):
        pass

    for _ in range(10):
        connection = _connection(platform, handler)
        await connection.connect()
        if delay is not None:
            await asyncio.sleep(delay)
        await connection.disconnect()
        assert connection.state == ConnectionState.CLOSED
    await _until(lambda: not _connector_threads())
    gc.collect()
    assert not [str(w.message) for w in recwarn if "never awaited" in str(w.message)]


@pytest.mark.asyncio
async def test_the_thread_ends_also_when_nobody_waits_for_it(platform):
    async def handler(message):
        pass

    connection = _connection(platform, handler)
    await connection.connect()
    await _until(lambda: connection.state == ConnectionState.CONNECTED)
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(connection.disconnect(), 0.0001)
    await _until(lambda: platform.closed and not _connector_threads())


@pytest.mark.asyncio
async def test_a_handler_ends_with_the_connection(platform):
    ended = []

    async def handler(message):
        try:
            await asyncio.sleep(30)
        finally:
            ended.append(message)

    connection = _connection(platform, handler)
    await connection.connect()
    await _until(lambda: connection._thread._handlers)
    await asyncio.sleep(0.01)
    await connection.disconnect()
    await _until(lambda: ended)


@pytest.mark.asyncio
async def test_the_platforms_own_ping_is_answered_while_an_agent_blocks(platform):
    platform.greeting = {"type": "ping"}

    async def handler(message):
        pass

    connection = _connection(platform, handler)
    await connection.connect()
    await asyncio.sleep(0.05)
    time.sleep(0.5)
    assert {"type": "pong"} in platform.received
    await connection.disconnect()


@pytest.mark.asyncio
async def test_a_late_message_is_known_to_come_from_the_earlier_socket(platform):
    """The app blocks while one socket is replaced by the next."""
    seen = []

    async def handler(message):
        seen.append((message["n"], connection.received_on is connection.websocket))

    connection = _connection(platform, handler)
    await connection.connect()
    end = time.monotonic() + 8
    while platform.connections < 1 and time.monotonic() < end:
        time.sleep(0.01)
        await asyncio.sleep(0)
    platform.drop()
    while platform.connections < 2 and time.monotonic() < end:
        time.sleep(0.01)  # the app's loop is blocked
    time.sleep(0.1)
    await _until(lambda: len(seen) == 2)
    assert seen == [(1, False), (2, True)]
    await connection.disconnect()


@pytest.mark.asyncio
async def test_a_call_made_as_the_thread_ends_does_not_wait_forever():
    """The thread's loop has done its last step but is not closed yet."""
    last_step, go_on = threading.Event(), threading.Event()

    async def work():
        await asyncio.sleep(0.02)

    async def close(for_good):
        pass

    async def call():
        return 1

    thread = NetworkThread()
    running = asyncio.create_task(thread.run(work, close))
    await asyncio.sleep(0)
    really_close = thread._loop.close

    def paused_close():
        last_step.set()
        go_on.wait(5)
        really_close()

    thread._loop.close = paused_close
    await _until(last_step.is_set)
    calling = asyncio.create_task(thread.call(call()))
    await asyncio.sleep(0.02)
    go_on.set()
    with pytest.raises(ConnectionError):
        await asyncio.wait_for(calling, 5)
    await running
    with pytest.raises(ConnectionError):
        await thread.call(call())


@pytest.mark.asyncio
async def test_connecting_again_from_a_handler(platform):
    async def handler(message):
        if message["n"] == 1:
            await connection.disconnect()
            await connection.connect()

    connection = _connection(platform, handler)
    await connection.connect()
    await _until(lambda: platform.connections == 2)
    await _until(lambda: connection.state == ConnectionState.CONNECTED)
    await asyncio.sleep(0.05)
    assert (connection.state, platform.closed) == (ConnectionState.CONNECTED, [1000])
    await connection.disconnect()


@pytest.mark.asyncio
async def test_disconnect_does_not_wait_for_a_slow_address_lookup(monkeypatch):
    looking_up = threading.Event()

    def slow_lookup(*args, **kwargs):
        looking_up.set()
        time.sleep(2)
        raise OSError("no such host")

    async def handler(message):
        pass

    monkeypatch.setattr("socket.getaddrinfo", slow_lookup)
    connection = WebSocketConnection(url="ws://slow.invalid", headers={}, on_message=handler)
    await connection.connect()
    await _until(looking_up.is_set)
    start = time.monotonic()
    await connection.disconnect()
    assert time.monotonic() - start < 1


def test_an_app_whose_loop_stands_still_is_not_shown_as_connected(platform, monkeypatch):
    monkeypatch.setattr(NetworkThread, "APP_IDLE_SECONDS", 0.2)
    monkeypatch.setattr(NetworkThread, "APP_CHECK_SECONDS", 0.05)

    async def handler(message):
        pass

    connection = _connection(platform, handler)
    loop = asyncio.new_event_loop()
    loop.run_until_complete(connection.connect())
    loop.run_until_complete(_until(lambda: connection.state == ConnectionState.CONNECTED))
    time.sleep(0.8)
    assert (platform.connections, platform.closed) == (1, [1000])

    # It comes back with the loop.
    loop.run_until_complete(_until(lambda: platform.connections == 2))
    loop.run_until_complete(connection.disconnect())
    loop.close()


@pytest.mark.asyncio
async def test_an_unexpected_error_is_logged(caplog):
    async def handler(message):
        pass

    connection = WebSocketConnection(
        url="ws://127.0.0.1:1", headers={}, on_message=handler, max_retries=None
    )
    await connection.connect()
    await _until(lambda: "The connection to Rhesis ended" in caplog.text)
    assert "TypeError" in caplog.text
    await connection.disconnect()
