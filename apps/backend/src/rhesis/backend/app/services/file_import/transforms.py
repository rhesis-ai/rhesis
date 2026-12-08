"""Row transformation helpers for file import.

Handles column renaming (apply_mapping) and flat-to-nested normalisation.
"""

import json
import logging
from typing import Any, Dict, List

from rhesis.sdk.synthesizers.content import TOPIC_SEPARATOR, topic_path

logger = logging.getLogger(__name__)


def has_goal(row: Dict[str, Any]) -> bool:
    """Whether a row is a conversation: it has a goal."""
    return bool(str(row.get("goal") or "").strip())


def apply_mapping(
    rows: List[Dict[str, Any]],
    mapping: Dict[str, str],
) -> List[Dict[str, Any]]:
    """Rename columns in each row according to the mapping.

    Columns not in the mapping are preserved as-is (they may be
    nested JSON keys like "prompt" that don't need renaming).
    """
    if not mapping:
        return rows

    result = []
    for row in rows:
        new_row: Dict[str, Any] = {}
        for key, value in row.items():
            target = mapping.get(key, key)
            new_row[target] = value
        result.append(new_row)
    return result


#: Conversation fields a row carries flat.
CONVERSATION_FIELDS = ("goal", "instructions", "restrictions", "scenario", "min_turns", "max_turns")


def _flatten_old_configuration(row: Dict[str, Any]) -> None:
    """Files exported before tests had turns nest the conversation fields in a
    ``test_configuration`` object; a flat column wins over it."""
    nested = row.pop("test_configuration", None)
    if isinstance(nested, str):
        try:
            nested = json.loads(nested)
        except json.JSONDecodeError:
            return
    if isinstance(nested, dict):
        for field in CONVERSATION_FIELDS:
            if nested.get(field) is not None and not str(row.get(field) or "").strip():
                row[field] = nested[field]


def normalize_row(row: Dict[str, Any]) -> Dict[str, Any]:
    """Normalize flat format to the nested format expected by the SDK.

    Converts prompt_content/expected_response/language_code into a
    nested ``prompt`` dict if they aren't already nested, and folds a
    category column into the topic path as its first level.
    """
    result = dict(row)
    _flatten_old_configuration(result)
    category = result.pop("category", None)
    if category:
        topic = result.get("topic")
        typed = TOPIC_SEPARATOR.join(map(str, topic)) if isinstance(topic, list) else topic
        result["topic"] = topic_path(str(category), str(typed or ""))

    # If we have flat prompt fields, build the nested prompt object
    prompt_content = result.pop("prompt_content", None)
    expected_response = result.pop("expected_response", None)
    language_code = result.pop("language_code", None)

    # If prompt_content is itself a dict (e.g. {"content": "text"}),
    # unwrap it so we don't double-nest.
    if isinstance(prompt_content, dict):
        nested = prompt_content
        prompt_content = nested.get("content")
        if not expected_response:
            expected_response = nested.get("expected_response")
        if not language_code:
            language_code = nested.get("language_code")

    if prompt_content and "prompt" not in result:
        prompt: Dict[str, Any] = {"content": prompt_content}
        if expected_response:
            prompt["expected_response"] = expected_response
        if language_code:
            prompt["language_code"] = language_code
        result["prompt"] = prompt
    elif "prompt" in result and isinstance(result["prompt"], dict):
        # Unwrap double-nesting: if prompt.content is itself a dict
        # with a "content" key, flatten it to the inner value.
        inner = result["prompt"].get("content")
        if isinstance(inner, dict) and "content" in inner:
            flattened = dict(inner)
            for k, v in result["prompt"].items():
                if k != "content" and k not in flattened:
                    flattened[k] = v
            result["prompt"] = flattened

        # Merge any flat fields into existing prompt dict
        if expected_response and "expected_response" not in result["prompt"]:
            result["prompt"]["expected_response"] = expected_response
        if language_code and "language_code" not in result["prompt"]:
            result["prompt"]["language_code"] = language_code

    return result
