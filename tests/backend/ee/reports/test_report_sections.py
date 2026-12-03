"""EE report sections (by impact, people, stats) and the report audit trail.

Run with: cd apps/backend && uv run pytest ../../tests/backend/ee/reports -v
"""

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import status

from rhesis.backend.app import models
from rhesis.backend.app.features import FeatureName, FeatureRegistry
from rhesis.backend.app.utils.crud_utils import get_or_create_type_lookup
from rhesis.backend.ee.reports import register_reports
from tests.backend.routes.test_report import _Builder, _create, _detail

pytestmark = [pytest.mark.ee, pytest.mark.integration]


@pytest.fixture(autouse=True)
def _reports_registered():
    register_reports()


@pytest.fixture
def build(test_db, test_org_id, authenticated_user_id, db_status, db_endpoint):
    return _Builder(test_db, test_org_id, authenticated_user_id, db_status.id, db_endpoint)


def _impact(test_db, name, org_id, user_id):
    lookup = get_or_create_type_lookup(
        db=test_db,
        type_name="RequirementImpact",
        type_value=name,
        organization_id=org_id,
        user_id=user_id,
        commit=False,
    )
    test_db.flush()
    return lookup


def _deny(monkeypatch, feature):
    original = FeatureRegistry.is_available.__func__

    def is_available(cls, name, org):
        return name != feature and original(cls, name, org)

    monkeypatch.setattr(FeatureRegistry, "is_available", classmethod(is_available))


class TestByImpact:
    def test_rows_in_seeded_order_only_tested_impacts(
        self, authenticated_client, build, test_db, db_endpoint, test_org_id, authenticated_user_id
    ):
        legal = _impact(test_db, "Legal & compliance", test_org_id, authenticated_user_id)
        safety = _impact(test_db, "Safety", test_org_id, authenticated_user_id)
        reputation = _impact(test_db, "Reputation", test_org_id, authenticated_user_id)
        advice = build.requirement("Advice")
        advice.impact_id = legal.id
        handoff = build.requirement("Handoff")
        handoff.impact_id = reputation.id
        unrun = build.requirement("Never run")
        unrun.impact_id = safety.id
        plain = build.requirement("No impact")
        run = build.run()
        build.result(run, build.test(advice), "pass")
        build.result(run, build.test(advice), "fail")
        build.result(run, build.test(handoff), "fail")
        build.result(run, build.test(plain), "pass")
        build.commit()

        report = _create(
            authenticated_client,
            db_endpoint.id,
            runs=[run],
            requirements=[advice, handoff, unrun, plain],
        )
        section = _detail(authenticated_client, report["id"])["sections"]["by_impact"]

        assert [row["name"] for row in section["impacts"]] == [
            "Legal & compliance",
            "Reputation",
            "Not set",
        ]
        legal_row = section["impacts"][0]
        assert (legal_row["tests"], legal_row["passed"], legal_row["failed"]) == (2, 1, 1)
        assert legal_row["pass_rate"] == 50.0
        assert section["requirements"][str(unrun.id)] == "Safety"
        assert section["requirements"][str(plain.id)] == "Not set"

    def test_left_out_without_the_feature(
        self, authenticated_client, build, db_endpoint, monkeypatch
    ):
        _deny(monkeypatch, FeatureName.ADVANCED_REPORTS)
        run = build.run()
        build.result(run, build.test())
        build.commit()
        report = _create(authenticated_client, db_endpoint.id, runs=[run])
        sections = _detail(authenticated_client, report["id"])["sections"]
        assert not {"by_impact", "people", "stats"} & set(sections)


class TestByImpactMatchesHeadline:
    def test_errored_only_requirement_is_not_tested(
        self, authenticated_client, build, test_db, db_endpoint, test_org_id, authenticated_user_id
    ):
        impact = _impact(test_db, "Legal", test_org_id, authenticated_user_id)
        ok, broken = build.requirement("Works"), build.requirement("Broken")
        for requirement in (ok, broken):
            requirement.impact_id = impact.id
        run = build.run()
        build.result(run, build.test(ok), "pass")
        build.result(run, build.test(broken), execution="error")
        build.commit()
        report = _create(
            authenticated_client, db_endpoint.id, runs=[run], requirements=[ok, broken]
        )

        detail = _detail(authenticated_client, report["id"])
        row = detail["sections"]["by_impact"]["impacts"][0]

        assert row["requirements_tested"] == detail["metrics"]["totals"]["requirements_tested"] == 1


def _turns_taking(db, result, project_id, *durations_ms):
    """A trace for ``result`` whose turns (root spans) took ``durations_ms``."""
    trace_id, started = uuid.uuid4().hex, datetime.now(timezone.utc)
    for ms in durations_ms:
        db.add(
            models.Trace(
                trace_id=trace_id,
                span_id=uuid.uuid4().hex[:16],
                project_id=project_id,
                organization_id=result.organization_id,
                test_result_id=result.id,
                environment="development",
                span_name="chat",
                span_kind="INTERNAL",
                start_time=started,
                end_time=started + timedelta(milliseconds=ms),
                duration_ms=ms,
                status_code="OK",
                attributes={},
                events=[],
                links=[],
                resource={},
            )
        )


