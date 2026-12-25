"""Column mapping for file import.

Provides heuristic auto-mapping and LLM-based fallback for mapping
source file columns to the expected test data schema.
"""

import logging
import os
from typing import Any, Dict, List, Optional

from jinja2 import Template
from pydantic import BaseModel, Field

from rhesis.sdk.entities.records import RECORD_KEYS

logger = logging.getLogger(__name__)


# Target fields the user's columns need to map to
TARGET_FIELDS = [
    "topic",
    "requirement",
    "input",
    "expected_response",
    "messages",
    "language_code",
    # Simulation fields
    "goal",
    "instructions",
    "restrictions",
    "scenario",
    "min_messages",
    "max_messages",
    "simulate",
    "expected_tool_calls",
    "metrics",
    "category",
    "metadata",
]

# Known aliases for each target field (lowercase)
_ALIASES: Dict[str, List[str]] = {
    "topic": [
        "topic",
        "test_topic",
        "topic_name",
        "subject",
    ],
    "requirement": [
        "requirement",
        "behaviour",
        "test_requirement",
        "requirement_name",
    ],
    "input": [
        "input",
        "prompt_content",
        "prompt",
        "content",
        "question",
        "text",
        "message",
        "user_message",
        "query",
        "test_prompt",
    ],
    "expected_response": [
        "expected_response",
        "expected",
        "answer",
        "response",
        "expected_output",
        "ground_truth",
        "reference",
        "target",
        "ideal",
    ],
    "language_code": [
        "language_code",
        "language",
        "lang",
        "locale",
    ],
    "goal": [
        "goal",
        "objective",
        "target",
        "aim",
        "test_goal",
    ],
    "instructions": [
        "instructions",
        "instruction",
        "steps",
        "procedure",
        "test_instructions",
    ],
    "restrictions": [
        "restrictions",
        "restriction",
        "constraints",
        "limits",
        "forbidden",
        "test_restrictions",
    ],
    "scenario": [
        "scenario",
        "context",
        "situation",
        "setting",
        "test_scenario",
    ],
    "min_messages": [
        "min_messages",
        "minimum_messages",
        "min_turns",
        "minimum_turns",
    ],
    "max_messages": [
        "max_messages",
        "maximum_messages",
        "max_turns",
        "maximum_turns",
        # A single "Turn Config" value is treated as max_messages
        "turn_config",
        "num_turns",
        "number_of_turns",
        "num_messages",
        "number_of_messages",
    ],
    # An old export's "turns" column isn't one: the SDK reads it under its own name.
    "messages": [
        "messages",
        "conversation",
    ],
    "simulate": [
        "simulate",
        "simulated",
        "is_simulated",
    ],
    "expected_tool_calls": [
        "expected_tool_calls",
        "tool_calls",
        "expected_tools",
    ],
    "metrics": [
        "metrics",
        "test_metrics",
    ],
    "category": [
        "category",
        "test_category",
        "category_name",
    ],
    "metadata": [
        "metadata",
        "meta",
        "extra",
        "attributes",
        "notes",
    ],
}


