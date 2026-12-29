"""T4: push a question set and a conversation set with this checkout's SDK; print their ids.

uv run python push_sets.py <name>   (from sdk/, RHESIS_* in the environment)
"""

import json
import sys

from rhesis.sdk.entities import Test, TestSet

name = sys.argv[1]
questions = TestSet(
    name=f"{name} questions",
    description="T4 SDK questions",
    short_description="T4",
    tests=[
        Test(
            topic="Reliability › SDK",
            requirement="Reliability",
            messages=[{"role": "user", "content": "T4 sdk: what is your refund policy?"}],
            expect={
                "replies": [
                    {
                        "response": "Refunds within 30 days.",
                        "tool_calls": [{"name": "lookup_order"}],
                    }
                ]
            },
        )
    ],
)
conversations = TestSet(
    name=f"{name} conversations",
    description="T4 SDK conversations",
    short_description="T4",
    tests=[
        Test(
            topic="Reliability › SDK",
            requirement="Reliability",
            goal="T4 sdk: get a refund for ORD-123456",
            instructions="Be brief.",
            max_messages=3,
        )
    ],
)
out = {}
for key, ts in (("questions", questions), ("conversations", conversations)):
    res = ts.push()
    out[key] = (res or {}).get("id") or ts.id
print(json.dumps(out))
