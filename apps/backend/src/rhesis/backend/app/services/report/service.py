"""Reports: create and edit a draft, show it live, publish it frozen, copy it, export it.

Nothing here commits: the request session does, so a publish, its frozen rows and its
audit entry land together or not at all.
"""

import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy.orm import Session

from rhesis.backend.app import models, schemas
from rhesis.backend.app.auth.capabilities import Permission
from rhesis.backend.app.crud import report as report_crud
from rhesis.backend.app.models.report import REPORT_STATUS_DRAFT, REPORT_STATUS_PUBLISHED
from rhesis.backend.app.outcomes import Execution, Verdict
from rhesis.backend.app.services.audit_events import record_audit_event
from rhesis.backend.app.services.experiment import experiment_summary_dict_from_run_attributes
from rhesis.backend.app.services.report.comparison import compare
from rhesis.backend.app.services.report.counting import (
    CountedResult,
    RequirementInfo,
    inconsistent_tests,
    pass_rate,
    pick_counted,
    requirement_tree,
    settle_trials,
    totals,
)
from rhesis.backend.app.services.report.findings import (
    flag_low_samples,
    warnings,
)
from rhesis.backend.app.services.report.metric_results import metrics_by_requirement
from rhesis.backend.app.services.report.sections import ReportContext, build_sections
from rhesis.backend.app.services.report.snapshot import endpoint_snapshot, run_hashes, snapshot_hash
from rhesis.backend.app.services.version_info import VERSION_INFO_KEY
from rhesis.backend.app.utils.crud_utils import get_item
from rhesis.backend.events.audit_actions import audit_action
from rhesis.backend.events.types import FieldChange


class ReportError(Exception):
    status_code = 400


class ReportNotFound(ReportError):
    status_code = 404


class ReportConflict(ReportError):
    status_code = 409


def _check_endpoint(db: Session, endpoint_id: uuid.UUID, organization_id: str) -> None:
    if get_item(db, models.Endpoint, endpoint_id, organization_id) is None:
        raise ReportError("Endpoint not found")


def _check_run_source(run_tag: Optional[str], test_run_ids: Sequence[uuid.UUID]) -> None:
    if run_tag and test_run_ids:
        raise ReportError("Pick runs by tag or by hand, not both")


def _check_runs(db: Session, endpoint_id: uuid.UUID, test_run_ids: Sequence[uuid.UUID]) -> None:
    endpoints = report_crud.get_run_endpoints(db, test_run_ids)
    missing = [str(i) for i in test_run_ids if i not in endpoints]
    if missing:
        raise ReportError(f"Test runs not found: {', '.join(missing)}")
    others = [str(i) for i, e in endpoints.items() if e != endpoint_id]
    if others:
        raise ReportError(f"Test runs tested a different endpoint: {', '.join(others)}")


def _check_requirements(db: Session, requirement_ids: Sequence[uuid.UUID]) -> None:
    found = {row.id for row in report_crud.get_requirements(db, requirement_ids)}
    missing = [str(i) for i in requirement_ids if i not in found]
    if missing:
        raise ReportError(f"Requirements not found: {', '.join(missing)}")


def _check_baseline(
    db: Session,
    baseline_id: Optional[uuid.UUID],
    endpoint_id: uuid.UUID,
    report_id: Optional[uuid.UUID] = None,
) -> None:
    if baseline_id is None:
        return
    baseline = report_crud.get_published_report(db, baseline_id)
    if baseline is None or baseline.id == report_id:
        raise ReportError("The comparison report must be another published report")
    if baseline.endpoint_id != endpoint_id:
        raise ReportError("The comparison report must cover the same endpoint")


def load_report(
    db: Session, report_id: uuid.UUID, organization_id: str, user_id: str
) -> models.Report:
    report = report_crud.get_report(db, report_id, organization_id, user_id)
    if report is None:
        raise ReportNotFound("Report not found")
    return report


def load_draft(
    db: Session, report_id: uuid.UUID, organization_id: str, user_id: str
) -> models.Report:
    report = load_report(db, report_id, organization_id, user_id)
    # Re-read the status under a row lock: a publish running at the same time
    # finishes first, and this write then sees the report is published.
    if report_crud.lock_report_status(db, report.id) != REPORT_STATUS_DRAFT:
        db.refresh(report)
        raise ReportConflict("A published report can't be changed. Copy it as a new draft.")
    return report


