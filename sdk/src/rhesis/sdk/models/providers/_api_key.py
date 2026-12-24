import os
from typing import Optional


def resolve_api_key(api_key: Optional[str], *env_vars: str) -> str:
    """Return the first non-blank API key from ``api_key`` or ``env_vars``.

    Leading and trailing whitespace is stripped. Raises ``ValueError`` if all
    candidates are ``None``, empty, or whitespace-only.
    """
    for candidate in (api_key, *(os.getenv(name) for name in env_vars)):
        if candidate and candidate.strip():
            return candidate.strip()
    raise ValueError(f"{' or '.join(env_vars)} is not set")