def auto_map_columns(
    headers: List[str],
) -> Dict[str, Any]:
    """Heuristic auto-mapping of source columns to target fields.

    Returns:
        {
            "mapping": {"source_col": "target_field", ...},
            "confidence": float 0.0-1.0,
            "unmatched_headers": ["col_a", ...],
            "unmatched_targets": ["field_b", ...],
        }
    """
    mapping: Dict[str, str] = {}
    matched_targets: set = set()

    # Drop None or empty-string headers before processing (defensive guard against
    # malformed CSV/XLSX input where DictReader produces None overflow keys)
    headers = [h for h in headers if h is not None and str(h).strip() != ""]

    # Normalize headers for comparison
    normalized = {h: h.strip().lower().replace(" ", "_") for h in headers}

    for header, norm in normalized.items():
        if norm in matched_targets:
            continue  # already mapped a different header to this target
        for target, aliases in _ALIASES.items():
            if target in matched_targets:
                continue
            if norm in aliases:
                mapping[header] = target
                matched_targets.add(target)
                break

    # Also handle nested JSON keys like "prompt.content"
    for header, norm in normalized.items():
        if header in mapping:
            continue
        if norm == "prompt.content":
            if "input" not in matched_targets:
                mapping[header] = "input"
                matched_targets.add("input")
        elif norm == "prompt.expected_response":
            if "expected_response" not in matched_targets:
                mapping[header] = "expected_response"
                matched_targets.add("expected_response")
        elif norm == "prompt.language_code":
            if "language_code" not in matched_targets:
                mapping[header] = "language_code"
                matched_targets.add("language_code")

    # The SDK reads these keys as they are, so they import without a mapping.
    for header, norm in normalized.items():
        if header not in mapping and norm in RECORD_KEYS and norm not in matched_targets:
            mapping[header] = norm
            matched_targets.add(norm)

    # Confidence from the core fields matched; a row's text is an input, messages or a goal.
    core = {"topic"}
    text_matched = bool({"input", "messages", "goal"} & matched_targets)
    confidence = (len(core & matched_targets) + text_matched) / (len(core) + 1)

    unmatched_headers = [h for h in headers if h not in mapping]
    unmatched_targets = [t for t in TARGET_FIELDS if t not in matched_targets]

    return {
        "mapping": mapping,
        "confidence": confidence,
        "unmatched_headers": unmatched_headers,
        "unmatched_targets": unmatched_targets,
    }


# ── LLM-based mapping ───────────────────────────────────────────


class ImportMappingOutput(BaseModel):
    """Structured output schema for LLM import mapping."""

    mapping: Dict[str, str] = Field(
        description=(
            "Map from source column name to target field name. "
            "Target fields: topic, requirement, input, expected_response, messages, "
            "language_code, goal, instructions, restrictions, scenario, min_messages, "
            "max_messages, simulate, expected_tool_calls, metrics, category, metadata"
        )
    )
    confidence: float = Field(
        ge=0.0,
        le=1.0,
        description="Confidence score 0.0-1.0 for the mapping",
    )
    reasoning: str = Field(
        description="Brief explanation of mapping choices",
    )


def is_llm_available(
    db: Optional[Any] = None,
    user: Optional[Any] = None,
) -> bool:
    """Check whether an LLM is available for mapping assistance.

    Returns False if db/user are missing or if the user has no
    generation model configured and the default model cannot be
    instantiated.  This allows callers to skip the LLM path
    entirely instead of waiting for it to fail.
    """
    if db is None or user is None:
        return False
    try:
        from rhesis.backend.app.utils.user_model_utils import resolve_model

        # Verify the default provider can actually be instantiated.
        resolve_model(db, user, "generation")
        return True
    except Exception:
        return False


def llm_map_columns(
    headers: List[str],
    sample_rows: List[Dict[str, Any]],
    db: Optional[Any] = None,
    user: Optional[Any] = None,
) -> Dict[str, Any]:
    """Use LLM to suggest column mapping.

    If no LLM is available (no db/user, no configured model, or
    the provider cannot be instantiated) this silently falls back
    to the heuristic auto-mapper -- no error is raised.
    """
    if not is_llm_available(db, user):
        logger.info("No LLM available for import mapping; using heuristic auto-mapper only")
        return auto_map_columns(headers)

    try:
        from rhesis.backend.app.utils.user_model_utils import resolve_model

        model = resolve_model(db, user, "generation")

        template_path = os.path.join(os.path.dirname(__file__), "mapping_prompt.jinja")
        with open(template_path, "r") as f:
            prompt_template = Template(f.read())

        prompt = prompt_template.render(
            headers=headers,
            sample_rows=sample_rows[:3],
            target_fields=TARGET_FIELDS,
        )

        response = model.generate(
            prompt=prompt,
            schema=ImportMappingOutput,
            temperature=0.1,
        )

        if isinstance(response, dict):
            result = response
        else:
            result = response.model_dump() if hasattr(response, "model_dump") else response

        logger.info(f"LLM import mapping confidence: {result['confidence']:.2f}")
        return result

    except Exception as e:
        logger.warning(
            f"LLM import mapping failed, using heuristic: {e}",
        )
        return auto_map_columns(headers)
