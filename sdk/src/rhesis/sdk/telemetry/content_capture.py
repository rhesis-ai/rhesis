"""The content-capture opt-out, shared by every SDK tracing path.

Free of other SDK imports, so any module can import it without a cycle.
"""

import os

# Opt-out env var for message/tool content capture. When truthy, integrations
# disable their framework's sensitive-data capture so prompts, completions,
# and tool arguments/results are NOT captured into spans.
DISABLE_CONTENT_CAPTURE_ENV = "RHESIS_DISABLE_CONTENT_CAPTURE"

# Truthy string values for opt-in/out env vars.
TRUTHY_ENV_VALUES = frozenset({"1", "true", "yes", "on"})


def content_capture_enabled() -> bool:
    """Return whether frameworks should capture message/tool content into spans.

    Defaults to ``True`` because the whole point of the Rhesis integration is
    to ship prompts/completions/tool I/O to the backend so they render in the
    trace UI. Privacy-sensitive deployments can opt out by setting
    ``RHESIS_DISABLE_CONTENT_CAPTURE`` to a truthy value (``1``/``true``/
    ``yes``/``on``).
    """
    raw = os.getenv(DISABLE_CONTENT_CAPTURE_ENV)
    if raw is None:
        return True
    return raw.strip().lower() not in TRUTHY_ENV_VALUES
