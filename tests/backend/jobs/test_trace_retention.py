"""jobs/trace_retention.py: the sweep is disabled by default, keys trace
deletion on ``created_at`` per org, and respects per-org retention windows
resolved from the tier catalog. Integration-style, using
``real_commit_test_db``: the sweep opens its own ``SessionLocal()``
connections, so writes must be genuinely committed.

Modelled on ``test_retention.py`` (the job retention sweep), with the
additions the plan calls out: org-boundary isolation (a missing
``organization_id`` predicate under ``bypass_tenant_filter`` would silently
delete another org's data), per-org error isolation, dry-run vs live, and
the global ``TRACE_RETENTION_DAYS`` override.
"""

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from rhesis.backend.app.crud.telemetry import count_traces_with_spans_before
from rhesis.backend.app.crud.trace_usage import refresh_trace_usage
from rhesis.backend.app.models.annotation import Annotation
from rhesis.backend.app.models.project import Project
from rhesis.backend.app.models.status import Status
from rhesis.backend.app.models.trace import Trace
from rhesis.backend.app.quota import QuotaPolicy, QuotaRegistry
from rhesis.backend.jobs import trace_retention
from rhesis.backend.jobs.trace_retention import sweep_expired_traces
from tests.backend.fixtures.rls import scope_session_to_org, scope_session_to_project
from tests.backend.fixtures.test_setup import create_test_organization_and_user

_NOW = datetime.now(timezone.utc)
_OLD = _NOW - timedelta(days=100)
_RECENT = _NOW - timedelta(days=1)


class _FixedPolicyProvider:
    def __init__(self, policy: QuotaPolicy):
        self._policy = policy

    def get_policy(self, org=None) -> QuotaPolicy:
        return self._policy


@pytest.fixture
def clean_registry():
    """Reset the registry before each test, restore the real state after.

    Mirrors ``clean_registry`` in ``test_quota_registry.py``, and the
    save/restore is the whole point. A bare ``QuotaRegistry.reset()`` on
    teardown is not enough: ``ee.bootstrap()`` installs the config-backed
    provider once at process import time, so resetting leaves the *default*
    provider -- with real free-tier integer limits -- for the rest of the
    suite. A later test that mocks its DB session then reaches
    ``check_quota``'s ceiling comparison with a Mock usage value and dies on
    ``Mock < int``, in a file that has nothing to do with quotas.
    """
    saved_provider = QuotaRegistry._provider
    QuotaRegistry.reset()
    yield
    QuotaRegistry._provider = saved_provider


def _install(policy: QuotaPolicy) -> None:
    QuotaRegistry.set_quota_provider(_FixedPolicyProvider(policy))


def _settings(monkeypatch, *, enabled: bool, dry_run: bool = False, override_days=None):
    monkeypatch.setattr(
        "rhesis.backend.jobs.trace_retention.get_trace_retention_settings",
        lambda: SimpleNamespace(enabled=enabled, dry_run=dry_run, override_days=override_days),
    )


def _org(db: Session, name: str, email: str):
    org, user, _ = create_test_organization_and_user(db, name, email, f"{name} User")
    user.organization_id = org.id
    db.commit()
    return org, user


def _org_id(org) -> str:
    """Accept an Organization or a bare id.

    create_organization calls expire_all(), so building a second org
    invalidates the first. Once its scope has moved, refreshing that
    stale object is blocked by RLS, so callers pass the id instead.
    """
    return str(getattr(org, "id", org))


_LIVE = SimpleNamespace(enabled=False, dry_run=False, override_days=None)


def _live_window(monkeypatch, days: int) -> None:
    """Have every org choose *days*, which the sweep applies for real."""
    monkeypatch.setattr(trace_retention, "org_retention_days", lambda _org: days)


def _choose_org_retention(db: Session, org, days: int) -> None:
    scope_session_to_org(db, _org_id(org))
    db.execute(
        text("UPDATE organization SET organization_settings = :s WHERE id = :id"),
        {"s": json.dumps({"version": 1, "traces": {"retention_days": days}}), "id": _org_id(org)},
    )
    db.commit()