def create_report(
    db: Session, data: schemas.ReportCreate, organization_id: str, user_id: str
) -> models.Report:
    _check_endpoint(db, data.endpoint_id, organization_id)
    _check_run_source(data.run_tag, data.test_run_ids)
    _check_runs(db, data.endpoint_id, data.test_run_ids)
    _check_requirements(db, data.requirement_ids)
    _check_baseline(db, data.baseline_report_id, data.endpoint_id)
    if not data.is_release:
        data = data.model_copy(update={"recommendation": None})
    report = report_crud.create_report(db, data, organization_id, user_id)
    report_crud.set_report_test_runs(db, report.id, data.test_run_ids, organization_id, user_id)
    report_crud.set_report_requirements(
        db, report.id, data.requirement_ids, organization_id, user_id
    )
    return load_report(db, report.id, organization_id, user_id)


def update_report(
    db: Session,
    report_id: uuid.UUID,
    data: schemas.ReportUpdate,
    organization_id: str,
    user_id: str,
) -> models.Report:
    report = load_draft(db, report_id, organization_id, user_id)
    tag = data.run_tag if "run_tag" in data.model_fields_set else report.run_tag
    picked = data.test_run_ids
    if picked is None and tag and "run_tag" in data.model_fields_set:
        # Switching to a tag drops the hand-picked runs.
        picked = []
    if picked is not None:
        _check_run_source(tag, picked)
        _check_runs(db, report.endpoint_id, picked)
        report_crud.set_report_test_runs(db, report.id, picked, organization_id, user_id)
    if data.requirement_ids is not None:
        _check_requirements(db, data.requirement_ids)
        report_crud.set_report_requirements(
            db, report.id, data.requirement_ids, organization_id, user_id
        )
    if "baseline_report_id" in data.model_fields_set:
        _check_baseline(db, data.baseline_report_id, report.endpoint_id, report.id)
    values = data.model_dump(
        exclude_unset=True, exclude={"test_run_ids", "requirement_ids", "project_id"}
    )
    is_release = values.get("is_release", report.is_release)
    if not is_release and ("recommendation" in values or "is_release" in values):
        # A ship recommendation means nothing outside a release.
        values["recommendation"] = None
    if values:
        # No user_id: editing a draft doesn't make the editor its author.
        report_crud.update_report(db, report.id, values, organization_id)
    return load_report(db, report.id, organization_id, user_id)


def delete_report(db: Session, report_id: uuid.UUID, organization_id: str, user_id: str) -> None:
    load_draft(db, report_id, organization_id, user_id)
    report_crud.delete_report(db, report_id, organization_id, user_id)


def _requirements(db: Session, requirement_ids: Sequence[uuid.UUID]) -> List[RequirementInfo]:
    return [
        RequirementInfo(
            id=row.id, name=row.name, parent_id=row.parent_id, description=row.description
        )
        for row in report_crud.get_requirements(db, requirement_ids)
    ]


def _run_pass_rates(rows: List[Any]) -> Dict[uuid.UUID, Optional[float]]:
    """Each run's own pass rate over all its results, whatever the counting rule.

    An errored result counts as failed, as in the report totals; cancelled and
    unfinished ones don't count.
    """
    judged: Dict[uuid.UUID, List[int]] = {}
    for row in rows:
        errored = row.execution == Execution.ERROR.value
        ok = row.execution == Execution.OK.value
        if errored or (ok and row.verdict in (Verdict.PASS.value, Verdict.FAIL.value)):
            passed_failed = judged.setdefault(row.test_run_id, [0, 0])
            passed_failed[0 if ok and row.verdict == Verdict.PASS.value else 1] += 1
    return {run_id: pass_rate(p, f) for run_id, (p, f) in judged.items()}


def _run_rows(
    runs: List[models.TestRun], counted: List[CountedResult], rows: List[Any]
) -> List[Dict[str, Any]]:
    per_run: Dict[uuid.UUID, int] = {}
    for result in counted:
        per_run[result.test_run_id] = per_run.get(result.test_run_id, 0) + 1
    rates = _run_pass_rates(rows)
    return [
        {
            "id": run.id,
            "name": run.name,
            "created_at": run.created_at,
            "user_id": run.user_id,
            "results": per_run.get(run.id, 0),
            "pass_rate": rates.get(run.id),
            "status": run.status.name if run.status else None,
            "test_set": _test_set_name(run),
            "version_info": (run.attributes or {}).get(VERSION_INFO_KEY),
            "experiment": _experiment(run),
        }
        for run in runs
    ]


def _experiment(run: models.TestRun) -> Optional[Dict[str, Any]]:
    summary = experiment_summary_dict_from_run_attributes(run.attributes)
    if not summary:
        return None
    return {"id": summary["id"], "name": summary["name"], "version": summary["version"]}


