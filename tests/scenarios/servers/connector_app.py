"""A tiny @endpoint app on the SDK connector: echoes the input, no model.

    RHESIS_API_KEY=... RHESIS_BASE_URL=... CONNECTOR_ENDPOINT=<name> python connector_app.py

./rh scenarios runs it on this checkout's SDK as `scenario_echo` (R3, U5), and U5 runs it again
on the rhesis-sdk release from PyPI. Prints the SDK version, then "connector started" or the
error a user would see at start. Runs until killed.
"""

import asyncio
import importlib.metadata
import os
import sys

print(f"sdk {importlib.metadata.version('rhesis-sdk')}", flush=True)
try:
    from rhesis.sdk import RhesisClient, endpoint

    client = RhesisClient.from_environment()

    @endpoint(
        name=os.environ["CONNECTOR_ENDPOINT"],
        request_mapping={"message": "{{ input }}"},
        response_mapping={"output": "{{ reply }}"},
    )
    def echo(message: str) -> dict:
        return {"reply": f"echo: {message}"}
except Exception as e:  # the refusal a user would see at start
    print(f"start error: {type(e).__name__}: {e}", flush=True)
    sys.exit(3)


async def main():
    client.start_connector()
    print("connector started", flush=True)
    await asyncio.sleep(24 * 3600)


asyncio.run(main())
