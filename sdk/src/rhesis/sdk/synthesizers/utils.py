"""Utility functions for common synthesizer operations."""

from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from jinja2 import Environment, FileSystemLoader, Template

from rhesis.sdk.entities.test_set import TestSet
from rhesis.sdk.enums import TestType
from rhesis.sdk.models.base import BaseLLM


def load_prompt_template(prompt_template_file: str) -> "Template":
    """Load prompt template from assets or use custom prompt."""
    templates_path = Path(__file__).parent / "assets"
    environment = Environment(loader=FileSystemLoader(templates_path))
    template = environment.get_template(prompt_template_file)
    return template


def create_test_set_metadata(synthesizer_name: str, batch_size: int, **kwargs) -> Dict[str, Any]:
    """Create standardized metadata for test sets."""
    base_metadata = {
        "synthesizer": synthesizer_name,
        "batch_size": batch_size,
    }
    base_metadata.update(kwargs)
    return base_metadata


def create_test_set(
    tests: List[Dict],
    model: BaseLLM,
    test_set_type: Optional[TestType],
    **metadata_kwargs,
) -> TestSet:
    """Create and configure a TestSet with metadata. ``test_set_type`` None mixes both kinds."""
    metadata = create_test_set_metadata(**metadata_kwargs)
    # Pass the empty string for name, description, and short_description to pass pydantic validation
    test_set = TestSet(
        tests=tests,
        metadata=metadata,
        name="",
        description="",
        short_description="",
        test_set_type=test_set_type,
    )
    test_set.set_properties(model)
    return test_set


def canonical_requirement(value: Any, allowed: Optional[Sequence[str]]) -> Optional[str]:
    """Map a generated requirement onto the requested ones, or None if it is none of them.

    Returns the caller's own spelling. Matching is exact first, then case- and
    whitespace-insensitive, so "compliance" for a requested "Compliance" is corrected
    rather than saved as a second requirement. With nothing requested, None: generation
    doesn't invent requirements.
    """
    if not allowed:
        return None
    text = str(value or "").strip()
    if text in allowed:
        return text
    folded = text.casefold()
    for candidate in allowed:
        if folded == candidate.strip().casefold():
            return candidate
    return None
