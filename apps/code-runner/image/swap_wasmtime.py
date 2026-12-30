"""Replaces the wasmtime package's library with a patched one of the same major version."""

import shutil
import subprocess
import sys
import tarfile
from importlib.metadata import version
from pathlib import Path

import wasmtime

with tarfile.open(sys.argv[1]) as archive:
    # The archive also holds min/lib/, a cut-down build the package can't use.
    [member] = [
        m for m in archive if m.name.endswith("/lib/libwasmtime.so") and "/min/" not in m.name
    ]
    patched = member.name.split("/")[0].split("-")[1].lstrip("v")
    package = version("wasmtime")
    if patched.split(".")[0] != package.split(".")[0]:
        sys.exit(f"libwasmtime {patched} doesn't match the wasmtime {package} package")
    [library] = Path(wasmtime.__file__).parent.glob("linux-*/_libwasmtime.so")
    with archive.extractfile(member) as source, library.open("wb") as target:
        shutil.copyfileobj(source, target)
# In a new process, so a library that doesn't fit the package fails the build here.
subprocess.run([sys.executable, "-c", "import wasmtime"], check=True)
print(f"wasmtime {package} now runs libwasmtime {patched}")
