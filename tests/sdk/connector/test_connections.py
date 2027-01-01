"""Sync agents that share an async HTTP client, called side by side on loops of their own."""

import asyncio
import importlib
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from rhesis.sdk.connector import connections
from rhesis.sdk.connector.executor import TestExecutor as Executor
from tests.sdk.connector.conftest import Framework


class _Model(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"  # keeps connections open, as model providers do

    def do_GET(self):
        time.sleep(0.01)
        body = self.path[1:].encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture(scope="module")
def url():
    with ThreadingHTTPServer(("127.0.0.1", 0), _Model) as server:
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        yield f"http://127.0.0.1:{server.server_port}"
        server.shutdown()


@pytest.fixture(params=["httpx", "httpx2"])
def client(request):
    return pytest.importorskip(request.param).AsyncClient(timeout=5)


def _run_sync(ask):
    return Framework(ask).run_sync


def _asyncio_run(ask):
    return lambda message: asyncio.run(ask(message))


async def _run(func, count):
    calls = [Executor().execute(func, "agent", {"message": i}) for i in range(count)]
    return [r["output"] or r["error"] for r in await asyncio.wait_for(asyncio.gather(*calls), 20)]


@pytest.mark.parametrize("style", [_run_sync, _asyncio_run])
@pytest.mark.asyncio
async def test_agents_share_a_client_while_the_app_uses_it(url, client, style):
    async def ask(message):
        return (await client.get(f"{url}/{message}")).text

    def agent(message):
        return style(ask)(message)

    expected = [str(i) for i in range(20)]
    for _ in range(2):  # the second time on connections that were kept open
        tests, asynchronous, *own = await asyncio.gather(
            _run(agent, 20), _run(ask, 20), *[ask(i) for i in range(20)]
        )
        assert (tests, asynchronous, own) == (expected, expected, expected)


@pytest.mark.asyncio
async def test_an_agent_that_blocks_does_not_hold_up_the_app(url, client):
    """A sync guardrail or a blocking tool inside async code, for example."""

    async def ask(message):
        time.sleep(0.5)
        return (await client.get(f"{url}/{message}")).text

    def agent(message):
        return Framework(ask).run_sync(message)

    longest, last = 0.0, time.monotonic()
    calls = asyncio.create_task(_run(agent, 4))
    while not calls.done():
        await asyncio.sleep(0.005)
        longest, last = max(longest, time.monotonic() - last), time.monotonic()
    assert await calls == ["0", "1", "2", "3"]
    assert longest < 0.4


@pytest.mark.asyncio
async def test_the_apps_own_connections_are_left_alone(url, client):
    pool = client._transport._pool
    await client.get(url)
    before = pool.connections

    async def ask(message):
        return (await client.get(f"{url}/{message}")).text

    def agent(message):
        return Framework(ask).run_sync(message)

    assert await _run(agent, 5) == ["0", "1", "2", "3", "4"]
    assert pool.connections == before
    # Outside of a call, a loop of the app's own uses the client as it always did.
    assert connections._own_pool(pool) is pool


@pytest.mark.asyncio
async def test_a_client_closed_in_the_agent_closes_its_connections(url, client):
    library = importlib.import_module(type(client).__module__.split(".")[0])
    seen = []

    async def ask(message):
        async with library.AsyncClient() as own:
            reply = (await own.get(f"{url}/{message}")).text
            pool = connections._own_pool(own._transport._pool)
            seen.extend(pool.connections)
        return reply

    def agent(message):
        return asyncio.run(ask(message))

    assert await _run(agent, 1) == ["0"]
    assert [connection.is_closed() for connection in seen] == [True]


@pytest.mark.asyncio
async def test_connections_of_finished_loops_are_not_kept(url, client):
    async def ask(message):
        return (await client.get(f"{url}/{message}")).text

    def agent(message):
        return asyncio.run(ask(message))

    await _run(agent, 10)
    await _run(agent, 1)
    assert len(connections._pools[client._transport._pool]) == 1