def _project(db: Session, org, attributes: dict | None = None) -> str:
    scope_session_to_org(db, _org_id(org))
    proj = Project(
        name="retention-test-project", organization_id=_org_id(org), attributes=attributes or {}
    )
    db.add(proj)
    db.commit()
    project_id = str(proj.id)
    db.expunge(proj)
    return project_id


def _trace(db: Session, org, project_id: str, *, created_at, trace_id: str = "deadbeef" * 4) -> str:
    # trace is project-scoped and project_isolation is RESTRICTIVE, so the
    # session must sit on this org and project before the INSERT.
    scope_session_to_org(db, _org_id(org))
    scope_session_to_project(db, project_id)
    t = Trace(
        trace_id=trace_id,
        span_id="abcd1234" * 2,
        project_id=project_id,
        organization_id=_org_id(org),
        environment="test",
        span_name="test-span",
        span_kind="INTERNAL",
        start_time=created_at,
        end_time=created_at + timedelta(seconds=1),
        duration_ms=1000.0,
        status_code="OK",
        attributes={},
        events=[],
        links=[],
        resource={},
        created_at=created_at,
    )
    db.add(t)
    db.flush()
    row_id = str(t.id)
    db.execute(
        text("UPDATE trace SET created_at = :ts WHERE id = :id"),
        {"ts": created_at, "id": row_id},
    )
    db.commit()
    db.expunge(t)
    return row_id


def _annotate(
    db: Session, org, project_id: str, span_row_id: str, user_id, *, on_project: bool = True
) -> str:
    """A person's annotation on one span row of a trace, with or without its project."""
    scope_session_to_org(db, _org_id(org))
    scope_session_to_project(db, project_id)
    status = Status(name="Open", organization_id=_org_id(org), project_id=project_id)
    db.add(status)
    db.flush()
    annotation = Annotation(
        entity_type="Trace",
        entity_id=span_row_id,
        target_type="trace",
        status_id=status.id,
        user_id=user_id,
        organization_id=_org_id(org),
        project_id=project_id if on_project else None,
    )
    db.add(annotation)
    db.commit()
    annotation_id = str(annotation.id)
    db.expunge(annotation)
    return annotation_id


def _trace_exists(db: Session, org, project_id: str, trace_id: str) -> bool:
    """Whether the row is really still there, not merely whether it is visible.

    This SELECT is subject to RLS. An out-of-scope trace reads as absent, so an
    unscoped check would report a surviving row as deleted and let a retention
    assertion pass for the wrong reason. Scoping to the row's own org and
    project first makes "not found" mean deleted.
    """
    scope_session_to_org(db, _org_id(org))
    scope_session_to_project(db, project_id)
    db.expire_all()
    return (
        db.execute(text("SELECT 1 FROM trace WHERE id = :id"), {"id": trace_id}).first() is not None
    )


@pytest.mark.integration
class TestSweepDisabledByDefault:
    def test_disabled_deletes_nothing(self, monkeypatch, real_commit_test_db: Session):
        _settings(monkeypatch, enabled=False)
        db = real_commit_test_db
        org, user = _org(db, "Trace Ret Disabled Org", "trace-ret-disabled@test.com")
        project_id = _project(db, org)
        old_trace_id = _trace(db, org, project_id, created_at=_OLD)

        result = sweep_expired_traces()

        assert result["enabled"] is False
        assert _trace_exists(db, org, project_id, old_trace_id)


