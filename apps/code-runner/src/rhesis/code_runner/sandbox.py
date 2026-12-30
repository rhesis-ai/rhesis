"""One unit of user code in a fresh CPython, compiled to WebAssembly and run by Wasmtime."""

import json
import math
import os
import threading
import time
from pathlib import Path

import wasmtime

from rhesis.code_runner.limits import GUEST_MEMORY_BYTES, MAX_RESULT_BYTES

GUEST_DIR = Path("/guest")
MODULE = GUEST_DIR / "python.cwasm"

_TICK_SECONDS = 0.01
_ENOSYS = 52  # WASI's number, not Linux's
_START = "import sys; sys.path.append('/packages'); from code_runtime.main import main; main()"


def _config() -> wasmtime.Config:
    config = wasmtime.Config()
    config.epoch_interruption = True
    return config


def compile_module(wasm: Path, target: str) -> None:
    """Compile Python once, at image build time. Naming the target keeps the build machine's
    own CPU features out, so the result loads on any CPU of that architecture."""
    config = _config()
    config.target = target
    engine = wasmtime.Engine(config)
    MODULE.write_bytes(wasmtime.Module.from_file(engine, str(wasm)).serialize())


class Sandbox:
    """Loaded once, before any fork. Running a unit starts threads, so only a forked child may."""

    def __init__(self) -> None:
        self._engine = wasmtime.Engine(_config())
        self._module = wasmtime.Module.deserialize_file(self._engine, str(MODULE))
        self._linker = wasmtime.Linker(self._engine)
        self._linker.allow_shadowing = True
        self._linker.define_wasi()
        for wanted in self._module.imports:
            # Sleeping happens in the host, where the time limit can't interrupt it.
            if wanted.name == "poll_oneoff":
                self._linker.define_func(
                    wanted.module, wanted.name, wanted.type, lambda *args: _ENOSYS
                )

    def start_clock(self) -> None:
        """Time limits count ticks of this clock."""

        def tick() -> None:
            while True:
                time.sleep(_TICK_SECONDS)
                self._engine.increment_epoch()

        threading.Thread(target=tick, daemon=True).start()

    def run(self, code: str, unit: dict, seconds: float) -> dict:
        started = time.monotonic()
        result = self._run(json.dumps({"code": code, "unit": unit}).encode(), seconds)
        result["duration_ms"] = round((time.monotonic() - started) * 1000, 1)
        return result

    def _run(self, request: bytes, seconds: float) -> dict:
        output = bytearray()

        def collect(chunk: bytes) -> int:
            if len(output) + len(chunk) > MAX_RESULT_BYTES:
                raise ValueError("too much output")
            output.extend(chunk)
            return len(chunk)

        stdin = os.memfd_create("unit")
        try:
            with open(stdin, "wb", closefd=False) as file:
                file.write(request)
            wasi = wasmtime.WasiConfig()
            wasi.argv = ["python", "-I", "-S", "-B", "-c", _START]
            wasi.preopen_dir(str(GUEST_DIR / "lib"), "/lib", False)
            wasi.preopen_dir(str(GUEST_DIR / "packages"), "/packages", False)
            wasi.stdin_file = f"/proc/self/fd/{stdin}"
            wasi.stdout_custom = collect

            store = wasmtime.Store(self._engine)
            store.set_wasi(wasi)
            store.set_limits(memory_size=GUEST_MEMORY_BYTES)
            store.set_epoch_deadline(max(1, math.ceil(seconds / _TICK_SECONDS)))
            try:
                instance = self._linker.instantiate(store, self._module)
                instance.exports(store)["_start"](store)
            except wasmtime.ExitTrap:
                pass
            except wasmtime.Trap as trap:
                return _trapped(trap, seconds)
            except wasmtime.WasmtimeError:
                return failure("error", "SandboxError", "The function did not finish normally.")
        finally:
            os.close(stdin)

        # The runtime prints its answer as the last line. Anything the code wrote straight to
        # file descriptor 1 comes before it.
        try:
            result = json.loads(bytes(output).rpartition(b"\n")[2])
        except (ValueError, RecursionError):
            result = None
        if not isinstance(result, dict):
            return failure("error", "NoResult", "The function ended without returning a result.")
        return result


def failure(status: str, error_type: str, message: str) -> dict:
    return {"status": status, "error": {"type": error_type, "message": message}}


def _trapped(trap: wasmtime.Trap, seconds: float) -> dict:
    code = trap.trap_code
    if code == wasmtime.TrapCode.INTERRUPT:
        return failure("timeout", "TimeoutError", f"The function took longer than {seconds:.3g} s.")
    if code == wasmtime.TrapCode.STACK_OVERFLOW:
        return failure("error", "RecursionError", "The function called itself too many times.")
    return failure("crashed", "SandboxCrash", "The function crashed Python.")