def _test_set_name(run: models.TestRun) -> Optional[str]:
    config = run.test_configuration
    return config.test_set.name if config and config.test_set else None


def _versions_differ(run_rows: List[Dict[str, Any]]) -> bool:
    versions = {repr(row["version_info"]) for row in run_rows if row["version_info"]}
    return len(versions) > 1


def run_ids_of(db: Session, report: models.Report) -> tuple:
    """(every run the report counts, the ones that joined only through its tag).

    A published report's runs are frozen in report_test_run; a draft adds, live, every
    run on its endpoint that carries its run tag.
    """
    picked = report_crud.get_report_test_run_ids(db, report.id)
    if report.is_published or not report.run_tag:
        return picked, []
    tagged = [
        run_id
        for run_id in report_crud.get_tagged_run_ids(db, report.endpoint_id, report.run_tag)
        if run_id not in picked
    ]
    return picked + tagged, tagged


def _compute(db: Session, report: models.Report) -> tuple:
    """Live numbers for a report: (context, metrics)."""
    run_ids, _ = run_ids_of(db, report)
    requirement_ids = report_crud.get_report_requirement_ids(db, report.id)
    results = _in_scope(report_crud.get_results_for_runs(db, run_ids), requirement_ids)
    rows, trials = settle_trials(results)
    counted = pick_counted(rows, report.result_rule)
    # Only meaningful when more than one result per test is looked at.
    inconsistent = inconsistent_tests(rows) if report.result_rule != "latest" else set()
    tree = requirement_tree(
        _requirements(db, requirement_ids),
        counted,
        report_crud.count_tests_by_requirement(db, requirement_ids),
        inconsistent,
    )
    run_rows = _run_rows(report_crud.get_test_runs(db, run_ids), counted, rows)
    report_totals = totals(counted, tree, inconsistent)
    flag_low_samples(tree)
    metrics = schemas.ReportMetrics(
        result_rule=report.result_rule,
        totals=report_totals,
        requirements=tree,
        runs=run_rows,
        versions_differ=_versions_differ(run_rows),
        warnings=warnings(tree, run_rows, counted, report_totals),
        comparison=compare(db, report, report_totals, tree, counted),
        metric_results=metrics_by_requirement(db, counted, tree, trials),
    )
    context = ReportContext(
        report=report,
        test_run_ids=tuple(run_ids),
        requirement_ids=tuple(requirement_ids),
        counted=tuple(counted),
        trials={kept: tuple(row.id for row in rows) for kept, rows in trials.items()},
    )
    return context, metrics


def _in_scope(rows: List[Any], requirement_ids: Sequence[uuid.UUID]) -> List[Any]:
    """The results of the picked requirements, so every number on the page has the same
    scope. With no requirement picked, the report covers everything in its runs."""
    if not requirement_ids:
        return list(rows)
    picked = set(requirement_ids)
    return [row for row in rows if row.requirement_id in picked]


def compute_metrics(db: Session, report: models.Report) -> schemas.ReportMetrics:
    """The report's live numbers, whatever its status."""
    return _compute(db, report)[1]


def _organization(db: Session, organization_id: str) -> Optional[models.Organization]:
    return db.get(models.Organization, uuid.UUID(str(organization_id)))


def report_detail(db: Session, report: models.Report, organization_id: str) -> Dict[str, Any]:
    """The report as the page shows it: frozen when published, live while draft."""
    detail = schemas.Report.model_validate(report).model_dump()
    detail["test_run_ids"] = report_crud.get_report_test_run_ids(db, report.id)
    detail["tagged_run_ids"] = run_ids_of(db, report)[1]
    detail["requirement_ids"] = report_crud.get_report_requirement_ids(db, report.id)
    if report.is_published:
        detail["metrics"] = report.metrics
        detail["sections"] = report.sections or {}
        return detail
    context, metrics = _compute(db, report)
    detail["metrics"] = metrics.model_dump(mode="json")
    detail["sections"] = build_sections(
        db, context, _organization(db, organization_id), strict=False
    )
    return detail