@pytest.mark.integration
class TestSweepDeletesPastTheWindow:
    def test_deletes_old_traces_but_keeps_recent(
        self, monkeypatch, real_commit_test_db: Session, clean_registry
    ):
        _settings(monkeypatch, enabled=True)
        monkeypatch.setattr(
            "rhesis.backend.app.quota.get_application_settings",
            lambda: SimpleNamespace(usage_quotas_enabled=True),
        )
        _install(QuotaPolicy(limits={}, trace_retention_days=30))
        db = real_commit_test_db
        org, user = _org(db, "Trace Ret Delete Org", "trace-ret-delete@test.com")
        project_id = _project(db, org)

        old_trace_id = _trace(db, org, project_id, created_at=_OLD)
        recent_trace_id = _trace(db, org, project_id, created_at=_RECENT)

        result = sweep_expired_traces()

        assert result["enabled"] is True
        assert result["dry_run"] is False
        assert result["traces_affected"] >= 1
        assert not _trace_exists(db, org, project_id, old_trace_id)
        assert _trace_exists(db, org, project_id, recent_trace_id)


@pytest.mark.integration
class TestSweepDryRun:
    def test_dry_run_counts_without_deleting(
        self, monkeypatch, real_commit_test_db: Session, clean_registry
    ):
        _settings(monkeypatch, enabled=True, dry_run=True)
        monkeypatch.setattr(
            "rhesis.backend.app.quota.get_application_settings",
            lambda: SimpleNamespace(usage_quotas_enabled=True),
        )
        _install(QuotaPolicy(limits={}, trace_retention_days=30))
        db = real_commit_test_db
        org, user = _org(db, "Trace Ret DryRun Org", "trace-ret-dryrun@test.com")
        project_id = _project(db, org)
        old_trace_id = _trace(db, org, project_id, created_at=_OLD)

        result = sweep_expired_traces()

        assert result["dry_run"] is True
        assert result["traces_affected"] >= 1
        assert _trace_exists(db, org, project_id, old_trace_id), "dry-run must not actually delete"


@pytest.mark.integration
class TestSweepDeletesInBatches:
    def test_all_expired_rows_go_even_when_they_span_several_batches(
        self, monkeypatch, real_commit_test_db: Session, clean_registry
    ):
        """The delete is chunked to bound lock duration and WAL growth, so the
        loop has to come back for the remaining rows. Batch size is patched
        down to 2 rather than writing DELETE_BATCH_SIZE rows.

        Calls ``_sweep_organization`` directly rather than the task: the task
        sweeps every org in the database, so a total row count would also pick
        up whatever other tests in this file left behind.
        """
        monkeypatch.setattr(trace_retention, "DELETE_BATCH_SIZE", 2)
        db = real_commit_test_db
        org, _ = _org(db, "Trace Batch Org", "trace-batch@test.com")
        project_id = _project(db, org)

        # 5 expired rows over a batch size of 2: three passes, the last short.
        old_ids = [_trace(db, org, project_id, created_at=_OLD) for _ in range(5)]
        recent_id = _trace(db, org, project_id, created_at=_RECENT)

        _live_window(monkeypatch, 30)
        deleted = trace_retention._sweep_organization(org, _NOW, _LIVE)

        assert deleted == 5, "every expired row must go, not just the first batch"
        for trace_id in old_ids:
            assert not _trace_exists(db, org, project_id, trace_id)
        assert _trace_exists(db, org, project_id, recent_id), "a recent trace must survive batching"


@pytest.mark.integration
class TestSweepUnlimitedRetention:
    def test_unlimited_retention_skips_the_org(
        self, monkeypatch, real_commit_test_db: Session, clean_registry
    ):
        """An org whose resolved trace_retention_days is None (unlimited, e.g.
        enterprise default) is skipped entirely."""
        _settings(monkeypatch, enabled=True)
        monkeypatch.setattr(
            "rhesis.backend.app.quota.get_application_settings",
            lambda: SimpleNamespace(usage_quotas_enabled=True),
        )
        _install(QuotaPolicy(limits={}, trace_retention_days=None))
        db = real_commit_test_db
        org, user = _org(db, "Trace Ret Unlimited Org", "trace-ret-unlimited@test.com")
        project_id = _project(db, org)
        old_trace_id = _trace(db, org, project_id, created_at=_OLD)

        result = sweep_expired_traces()

        assert result["orgs_swept"] == 0
        assert _trace_exists(db, org, project_id, old_trace_id)


