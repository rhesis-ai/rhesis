"""The test as it ran, stored on each result as ``test_result.test_spec``.

Results read what was asked from this copy, so a test edited after its run can't change what
its old results mean. Until tests store turns, expectations and a simulation themselves, the
copy is read from today's prompt and ``test_configuration``; once they do, this reads the
test's own spec instead.
"""

import logging
from typing import Any, Dict, Optional

from pydantic import ValidationError

from rhesis.backend.app.schemas.evaluation_contract import EVALUATION_CONTRACT_KEY
from rhesis.backend.app.schemas.multi_turn_test_config import EXPECTED_TOOL_CALLS_KEY
from rhesis.sdk.spec import TestSpec

logger = logging.getLogger(__name__)

_SIMULATION_FIELDS = ("instructions", "scenario", "min_turns", "max_turns")


def _present(values: Dict[str, Any]) -> Dict[str, Any]:
    return {key: value for key, value in values.items() if value is not None}


def _simulated_spec(config: Dict[str, Any], contract: Any) -> Dict[str, Any]:
    expect = {
        "goal": config.get("goal"),
        "restrictions": config.get("restrictions"),
        "tool_calls": config.get(EXPECTED_TOOL_CALLS_KEY),
        "contract": contract if isinstance(contract, dict) else None,
    }
    return {
        "simulation": _present({key: config.get(key) for key in _SIMULATION_FIELDS}),
        "expect": _present(expect),
    }


def _scripted_spec(test: Any, config: Dict[str, Any]) -> Dict[str, Any]:
    prompt = getattr(test, "prompt", None)
    expect = {
        "response": getattr(prompt, "expected_response", None),
        "tool_calls": config.get(EXPECTED_TOOL_CALLS_KEY),
    }
    return {
        "turns": [{"input": getattr(prompt, "content", None) or "", "expect": _present(expect)}]
    }


def spec_of_test(test: Any, simulated: bool) -> Optional[Dict[str, Any]]:
    """``test`` as a ``TestSpec`` dump, or None when it doesn't make a valid one (a
    simulation without a goal, a test without a prompt)."""
    config = test.test_configuration if isinstance(test.test_configuration, dict) else {}
    metadata = test.test_metadata if isinstance(test.test_metadata, dict) else {}
    if simulated:
        spec = _simulated_spec(config, metadata.get(EVALUATION_CONTRACT_KEY))
    else:
        spec = _scripted_spec(test, config)
    try:
        return TestSpec.model_validate(spec).model_dump(mode="json", exclude_none=True)
    except ValidationError as error:
        logger.warning(f"Test {test.id} doesn't read as a test spec; stored none: {error}")
        return None
