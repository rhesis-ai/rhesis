"""Helpers for escaping SQL LIKE/ILIKE wildcard characters."""


def escape_like_pattern(term: str) -> str:
    """Escape SQL LIKE wildcards (``\\``, ``%``, ``_``) for ``escape='\\\\'``."""
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
