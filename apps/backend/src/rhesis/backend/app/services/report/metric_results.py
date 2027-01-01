"""How each metric judged each requirement's counted results.

A metric is one of three kinds: an LLM judge (custom prompt or framework metric), a JEV
classifier (a judge with a Jev decision model connected), or a code check.
"""

from typing import Any, Dict, List

from sqlalchemy.orm import Session

from rhesis.backend.app.crud import report as report_crud
from rhesis.backend.app.outcomes import Execution
from rhesis.backend.app.services.metric_results import effective_verdict
from rhesis.backend.app.services.report.counting import CountedResult, pass_rate

KIND_LLM = "llm"
KIND_JEV = "jev"
KIND_CODE = "code"


def kind_of(metric_type: Any, provider: Any) -> str:
    # A rule runs no model, like code.
    if metric_type in ("custom-code", "rule"):
        return KIND_CODE
    if provider == "jev":
        return KIND_JEV
    return KIND_LLM


_PASSED, _FAILED, _NOT_APPLICABLE = range(3)


def _tallied(test_metrics: Any) -> Dict[str, int]:
    """``{metric name: which count it adds to}``, without the metrics that errored or gave no
    verdict."""
    metrics = test_metrics.get("metrics") if isinstance(test_metrics, dict) else None
    if not isinstance(metrics, dict):
        return {}
    counts = {}
    for name, value in metrics.items():
        if not isinstance(value, dict):
            continue
        verdict = effective_verdict(value)
        if verdict is not None:
            counts[name] = _PASSED if verdict else _FAILED
        elif value.get("not_applicable"):
            counts[name] = _NOT_APPLICABLE
    return counts


def _with_children(
    tallies: Dict[Any, Dict[str, List[int]]], tree: List[dict]
) -> Dict[Any, Dict[str, List[int]]]:
    """A parent row adds up its own and its children's counts, as in the requirements table."""
    combined = {
        req: {name: list(c) for name, c in metrics.items()} for req, metrics in tallies.items()
    }
    for row in tree:
        if row["level"] != 1 or row["id"] not in tallies:
            continue
        parent = combined.setdefault(row["parent_id"], {})
        for name, own in tallies[row["id"]].items():
            counts = parent.setdefault(name, [0, 0, 0])
            parent[name] = [a + b for a, b in zip(counts, own, strict=True)]
    return combined


def metrics_by_requirement(
    db: Session, counted: List[CountedResult], tree: List[dict]
) -> List[Dict[str, Any]]:
    """Per requirement (tree order), its metrics' pass and fail counts, weakest first."""
    stored = report_crud.get_result_metrics(db, [r.test_result_id for r in counted])
    tallies: Dict[Any, Dict[str, List[int]]] = {}
    for result in counted:
        if result.execution != Execution.OK.value or result.requirement_id is None:
            continue
        per_metric = tallies.setdefault(result.requirement_id, {})
        for name, count in _tallied(stored.get(result.test_result_id)).items():
            per_metric.setdefault(name, [0, 0, 0])[count] += 1

    kinds = report_crud.get_metric_kinds(
        db, [name for per_metric in tallies.values() for name in per_metric]
    )
    combined = _with_children(tallies, tree)
    out = []
    for row in tree:
        per_metric = combined.get(row["id"])
        if not per_metric:
            continue
        metrics = [
            {
                "name": name,
                "kind": kind_of(*kinds.get(name, (None, None))),
                "passed": passed,
                "failed": failed,
                "not_applicable": not_applicable,
                "pass_rate": pass_rate(passed, failed),
            }
            for name, (passed, failed, not_applicable) in per_metric.items()
        ]
        metrics.sort(key=lambda m: (m["pass_rate"] is None, m["pass_rate"] or 0, m["name"]))
        out.append(
            {
                "requirement_id": row["id"],
                "name": row["name"],
                "level": row["level"],
                "metrics": metrics,
            }
        )
    return out
