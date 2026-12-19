"""Explorer's reads of shared JSONB columns: the topic-marker label on ``Test.test_metadata``
and the ``TestSet.attributes["adaptive_settings"]`` models.

Both columns are shared with non-explorer writers (garak, general test-set attribute
generation), so models here use ``extra="allow"`` to round-trip unrecognized keys
losslessly instead of raising or dropping them.

Contract: every ``parse_*`` is total (never raises -- garbage input becomes an
all-defaults model). Dumping is always ``model_dump(mode="json", exclude_none=True)``
at the call site, so a ``None`` field comes back as an absent key, not ``null``.
"""

import logging
from typing import Any, Dict, Final, Mapping, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, ValidationError, field_validator

from rhesis.backend.app.utils.uuid_utils import sanitize_uuid_field

logger = logging.getLogger(__name__)

TOPIC_MARKER_LABEL: Final[str] = "topic_marker"


class ExplorerAdaptiveSettings(BaseModel):
    """``TestSet.attributes["adaptive_settings"]``."""

    model_config = ConfigDict(extra="allow", validate_assignment=True)

    default_endpoint_id: Optional[UUID] = None

    @field_validator("default_endpoint_id", mode="before")
    @classmethod
    def _validate_default_endpoint_id(cls, v: Any) -> Optional[str]:
        return sanitize_uuid_field(v)


class ExplorerTestSetAttributes(BaseModel):
    """Read-only view of ``TestSet.attributes``, for reading ``adaptive_settings``.

    Explorer ownership itself lives on ``models.TestSet.explorer_row``, not here.
    """

    model_config = ConfigDict(extra="allow")

    adaptive_settings: Optional[ExplorerAdaptiveSettings] = None

    @property
    def default_endpoint_id(self) -> Optional[UUID]:
        return self.adaptive_settings.default_endpoint_id if self.adaptive_settings else None


def topic_marker_metadata() -> Dict[str, Any]:
    """``test_metadata`` of a topic marker row."""
    return {"label": TOPIC_MARKER_LABEL}


def is_topic_marker(metadata: Any) -> bool:
    """Whether ``Test.test_metadata`` marks the row as a topic marker."""
    return isinstance(metadata, dict) and metadata.get("label") == TOPIC_MARKER_LABEL


def parse_explorer_adaptive_settings(
    raw: Optional[Mapping[str, Any]],
) -> ExplorerAdaptiveSettings:
    """Parse ``TestSet.attributes["adaptive_settings"]``. Never raises -- see module docstring."""
    try:
        return ExplorerAdaptiveSettings.model_validate(raw or {})
    except ValidationError:
        logger.warning("Failed to parse explorer adaptive settings %r; using defaults", raw)
        return ExplorerAdaptiveSettings()


def parse_explorer_test_set_attributes(
    raw: Optional[Mapping[str, Any]],
) -> ExplorerTestSetAttributes:
    """Parse ``TestSet.attributes``. Never raises -- see module docstring."""
    try:
        return ExplorerTestSetAttributes.model_validate(raw or {})
    except ValidationError:
        logger.warning("Failed to parse explorer test set attributes %r; using defaults", raw)
        return ExplorerTestSetAttributes()