@pytest.mark.integration
class TestSweepGlobalOverride:
    def test_override_days_supersedes_tier_retention(
        self, monkeypatch, real_commit_test_db: Session, clean_registry
    ):
        """TRACE_RETENTION_DAYS env var overrides the tier-resolved value.
        With a 200-day override, a 100-day-old trace is kept."""
        _settings(monkeypatch, enabled=True, override_days=200)
        monkeypatch.setattr(
            "rhesis.backend.app.quota.get_application_settings",
            lambda: SimpleNamespace(usage_quotas_enabled=True),
        )
        _install(QuotaPolicy(limits={}, trace_retention_days=30))
        db = real_commit_test_db
        org, user = _org(db, "Trace Ret Override Org", "trace-ret-override@test.com")
        project_id = _project(db, org)
        old_trace_id = _trace(db, org, project_id, created_at=_OLD)

        sweep_expired_traces()

        assert _trace_exists(db, org, project_id, old_trace_id), (
            "100-day-old trace should survive a 200-day override"
        )


@pytest.mark.integration
class TestSweepOrgIsolation:
    def test_sweeping_one_org_never_touches_another_orgs_traces(
        self, monkeypatch, real_commit_test_db: Session
    ):
        """Regression guard: _sweep_organization uses an explicit
        organization_id filter. Without it, the delete under
        bypass_tenant_filter would wipe every org's expired traces."""
        _settings(monkeypatch, enabled=True)
        db = real_commit_test_db
        org_a, _ = _org(db, "Trace Iso Org A", "trace-iso-a@test.com")
        org_a_id = _org_id(org_a)
        org_b, _ = _org(db, "Trace Iso Org B", "trace-iso-b@test.com")
        org_b_id = _org_id(org_b)
        proj_a = _project(db, org_a_id)
        proj_b = _project(db, org_b_id)

        trace_a_id = _trace(db, org_a_id, proj_a, created_at=_OLD)
        trace_b_id = _trace(db, org_b_id, proj_b, created_at=_OLD)

        _live_window(monkeypatch, 30)
        trace_retention._sweep_organization(org_b, _NOW, _LIVE)

        assert _trace_exists(db, org_a_id, proj_a, trace_a_id), (
            "sweeping org_b must not delete org_a's traces"
        )
        assert not _trace_exists(db, org_b_id, proj_b, trace_b_id)

    def test_one_organizations_failure_does_not_block_the_rest(
        self, monkeypatch, real_commit_test_db: Session, clean_registry
    ):
        _settings(monkeypatch, enabled=True)
        monkeypatch.setattr(
            "rhesis.backend.app.quota.get_application_settings",
            lambda: SimpleNamespace(usage_quotas_enabled=True),
        )
        _install(QuotaPolicy(limits={}, trace_retention_days=30))
        db = real_commit_test_db
        org_a, _ = _org(db, "Trace Fail Org A", "trace-fail-a@test.com")
        org_a_id = _org_id(org_a)
        org_b, _ = _org(db, "Trace Fail Org B", "trace-fail-b@test.com")
        org_b_id = _org_id(org_b)
        proj_a = _project(db, org_a_id)
        proj_b = _project(db, org_b_id)

        trace_a_id = _trace(db, org_a_id, proj_a, created_at=_OLD)
        trace_b_id = _trace(db, org_b_id, proj_b, created_at=_OLD)

        real_sweep = trace_retention._sweep_organization

        def flaky_sweep(org, now, settings):
            if str(org.id) == org_a_id:
                raise RuntimeError("simulated failure")
            return real_sweep(org, now, settings)

        monkeypatch.setattr(trace_retention, "_sweep_organization", flaky_sweep)

        result = sweep_expired_traces()

        assert _trace_exists(db, org_a_id, proj_a, trace_a_id), "org_a's failure is swallowed"
        assert not _trace_exists(db, org_b_id, proj_b, trace_b_id), "org_b is still swept"
        assert result["orgs_failed"] >= 1, (
            "a failed org must be counted, not reported as a clean run"
        )

    def test_a_failed_sweep_is_not_reported_as_a_clean_run(
        self, monkeypatch, real_commit_test_db: Session, clean_registry
    ):
        """_sweep_organization returns None on failure, not 0, so a run where
        every org errored is distinguishable from "nothing to delete" -- the
        two used to be identical in the returned dict."""
        _settings(monkeypatch, enabled=True)
        monkeypatch.setattr(
            "rhesis.backend.app.quota.get_application_settings",
            lambda: SimpleNamespace(usage_quotas_enabled=True),
        )
        _install(QuotaPolicy(limits={}, trace_retention_days=30))
        db = real_commit_test_db
        org, _ = _org(db, "Trace AllFail Org", "trace-allfail@test.com")
        project_id = _project(db, org)
        old_trace_id = _trace(db, org, project_id, created_at=_OLD)

        monkeypatch.setattr(
            trace_retention,
            "_sweep_organization",
            lambda org, now, settings: None,
        )

        result = sweep_expired_traces()

        assert result["traces_affected"] == 0
        assert result["orgs_swept"] == 0
        assert result["orgs_failed"] >= 1
        assert _trace_exists(db, org, project_id, old_trace_id)


