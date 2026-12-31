"""T4: push a Single-Turn set and a Multi-Turn set with this checkout's SDK; print their ids.

uv run python push_sets.py <name>   (from sdk/, RHESIS_* in the environment)
"""

import json
import sys

from rhesis.sdk.entities import Prompt, Test, TestSet

name = sys.argv[1]
labels = {"category": "Reliability", "topic": "SDK", "requirement": "Reliability"}
sets = {
    "single": Test(
        **labels,
        prompt=Prompt(
            content="T4 sdk: what is your refund policy?",
            expected_response="Refunds within 30 days.",
        ),
        expected_tool_calls=[{"name": "lookup_order"}],
    ),
    "multi": Test(
        **labels,
        goal="T4 sdk: get a refund for ORD-123456",
        instructions="Be brief.",
        max_turns=3,
    ),
}
ids = {}
for key, test in sets.items():
    test_set = TestSet(name=f"{name} {key}", description="T4", short_description="T4", tests=[test])
    pushed = test_set.push()
    ids[key] = (pushed or {}).get("id") or test_set.id
print(json.dumps(ids))