def publish_report(
    db: Session, report_id: uuid.UUID, organization_id: str, user_id: str
) -> models.Report:
    report = load_draft(db, report_id, organization_id, user_id)
    context, metrics = _compute(db, report)
    if report.run_tag:
        # Freeze which runs the tag resolved to, so a run tagged later can't join.
        report_crud.set_report_test_runs(
            db, report.id, context.test_run_ids, organization_id, user_id
        )
    if not context.test_run_ids:
        raise ReportError("Pick at least one test run before publishing")
    try:
        sections = build_sections(db, context, _organization(db, organization_id), strict=True)
    except Exception as e:
        # Publishing freezes every section; one that can't be built blocks it.
        raise ReportError(f"A report section could not be built, so nothing was published: {e}")

    report_crud.insert_report_results(
        db,
        [
            {
                "report_id": report.id,
                "organization_id": report.organization_id,
                "project_id": report.project_id,
                "test_id": r.test_id,
                "test_result_id": r.test_result_id,
                "test_run_id": r.test_run_id,
                "requirement_id": r.requirement_id,
                "parent_requirement_id": _parent_of(metrics, r.requirement_id),
                "execution": r.execution,
                "verdict": r.verdict,
                "overridden": r.overridden,
            }
            for r in context.counted
        ],
    )
    published_at = datetime.now(timezone.utc)
    frozen = {
        "report_id": str(report.id),
        "title": report.title,
        "summary": report.summary,
        "recommendation": report.recommendation,
        "is_release": report.is_release,
        "published_at": published_at.isoformat(),
        "endpoint": endpoint_snapshot(report.endpoint),
        "metrics": metrics.model_dump(mode="json"),
        "sections": sections,
    }
    digest = snapshot_hash(frozen, context.counted)
    report_crud.freeze_report(
        db,
        report,
        {
            "status": REPORT_STATUS_PUBLISHED,
            "published_at": published_at,
            "published_by_id": uuid.UUID(str(user_id)),
            "endpoint_snapshot": frozen["endpoint"],
            "metrics": frozen["metrics"],
            "sections": sections,
            "snapshot_hash": digest,
        },
    )

    record_audit_event(
        audit_action(Permission.Report.PUBLISH),
        organization_id,
        db=db,
        resource_id=report.id,
        resource_label=report.title,
        project_id=report.project_id,
        changes=[
            FieldChange(field="snapshot_hash", kind="value", after=digest),
            FieldChange(field="test_runs", kind="value", after=run_hashes(context.counted)),
        ],
    )
    return load_report(db, report.id, organization_id, user_id)


def _parent_of(metrics: schemas.ReportMetrics, requirement_id: Optional[uuid.UUID]):
    if requirement_id is None:
        return None
    for row in metrics.requirements:
        if row.id == requirement_id:
            return row.parent_id
    return None


def copy_report(
    db: Session, report_id: uuid.UUID, organization_id: str, user_id: str
) -> models.Report:
    """A new draft with the same endpoint, runs, requirements and text.

    A report that picked its runs by tag is copied with the tag (publishing froze the
    runs it resolved to, but the copy is the next version and keeps following the tag);
    one picked by hand keeps the runs that still exist.
    """
    source = load_report(db, report_id, organization_id, user_id)
    picked = (
        []
        if source.run_tag
        else report_crud.existing_run_ids(db, report_crud.get_report_test_run_ids(db, source.id))
    )
    requirement_ids = [
        row.id
        for row in report_crud.get_requirements(
            db, report_crud.get_report_requirement_ids(db, source.id)
        )
    ]
    data = schemas.ReportCreate(
        title=f"{source.title} (copy)"[:200],
        summary=source.summary,
        recommendation=source.recommendation,
        is_release=source.is_release,
        run_tag=source.run_tag,
        # A copy of a published report is its next version: compare with it.
        baseline_report_id=source.id if source.is_published else source.baseline_report_id,
        result_rule=source.result_rule,
        endpoint_id=source.endpoint_id,
        test_run_ids=picked,
        requirement_ids=requirement_ids,
    )
    return create_report(db, data, organization_id, user_id)


def export_pdf(db: Session, report: models.Report, organization_id: str) -> bytes:
    """The report as a PDF, recorded as an export."""
    # Local import: reportlab loads only when someone exports.
    from rhesis.backend.app.services.report.pdf import render_report_pdf

    detail = report_detail(db, report, organization_id)
    if report.is_published and report.endpoint_snapshot:
        detail["endpoint"] = {"name": report.endpoint_snapshot.get("name")}
    content = render_report_pdf(db, report, detail, _organization(db, organization_id))
    record_export(db, report, organization_id)
    return content


def record_export(db: Session, report: models.Report, organization_id: str) -> None:
    """Note a PDF export in the audit log. A no-op without the audit log (Community)."""
    record_audit_event(
        audit_action(Permission.Report.EXPORT),
        organization_id,
        db=db,
        resource_id=report.id,
        resource_label=report.title,
        project_id=report.project_id,
        changes=[FieldChange(field="snapshot_hash", kind="value", after=report.snapshot_hash)],
    )