@pytest.mark.integration
class TestSweepKeepsTraceUsageInStep:
    def test_a_deleted_trace_loses_its_usage_row(
        self, monkeypatch, real_commit_test_db: Session, clean_registry
    ):
        """The list reads usage rows, so a swept trace must stop counting there too."""
        _settings(monkeypatch, enabled=True)
        monkeypatch.setattr(
            "rhesis.backend.app.quota.get_application_settings",
            lambda: SimpleNamespace(usage_quotas_enabled=True),
        )
        _install(QuotaPolicy(limits={}, trace_retention_days=30))
        db = real_commit_test_db
        org, _ = _org(db, "Trace Ret Usage Org", "trace-ret-usage@test.com")
        org_id = _org_id(org)
        project_id = _project(db, org_id)
        _trace(db, org_id, project_id, created_at=_OLD)
        scope_session_to_org(db, org_id)
        scope_session_to_project(db, project_id)
        refresh_trace_usage(db, org_id, ["deadbeef" * 4])
        db.commit()

        sweep_expired_traces()

        scope_session_to_org(db, org_id)
        scope_session_to_project(db, project_id)
        remaining = db.execute(
            text("SELECT count(*) FROM trace_usage WHERE trace_id = :t"), {"t": "deadbeef" * 4}
        ).scalar()
        assert remaining == 0


