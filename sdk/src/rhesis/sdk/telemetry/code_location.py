"""The ``code.*`` attributes of a traced function: its file, first line and name.

Read once per function and kept, so a call costs a dictionary lookup.
"""

import functools
import inspect
import os
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from rhesis.telemetry.attributes import CodeAttributes


@functools.lru_cache(maxsize=256)
def _repo_root(directory: Path) -> Optional[Path]:
    for candidate in (directory, *directory.parents):
        if (candidate / ".git").exists():
            return candidate
    return None


def _shown_path(path: Path) -> str:
    """The path relative to the git repo, else to the working directory, else absolute."""
    for base in (_repo_root(path.parent), Path(os.getcwd()).resolve()):
        if base is not None and path.is_relative_to(base):
            return path.relative_to(base).as_posix()
    return path.as_posix()


@functools.lru_cache(maxsize=1024)
def _attributes_of(func: Callable[..., Any]) -> Dict[str, Any]:
    try:
        source = inspect.getsourcefile(func)
        _, line = inspect.getsourcelines(func)
    except (OSError, TypeError):
        return {}
    if not source:
        return {}
    return {
        CodeAttributes.FUNCTION_NAME: func.__qualname__,
        CodeAttributes.FILE_PATH: _shown_path(Path(source).resolve()),
        CodeAttributes.LINE_NUMBER: line,
    }


def code_attributes(func: Optional[Callable[..., Any]]) -> Dict[str, Any]:
    """``code.function.name``, ``code.file.path`` and ``code.line.number`` of ``func``;
    empty when they can't be read (a builtin, code typed into a shell)."""
    if func is None:
        return {}
    target = inspect.unwrap(getattr(func, "__func__", func))
    try:
        return _attributes_of(target)
    except TypeError:  # an unhashable callable
        return {}
