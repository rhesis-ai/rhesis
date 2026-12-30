"""Lays out what the sandbox sees: a compiled Python, its standard library and the packages."""

import compileall
import platform
import py_compile
import shutil
import sys
import zipfile
from pathlib import Path

from rhesis.code_runner.sandbox import GUEST_DIR, compile_module

# Standard library parts that need a screen, a terminal or a network, or only test Python.
UNUSED = ("test", "idlelib", "tkinter", "turtledemo", "ensurepip", "venv")


def main() -> None:
    unpacked = Path("/build/python")
    with zipfile.ZipFile(sys.argv[1]) as archive:
        archive.extractall(unpacked)
    [wasm] = unpacked.rglob("python.wasm")
    shutil.copytree(wasm.parent / "lib", GUEST_DIR / "lib")
    for name in UNUSED:
        shutil.rmtree(GUEST_DIR / "lib" / "python3.14" / name, ignore_errors=True)

    native = [str(p) for p in (GUEST_DIR / "packages").rglob("*.so")]
    if native:
        sys.exit(f"The sandbox can't load native extensions: {', '.join(native)}")

    # The guest can't save bytecode, so without this it would compile everything on every run.
    for folder in ("lib", "packages"):
        mode = py_compile.PycInvalidationMode.UNCHECKED_HASH
        if not compileall.compile_dir(
            GUEST_DIR / folder, quiet=1, invalidation_mode=mode, workers=0
        ):
            sys.exit(f"Could not compile {folder}")

    compile_module(wasm, f"{platform.machine()}-unknown-linux-gnu")


# compileall starts worker processes, which import this file again.
if __name__ == "__main__":
    main()