@pytest.mark.integration
class TestChosenRetention:
    """A window chosen in the UI deletes even with the sweep switched off."""

    def test_an_org_window_deletes_with_the_sweep_off_and_dry_run_on(
        self, monkeypatch, real_commit_test_db: Session
    ):
        _settings(monkeypatch, enabled=False, dry_run=True)
        db = real_commit_test_db
        org, _ = _org(db, "Trace Chosen Org", "trace-chosen-org@test.com")
        org_id = _org_id(org)
        project_id = _project(db, org_id)
        old_id = _trace(db, org_id, project_id, created_at=_OLD)
        recent_id = _trace(db, org_id, project_id, created_at=_RECENT)
        _choose_org_retention(db, org_id, 30)

        sweep_expired_traces()

        assert not _trace_exists(db, org_id, project_id, old_id)
        assert _trace_exists(db, org_id, project_id, recent_id)

    def test_a_project_window_applies_to_that_project_only(
        self, monkeypatch, real_commit_test_db: Session
    ):
        _settings(monkeypatch, enabled=False)
        db = real_commit_test_db
        org, _ = _org(db, "Trace Chosen Project Org", "trace-chosen-project@test.com")
        org_id = _org_id(org)
        chosen = _project(db, org_id, {"trace_retention_days": 30})
        inherits = _project(db, org_id)
        chosen_old = _trace(db, org_id, chosen, created_at=_OLD)
        inherits_old = _trace(db, org_id, inherits, created_at=_OLD)

        sweep_expired_traces()

        assert not _trace_exists(db, org_id, chosen, chosen_old)
        assert _trace_exists(db, org_id, inherits, inherits_old), "no window, nothing deleted"

    def test_a_project_never_keeps_traces_longer_than_its_org(
        self, monkeypatch, real_commit_test_db: Session
    ):
        _settings(monkeypatch, enabled=False)
        db = real_commit_test_db
        org, _ = _org(db, "Trace Longer Project Org", "trace-longer-project@test.com")
        org_id = _org_id(org)
        project_id = _project(db, org_id, {"trace_retention_days": 365})
        old_id = _trace(db, org_id, project_id, created_at=_OLD)
        _choose_org_retention(db, org_id, 30)

        sweep_expired_traces()

        assert not _trace_exists(db, org_id, project_id, old_id)

    def test_a_chosen_window_is_held_to_the_plan(self, monkeypatch, real_commit_test_db: Session):
        _settings(monkeypatch, enabled=False, override_days=30)
        db = real_commit_test_db
        org, _ = _org(db, "Trace Capped Org", "trace-capped@test.com")
        org_id = _org_id(org)
        project_id = _project(db, org_id, {"trace_retention_days": 365})
        old_id = _trace(db, org_id, project_id, created_at=_OLD)

        sweep_expired_traces()

        assert not _trace_exists(db, org_id, project_id, old_id)


@pytest.mark.integration
class TestAnnotatedTracesAreKept:
    """A trace someone annotated outlives the window, all of its spans with it."""

    @pytest.mark.parametrize("on_project", [True, False])
    def test_an_annotated_trace_is_kept_whole(
        self, monkeypatch, real_commit_test_db: Session, on_project
    ):
        _settings(monkeypatch, enabled=False)
        db = real_commit_test_db
        org, user = _org(
            db, f"Trace Annotated Org {on_project}", f"trace-annotated-{on_project}@test.com"
        )
        org_id, user_id = _org_id(org), user.id
        project_id = _project(db, org_id, {"trace_retention_days": 30})
        kept_root = _trace(db, org_id, project_id, created_at=_OLD, trace_id="a" * 32)
        kept_child = _trace(db, org_id, project_id, created_at=_OLD, trace_id="a" * 32)
        other = _trace(db, org_id, project_id, created_at=_OLD, trace_id="b" * 32)
        _annotate(db, org_id, project_id, kept_root, user_id, on_project=on_project)

        scope_session_to_project(db, project_id)
        assert count_traces_with_spans_before(db, org_id, project_id, _NOW) == 1
        sweep_expired_traces()

        assert _trace_exists(db, org_id, project_id, kept_root)
        assert _trace_exists(db, org_id, project_id, kept_child), "the whole trace stays"
        assert not _trace_exists(db, org_id, project_id, other)

    def test_a_deleted_annotation_keeps_nothing(self, monkeypatch, real_commit_test_db: Session):
        _settings(monkeypatch, enabled=False)
        db = real_commit_test_db
        org, user = _org(db, "Trace Unannotated Org", "trace-unannotated@test.com")
        org_id = _org_id(org)
        project_id = _project(db, org_id, {"trace_retention_days": 30})
        root = _trace(db, org_id, project_id, created_at=_OLD, trace_id="c" * 32)
        annotation_id = _annotate(db, org_id, project_id, root, user.id)
        db.execute(
            text("UPDATE annotation SET deleted_at = now() WHERE id = :id"), {"id": annotation_id}
        )
        db.commit()

        sweep_expired_traces()

        assert not _trace_exists(db, org_id, project_id, root)
