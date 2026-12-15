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


def first(t):
    return t.turns[0] if t.turns else None


def read_back(ts_id):
    ts = TestSet(id=ts_id)
    ts.pull()
    tests = sorted(
        ts.tests or [], key=lambda t: (first(t).input if first(t) else "") or (t.expect.goal or "")
    )
    return ts, tests


def test_facts(t):
    f, sim = first(t), t.simulation
    calls = (f.expect.tool_calls if f else None) or t.expect.tool_calls
    return {
        "facet": str(getattr(t.facet, "value", t.facet)),
        "prompt": f.input if f else None,
        "expected_response": f.expect.response if f else None,
        "goal": t.expect.goal,
        "max_turns": sim.max_turns if sim else None,
        "expected_tool_calls": [c.name for c in calls] if calls else None,
        "topic": t.topic,
    }


single = TestSet(
    name=f"G6 SDK questions [sc:{tag}]",
    description="G6",
    short_description="G6",
    tests=[
        Test(
            topic="Reliability › Support",
            requirement="Reliability",
            input="G6 what is your refund policy?",
            expected_response="Refunds within 30 days.",
        ),
        Test(
            topic="Reliability › Support",
            requirement="Reliability",
            turns=[
                {
                    "input": "G6 please refund my order ORD-123456.",
                    "expect": {"tool_calls": [{"name": "lookup_order"}, {"name": "issue_refund"}]},
                }
            ],
        ),
    ],
)
single.push()
ts, tests = read_back(single.id)
facts["questions.pulled"] = [test_facts(t) for t in tests]
edit = next(t for t in tests if first(t) and "policy" in first(t).input)
edit.turns[0].expect.response = "Refunds within 30 days of delivery."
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
            topic="Reliability › Support",
            requirement="Reliability",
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
t.simulation.max_turns = 4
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
