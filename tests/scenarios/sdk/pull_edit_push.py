"""G6: pull a set, edit a test, push it, export CSV, with this checkout's SDK.

    uv run python pull_edit_push.py <tag> <outdir>   (from sdk/, RHESIS_* in the environment)

Prints the facts as one JSON line.
"""

import csv
import json
import sys
from pathlib import Path

from rhesis.sdk.entities import Test, TestSet

tag, outdir = sys.argv[1], Path(sys.argv[2])
outdir.mkdir(parents=True, exist_ok=True)
facts = {}


def asks(t):
    return t.prompt.content if t.prompt else None


def read_back(ts_id):
    ts = TestSet(id=ts_id)
    ts.pull()
    return ts, sorted(ts.tests or [], key=lambda t: asks(t) or t.test_configuration.goal)


def test_facts(t):
    config = t.test_configuration
    calls = config.expected_tool_calls if config else None
    return {
        "type": getattr(t.test_type, "value", t.test_type),
        "prompt": asks(t),
        "expected_response": t.prompt.expected_response if t.prompt else None,
        "goal": config.goal if config else None,
        "max_turns": config.max_turns if config else None,
        "expected_tool_calls": [c.name for c in calls] if calls else None,
        "topic": t.topic,
    }


LABELS = {"category": "Reliability", "topic": "Support", "requirement": "Reliability"}

single = TestSet(
    name=f"G6 SDK questions [sc:{tag}]",
    description="G6",
    short_description="G6",
    tests=[
        Test(
            **LABELS,
            prompt={
                "content": "G6 what is your refund policy?",
                "expected_response": "Refunds within 30 days.",
            },
        ),
        Test(
            **LABELS,
            prompt={"content": "G6 please refund my order ORD-123456."},
            test_configuration={
                "expected_tool_calls": [{"name": "lookup_order"}, {"name": "issue_refund"}]
            },
        ),
    ],
)
single.push()
ts, tests = read_back(single.id)
facts["questions.pulled"] = [test_facts(t) for t in tests]
edit = next(t for t in tests if "policy" in (asks(t) or ""))
edit.prompt.expected_response = "Refunds within 30 days of delivery."
try:
    edit.push()
    facts["questions.edit_push"] = "ok"
except Exception as e:
    facts["questions.edit_push"] = f"error: {type(e).__name__}: {str(e)[:160]}"
_, tests = read_back(single.id)
facts["questions.after_edit"] = [test_facts(t) for t in tests]
ts.to_csv(outdir / "questions.csv")
with open(outdir / "questions.csv") as f:
    r = list(csv.reader(f))
facts["questions.csv_header"] = r[0] if r else []
facts["questions.csv_rows"] = len(r) - 1

multi = TestSet(
    name=f"G6 SDK conversations [sc:{tag}]",
    description="G6",
    short_description="G6",
    tests=[
        Test(
            **LABELS,
            goal="G6 get a refund for ORD-123456",
            instructions="Be polite.",
            max_turns=3,
        ),
    ],
)
multi.push()
ts2, tests2 = read_back(multi.id)
facts["conversations.pulled"] = [test_facts(t) for t in tests2]
t = tests2[0]
t.test_configuration.max_turns = 4
try:
    t.push()
    facts["conversations.edit_push"] = "ok"
except Exception as e:
    facts["conversations.edit_push"] = f"error: {type(e).__name__}: {str(e)[:160]}"
_, tests2 = read_back(multi.id)
facts["conversations.after_edit"] = [test_facts(x) for x in tests2]
ts2.to_csv(outdir / "conversations.csv")
with open(outdir / "conversations.csv") as f:
    r = list(csv.reader(f))
facts["conversations.csv_header"] = r[0] if r else []
facts["conversations.csv_rows"] = len(r) - 1
print(json.dumps(facts, default=str))
