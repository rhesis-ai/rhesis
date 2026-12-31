# Code runner

Runs the Python metrics users write. It gets the code and the data in one request and returns scores. It has no secrets and no network.

## How a request runs

1. The server (`server.py`) takes `POST /run`, checks its shape and waits for a free slot. A freed slot goes to the organization with the fewest requests running (`slots.py`), named in the `X-Rhesis-Organization` header.
2. A helper process (`zygote.py`), which loaded the sandbox once at startup, forks a new process for the request. One request is one metric of one organization, so two organizations never share a process.
3. That process gives up what it doesn't need (`lockdown.py`): new processes, sockets, and access to other processes.
4. Each unit runs in a fresh Python compiled to WebAssembly (`sandbox.py`), with 256 MB and 5 seconds. A request has 30 seconds in total. The limits are in `limits.py`.
5. The server checks every field of the answer (`requests.py`).

At startup, `selfcheck.py` looks for secrets and an open network, and stops the runner if it finds either. It checks the network again every few minutes.

`guest/code_runtime` calls the user's function inside the sandbox. The runner knows nothing about Rhesis: what a unit holds is up to the caller.

## API

`POST /run`

```json
{
  "code": "def evaluate(output, trace):\n    return len(trace.context) > 0",
  "units": [{"output": "...", "trace": {"context": ["..."]}}]
}
```

A unit is any JSON object, and `evaluate` declares the fields it wants. Objects can be read as `trace["context"]` or `trace.context`. The body can be up to 4 MB.

`evaluate` returns a number, `True` or `False`, or a dict with `score` and optionally `reason` and `details`.

The answer has one result per unit, in the same order:

```json
{
  "results": [
    {
      "status": "ok",
      "score": 1.0,
      "reason": null,
      "details": null,
      "stdout": "",
      "error": null,
      "duration_ms": 50.1
    }
  ]
}
```

`status` is `ok`, `error` (the code raised, or returned something unusable), `timeout` or `crashed` (the code broke Python or the sandbox). `error` has `type`, `message`, `line` and `traceback`. The runner answers 503 when no slot frees within 7 seconds, and the caller should retry.

`GET /health` answers 200 when the runner can take requests.

## Settings

| Variable | Default | Meaning |
| --- | --- | --- |
| `CODE_RUNNER_SLOTS` | 2 | Requests at the same time. Use one per CPU, and 450 MB of memory for each. |
| `CODE_RUNNER_SOCKET` | | Unix socket to listen on, instead of port 8080 |
| `CODE_RUNNER_ALLOW_NETWORK` | false | Skip the network check. For development only. |

The runner refuses to start when it finds any environment variable it doesn't know.

## Development

`./rh dev code-runner` builds the image and starts it on port 8083. It always runs in Docker, because it needs Linux.

The tests build the image and need Docker:

```bash
uvx --with pyyaml pytest tests/code_runner
```

## Updating

- Wasmtime: change the version and both checksums in the `Dockerfile`. Stay on a long-term support version (multiples of 12), and keep the same major version as `wasmtime` in `pyproject.toml`.
- Python for WebAssembly: change the version and checksum in the `Dockerfile`. The base image must have the same minor version.
- Packages that metrics can import: the `guest` group in `pyproject.toml`, then `uv lock`. Pure Python only.

The "Code runner updates" workflow opens an issue when a new patch release of the first two is out.