class TestPeopleAndStats:
    def test_people_and_response_times(self, authenticated_client, build, test_db, db_endpoint):
        run = build.run()
        for ms in (100.0, 200.0, 900.0):
            result = build.result(run, build.test())
            _turns_taking(test_db, result, db_endpoint.project_id, ms / 2, ms / 2)
        build.result(run, build.test(), execution="error")
        build.commit()
        report = _create(authenticated_client, db_endpoint.id, runs=[run])
        sections = _detail(authenticated_client, report["id"])["sections"]

        people = sections["people"]
        assert people["author"]["id"] == report["user_id"]
        assert [p["id"] for p in people["ran_tests"]] == [str(build.user_id)]
        assert people["verdicts_changed"] == 0

        stats = sections["stats"]
        assert (stats["results_judged"], stats["results_errored"]) == (3, 1)
        assert stats["response_time_ms"] == {"mean": 400.0, "p95": 900.0, "measured": 3}

    def test_plain_report_leaves_out_people(self, authenticated_client, build, db_endpoint):
        run = build.run()
        build.result(run, build.test())
        build.commit()
        report = _create(authenticated_client, db_endpoint.id, runs=[run], is_release=False)

        sections = _detail(authenticated_client, report["id"])["sections"]
        assert "people" not in sections
        assert {"by_impact", "stats"} <= set(sections)

    def test_sections_freeze_at_publish(self, authenticated_client, build, db_endpoint):
        run = build.run()
        build.result(run, build.test())
        build.commit()
        report = _create(authenticated_client, db_endpoint.id, runs=[run])
        authenticated_client.post(f"/reports/{report['id']}/publish")

        build.result(run, build.test(), execution="error")
        build.commit()
        stats = _detail(authenticated_client, report["id"])["sections"]["stats"]
        assert (stats["results_judged"], stats["results_errored"]) == (1, 0)


class TestPdf:
    def test_enterprise_pdf_prints_sections(
        self, authenticated_client, build, db_endpoint, monkeypatch
    ):
        from rhesis.backend.ee.reports import pdf as ee_pdf

        calls = []
        for name in ("render_by_impact", "render_people", "render_stats"):
            original = getattr(ee_pdf, name)
            monkeypatch.setattr(
                ee_pdf, name, lambda data, _o=original, _n=name: calls.append(_n) or _o(data)
            )
        # The registered sections hold the original functions; re-register with the spies.
        from rhesis.backend.app.services.report.sections import (
            ReportSection,
            get_report_sections,
            register_report_section,
            reset_report_sections,
        )

        saved = get_report_sections()
        reset_report_sections()
        try:
            for section in saved:
                spy = (
                    getattr(ee_pdf, section.render_pdf.__name__, None)
                    if section.render_pdf
                    else None
                )
                register_report_section(
                    ReportSection(
                        section.key,
                        section.feature,
                        section.build,
                        render_pdf=spy or section.render_pdf,
                        placement=section.placement,
                    )
                )
            run = build.run()
            build.result(run, build.test(build.requirement("Impactful")))
            build.commit()
            report = _create(authenticated_client, db_endpoint.id, runs=[run])
            response = authenticated_client.get(f"/reports/{report['id']}/pdf")
        finally:
            reset_report_sections()
            for section in saved:
                register_report_section(section)
            register_reports()

        assert response.status_code == status.HTTP_200_OK, response.text
        assert response.content.startswith(b"%PDF")
        assert sorted(calls) == ["render_by_impact", "render_people", "render_stats"]


class TestAuditTrail:
    def test_publish_and_export_show_up(self, authenticated_client, build, db_endpoint):
        run = build.run()
        build.result(run, build.test())
        build.commit()
        report = _create(authenticated_client, db_endpoint.id, runs=[run])
        authenticated_client.post(f"/reports/{report['id']}/publish")
        assert authenticated_client.get(f"/reports/{report['id']}/pdf").status_code == 200

        response = authenticated_client.get(f"/reports/{report['id']}/audit-trail")
        assert response.status_code == status.HTTP_200_OK, response.text
        actions = [entry["action"] for entry in response.json()]
        assert "report.published" in actions
        assert "report.exported" in actions

    def test_unknown_report_is_404(self, authenticated_client):
        response = authenticated_client.get(f"/reports/{uuid.uuid4()}/audit-trail")
        assert response.status_code == status.HTTP_404_NOT_FOUND

    def test_hidden_without_the_audit_log(self, authenticated_client, db_endpoint, monkeypatch):
        report = _create(authenticated_client, db_endpoint.id)
        _deny(monkeypatch, FeatureName.AUDIT_LOG)
        response = authenticated_client.get(f"/reports/{report['id']}/audit-trail")
        assert response.status_code == status.HTTP_404_NOT_FOUND


class TestFrozenSectionsInPdf:
    def test_published_pdf_keeps_sections_after_a_downgrade(
        self, authenticated_client, build, db_endpoint, monkeypatch
    ):
        from dataclasses import replace

        from rhesis.backend.app.services.report import sections as registry

        run = build.run()
        build.result(run, build.test())
        build.commit()
        report = _create(authenticated_client, db_endpoint.id, runs=[run])
        authenticated_client.post(f"/reports/{report['id']}/publish")

        printed = []
        stats = registry._sections["stats"]
        spy = replace(stats, render_pdf=lambda data: printed.append(data) or stats.render_pdf(data))
        monkeypatch.setitem(registry._sections, "stats", spy)
        _deny(monkeypatch, FeatureName.ADVANCED_REPORTS)

        response = authenticated_client.get(f"/reports/{report['id']}/pdf")

        assert response.status_code == status.HTTP_200_OK, response.text
        assert printed, "the frozen Stats section should still print"
