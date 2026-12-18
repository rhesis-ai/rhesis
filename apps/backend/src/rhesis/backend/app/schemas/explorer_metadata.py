"""Pydantic validation for the JSONB dicts Explorer reads and writes directly:
``Test.test_metadata`` and ``TestSet.attributes["adaptive_settings"]``.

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
#: The keys Explorer kept its own results under before results moved to test runs.
EXPLORER_RESULT_KEYS: Final[tuple] = (
    "output",
    "label",
    "labeler",
    "model_score",
    "metrics",
    "evaluation",
)


class ExplorerTestMetadata(BaseModel):
    """``Test.test_metadata`` as Explorer reads it: only whether the row is a topic marker.

    Results live on test runs; the old result keys are no longer read.
    """

    model_config = ConfigDict(extra="allow")

    label: str = ""

    @field_validator("label", mode="before")
    @classmethod
    def _validate_label(cls, v: Any) -> str:
        return v if isinstance(v, str) else ""

    @property
    def is_topic_marker(self) -> bool:
        return self.label == TOPIC_MARKER_LABEL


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


def parse_explorer_test_metadata(raw: Optional[Mapping[str, Any]]) -> ExplorerTestMetadata:
    """Parse ``Test.test_metadata``. Never raises -- see module docstring."""
    try:
        return ExplorerTestMetadata.model_validate(raw or {})
    except ValidationError:
        logger.warning("Failed to parse explorer test metadata %r; using defaults", raw)
        return ExplorerTestMetadata()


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
