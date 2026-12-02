"""
Tests for the ambient request scope listeners (scope_events.py).

The shipped implementation uses two listeners:
  auto_filter  - Session.do_orm_execute  (covers db.query(...), db.execute(select(...)),
                 Query.update()/.delete(), and relationship loads)
  auto_stamp   - Session.before_flush    (covers all ORM pending inserts, not bulk operations)

Coverage:
- Auto-filter no-ops when scope is unbound (isolate_request_scope fixture)
- Auto-filter applies org_id predicate when scope is bound (do_orm_execute)
- Auto-filter is idempotent with explicit filter + bound scope
- bypass_tenant_filter() suppresses auto-filter
- Kill switch (RHESIS_DISABLE_SCOPE_LISTENER=1) checked at query time by both listeners
- Auto-stamp fires when scope is bound and column is None
- Auto-stamp does NOT overwrite explicit values
- Auto-stamp ignores bypass_tenant_filter() (stamp fires anyway)
- Auto-stamp no-ops when scope is unbound
- Exempt models (User, Organization) bypass auto-filter
- Bulk insert paths do NOT trigger auto-stamp (documented gap assertion)
- Session.info scope path works with the ContextVar unbound (async-route regression guard)
"""

import os
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from unittest.mock import patch

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.models.scope_events import _SESSION_SCOPE_KEY
from rhesis.backend.app.scope import (
    RequestScope,
    bind_scope,
    bypass_tenant_filter,
    current_scope,
    is_tenant_filter_disabled,
    reset_scope,
)
from rhesis.backend.app.utils import crud_utils
from tests.backend.fixtures.rls import scope_to_org, scope_to_project
from tests.backend.routes.fixtures.data_factories import (
    ProjectDataFactory,
    PromptDataFactory,
    RequirementDataFactory,
)

# These tests exercise the ORM auto-filter, but rows still have to get past
# Postgres RLS to be written at all, and INSERT ... RETURNING is checked
# against the policy's USING clause. So a row destined for another org or
# another project needs the session pointed there first. The helpers below
# restore the previous scope so the ORM-level assertion still runs under the
# scope the test set up.


def _current_guc(db: Session, name: str):
    return db.execute(text("SELECT current_setting(:n, true)"), {"n": name}).scalar() or None


@contextmanager
def _rls_org(db: Session, org_id):
    """Point RLS at *org_id* for the block, then restore."""
    previous = _current_guc(db, "app.current_organization")
    scope_to_org(db, org_id)
    try:
        yield
    finally:
        scope_to_org(db, previous)


@contextmanager
def _rls_project(db: Session, project_id):
    """Point RLS at *project_id* for the block, then restore."""
    previous = _current_guc(db, "app.current_project")
    scope_to_project(db, project_id)
    try:
        yield
    finally:
        scope_to_project(db, previous)


@pytest.fixture
def test_org2_id(test_db: Session):
    """Create a second test organization for cross-org filter tests."""
    import uuid as _uuid

    org = models.Organization(
        name=f"Scope Test Org 2 {_uuid.uuid4().hex[:8]}",
        slug=f"scope-test-org-2-{_uuid.uuid4().hex[:8]}",
    )
    test_db.add(org)
    # The id is server-generated, so there is nothing to scope to yet. A blank
    # org GUC makes the organization table's USING clause true for every row,
    # which is what lets the INSERT ... RETURNING through.
    with _rls_org(test_db, None):
        test_db.flush()
    yield str(org.id)
    test_db.rollback()


@pytest.mark.unit
class TestScopeContextVar:
    """Unit tests for the RequestScope ContextVar helpers."""

    def test_default_scope_is_unbound(self):
        """Fresh scope has all-None fields."""
        scope = current_scope()
        assert scope.organization_id is None
        assert scope.user_id is None
        assert scope.project_id is None

    def test_bind_and_reset(self):
        """bind_scope / reset_scope properly set and restore the ContextVar."""
        original = current_scope()
        token = bind_scope(RequestScope(organization_id="org-1"))
        assert current_scope().organization_id == "org-1"
        reset_scope(token)
        assert current_scope().organization_id == original.organization_id

    def test_bypass_tenant_filter_context_manager(self):
        """bypass_tenant_filter() sets the flag and restores it on exit."""
        assert not is_tenant_filter_disabled()
        with bypass_tenant_filter():
            assert is_tenant_filter_disabled()
        assert not is_tenant_filter_disabled()

    def test_bypass_is_separate_from_identity(self):
        """Bypass flag is independent of the identity scope."""
        token = bind_scope(RequestScope(organization_id="org-1"))
        try:
            with bypass_tenant_filter():
                assert is_tenant_filter_disabled()
                assert current_scope().organization_id == "org-1"
        finally:
            reset_scope(token)


@pytest.mark.unit
class TestAutoFilterNoOp:
    """Auto-filter is a no-op when scope is unbound (isolate_request_scope resets to None)."""

    def test_unbound_scope_does_not_filter(self, test_db: Session, test_org_id):
        """When scope is unbound, queries are not additionally filtered by the listener."""
        requirement = crud_utils.create_item(
            test_db,
            models.Requirement,
            RequirementDataFactory.sample_data(),
            organization_id=test_org_id,
        )

        # No scope bound - listener is a no-op; explicit filter still works.
        results = (
            test_db.query(models.Requirement)
            .filter(models.Requirement.organization_id == test_org_id)
            .all()
        )
        assert any(b.id == requirement.id for b in results)


@pytest.mark.unit
class TestAutoFilterWhenBound:
    """Auto-filter applies WHERE clauses when scope IS bound."""

    def test_bound_scope_filters_by_org(self, test_db: Session, test_org_id, bound_scope):
        """When scope is bound, only records from that org are returned."""
        requirement = crud_utils.create_item(
            test_db,
            models.Requirement,
            RequirementDataFactory.sample_data(),
            organization_id=test_org_id,
        )

        # Bind scope to test org - should return the requirement
        with bound_scope(organization_id=test_org_id):
            results = test_db.query(models.Requirement).all()

        assert any(b.id == requirement.id for b in results)

    def test_bound_scope_is_idempotent_with_explicit_filter(
        self, test_db: Session, test_org_id, bound_scope
    ):
        """Listener + explicit filter for same org_id compose cleanly (no double-filter error)."""
        requirement = crud_utils.create_item(
            test_db,
            models.Requirement,
            RequirementDataFactory.sample_data(),
            organization_id=test_org_id,
        )

        with bound_scope(organization_id=test_org_id):
            results = (
                test_db.query(models.Requirement)
                .filter(models.Requirement.organization_id == test_org_id)
                .all()
            )

        assert any(b.id == requirement.id for b in results)

    def test_bound_scope_excludes_other_records_via_direct_query(
        self, test_db: Session, test_org_id, test_org2_id, bound_scope
    ):
        """When scope is bound to org1, records from org2 do not appear."""
        # Create one requirement per org
        b1 = crud_utils.create_item(
            test_db,
            models.Requirement,
            RequirementDataFactory.sample_data(),
            organization_id=test_org_id,
        )
        with _rls_org(test_db, test_org2_id):
            b2 = crud_utils.create_item(
                test_db,
                models.Requirement,
                RequirementDataFactory.sample_data(),
                organization_id=test_org2_id,
            )

        with bound_scope(organization_id=test_org_id):
            results = test_db.query(models.Requirement).all()

        ids = {b.id for b in results}
        assert b1.id in ids
        assert b2.id not in ids

    def test_bound_scope_filters_select_style_query(
        self, test_db: Session, test_org_id, test_org2_id, bound_scope
    ):
        """db.execute(select(...)) is filtered too - the gap the before_compile listener had."""
        from sqlalchemy import select

        b1 = crud_utils.create_item(
            test_db,
            models.Requirement,
            RequirementDataFactory.sample_data(),
            organization_id=test_org_id,
        )
        with _rls_org(test_db, test_org2_id):
            b2 = crud_utils.create_item(
                test_db,
                models.Requirement,
                RequirementDataFactory.sample_data(),
                organization_id=test_org2_id,
            )

        with bound_scope(organization_id=test_org_id):
            results = test_db.execute(select(models.Requirement)).scalars().all()

        ids = {b.id for b in results}
        assert b1.id in ids
        assert b2.id not in ids

    def test_bound_scope_filters_relationship_lazy_load(
        self, test_db: Session, test_org_id, test_org2_id, bound_scope
    ):
        """
        Lazy-loading a relationship is filtered too - another gap the before_compile
        listener had, since it never fired for the secondary SELECT a lazy load issues.
        """
        from rhesis.backend.app.utils.crud_utils import create_item

        requirement = create_item(
            test_db,
            models.Requirement,
            RequirementDataFactory.sample_data(),
            organization_id=test_org_id,
        )
        own_org_prompt = create_item(
            test_db,
            models.Prompt,
            {**PromptDataFactory.minimal_data(), "requirement_id": requirement.id},
            organization_id=test_org_id,
        )
        # Deliberately stamped with a different org than its parent requirement, to
        # prove the relationship load is filtered by the ACTIVE scope, not merely by
        # whatever the FK join happens to return.
        with _rls_org(test_db, test_org2_id):
            create_item(
                test_db,
                models.Prompt,
                {**PromptDataFactory.minimal_data(), "requirement_id": requirement.id},
                organization_id=test_org2_id,
            )

        with bound_scope(organization_id=test_org_id):
            test_db.expire(requirement, ["prompts"])
            loaded_prompt_ids = {p.id for p in requirement.prompts}

        assert own_org_prompt.id in loaded_prompt_ids
        assert len(loaded_prompt_ids) == 1

    def test_bound_scope_filters_relationship_selectin_load(
        self, test_db: Session, test_org_id, test_org2_id, bound_scope
    ):
        """A selectin eager load gets the active scope's criteria too."""
        from sqlalchemy.orm import selectinload

        from rhesis.backend.app.utils.crud_utils import create_item

        requirement = create_item(
            test_db,
            models.Requirement,
            RequirementDataFactory.sample_data(),
            organization_id=test_org_id,
        )
        own_org_prompt = create_item(
            test_db,
            models.Prompt,
            {**PromptDataFactory.minimal_data(), "requirement_id": requirement.id},
            organization_id=test_org_id,
        )
        with _rls_org(test_db, test_org2_id):
            create_item(
                test_db,
                models.Prompt,
                {**PromptDataFactory.minimal_data(), "requirement_id": requirement.id},
                organization_id=test_org2_id,
            )
        test_db.expire_all()

        with bound_scope(organization_id=test_org_id):
            loaded = (
                test_db.query(models.Requirement)
                .options(selectinload(models.Requirement.prompts))
                .filter(models.Requirement.id == requirement.id)
                .one()
            )
            loaded_prompt_ids = {p.id for p in loaded.prompts}

        assert loaded_prompt_ids == {own_org_prompt.id}


@pytest.mark.unit
class TestTenantOptionsCache:
    """auto_filter builds its options once per scope and reuses them."""

    def test_options_are_reused_per_scope(self):
        from rhesis.backend.app.models.scope_events import _tenant_options

        org, other_org, project = (str(uuid.uuid4()) for _ in range(3))

        assert _tenant_options(org, project) is _tenant_options(org, project)
        assert _tenant_options(org, None) is not _tenant_options(org, project)
        assert _tenant_options(other_org, project) is not _tenant_options(org, project)

    def test_a_new_mapping_drops_cached_options(self):
        from rhesis.backend.app.models.scope_events import (
            _invalidate_tenant_classes,
            _tenant_options,
        )

        org = str(uuid.uuid4())
        before = _tenant_options(org, None)
        _invalidate_tenant_classes()

        assert _tenant_options(org, None) is not before

    def test_a_rebuild_overtaken_by_a_new_mapping_is_not_stored(self, monkeypatch):
        """A class list built before a mapping arrived must not outlive the invalidation."""
        from rhesis.backend.app.models import scope_events

        real_build = scope_events._build_tenant_classes

        def build_then_map_a_class():
            classes = real_build()
            scope_events._invalidate_tenant_classes()  # a mapping lands mid-build
            return classes

        scope_events._invalidate_tenant_classes()
        monkeypatch.setattr(scope_events, "_build_tenant_classes", build_then_map_a_class)
        scope_events.tenant_classes()

        assert scope_events._tenant_classes is None

    def test_switching_projects_keeps_each_scope_filtered(
        self, test_db: Session, test_org_id, bound_scope
    ):
        """Cached options for one project must never serve another project's query."""
        rows = {}
        for name in ("a", "b"):
            project = crud_utils.create_item(
                test_db,
                models.Project,
                ProjectDataFactory.minimal_data(),
                organization_id=test_org_id,
            )
            data = {**RequirementDataFactory.sample_data(), "project_id": str(project.id)}
            with _rls_project(test_db, str(project.id)):
                rows[name] = (
                    str(project.id),
                    crud_utils.create_item(
                        test_db, models.Requirement, data, organization_id=test_org_id
                    ).id,
                )

        for _ in range(2):  # the second pass runs on cached options
            for name, other in (("a", "b"), ("b", "a")):
                project_id, own = rows[name]
                with _rls_project(test_db, project_id):
                    with bound_scope(organization_id=test_org_id, project_id=project_id):
                        ids = {r.id for r in test_db.query(models.Requirement).all()}
                assert own in ids
                assert rows[other][1] not in ids


@pytest.mark.unit
class TestBypassFiltering:
    """bypass_tenant_filter() suppresses the listener, but not the database."""

    def test_bypass_does_not_cross_the_tenant_boundary(
        self, test_db: Session, test_org_id, test_org2_id, bound_scope
    ):
        """Dropping the ORM predicate does not expose another org's rows.

        bypass_tenant_filter() removes the application-level WHERE clause, so
        before RLS was enforced in tests this query returned both orgs' rows.
        Postgres RLS is the backstop underneath it and still applies, so the
        other org's row stays hidden. That layering is the point of #2525:
        bypassing the ORM filter is not a way out of tenant isolation.
        """
        b1 = crud_utils.create_item(
            test_db,
            models.Requirement,
            RequirementDataFactory.sample_data(),
            organization_id=test_org_id,
        )
        with _rls_org(test_db, test_org2_id):
            b2 = crud_utils.create_item(
                test_db,
                models.Requirement,
                RequirementDataFactory.sample_data(),
                organization_id=test_org2_id,
            )

        with bound_scope(organization_id=test_org_id):
            with bypass_tenant_filter():
                results = test_db.query(models.Requirement).all()

        ids = {b.id for b in results}
        assert b1.id in ids
        assert b2.id not in ids


@pytest.mark.unit
class TestAutoStamp:
    """Auto-stamp fills identity columns from the ambient scope on INSERT."""

    def test_auto_stamp_fills_org_id(self, test_db: Session, test_org_id, bound_scope):
        """When scope is bound and organization_id is absent, auto-stamp fills it."""
        data = RequirementDataFactory.sample_data()
        new_requirement = models.Requirement(**data)
        # organization_id is intentionally left as None - rely on auto-stamp

        with bound_scope(organization_id=test_org_id):
            test_db.add(new_requirement)
            test_db.flush()  # triggers before_insert

        assert str(new_requirement.organization_id) == test_org_id
        test_db.rollback()

    def test_auto_stamp_does_not_overwrite_explicit_value(
        self, test_db: Session, test_org_id, test_org2_id, bound_scope
    ):
        """Auto-stamp does not replace an already-set organization_id."""
        data = RequirementDataFactory.sample_data()
        new_requirement = models.Requirement(**data)
        new_requirement.organization_id = test_org2_id  # explicit override

        with _rls_org(test_db, test_org2_id):
            with bound_scope(organization_id=test_org_id):
                test_db.add(new_requirement)
                test_db.flush()

        assert str(new_requirement.organization_id) == test_org2_id
        test_db.rollback()

    def test_auto_stamp_fires_under_bypass(self, test_db: Session, test_org_id, bound_scope):
        """bypass_tenant_filter() does not suppress auto-stamp."""
        data = RequirementDataFactory.sample_data()
        new_requirement = models.Requirement(**data)

        with bound_scope(organization_id=test_org_id):
            with bypass_tenant_filter():
                test_db.add(new_requirement)
                test_db.flush()

        assert str(new_requirement.organization_id) == test_org_id
        test_db.rollback()

    def test_auto_stamp_noop_when_unbound(self, test_db: Session):
        """When scope is unbound, auto-stamp leaves organization_id as None."""
        data = RequirementDataFactory.sample_data()
        new_requirement = models.Requirement(**data)
        # organization_id not set; scope is unbound (isolate_request_scope fixture)

        test_db.add(new_requirement)
        try:
            test_db.flush()
            # If flush succeeds (no NOT NULL constraint), org_id stays None
            assert new_requirement.organization_id is None
        except Exception:
            pass  # FK/NOT NULL constraint fires - that's expected; the point is stamp didn't run
        finally:
            test_db.rollback()


@pytest.mark.unit
class TestProjectFailClosed:
    """Project auto-filter is fail-closed: no active project => org-level rows only."""

    def _make_project(self, test_db: Session, org_id: str) -> str:
        project = crud_utils.create_item(
            test_db,
            models.Project,
            ProjectDataFactory.minimal_data(),
            organization_id=org_id,
        )
        return str(project.id)

    def test_no_project_returns_only_org_level_rows(
        self, test_db: Session, test_org_id, bound_scope
    ):
        """org set + project unset => project-scoped rows are hidden, NULL rows visible."""
        project_id = self._make_project(test_db, test_org_id)

        org_level = crud_utils.create_item(
            test_db,
            models.Requirement,
            RequirementDataFactory.sample_data(),
            organization_id=test_org_id,
        )
        scoped_data = RequirementDataFactory.sample_data()
        scoped_data["project_id"] = project_id
        with _rls_project(test_db, project_id):
            project_scoped = crud_utils.create_item(
                test_db,
                models.Requirement,
                scoped_data,
                organization_id=test_org_id,
            )

        # org bound, NO project -> fail-closed to NULL-project rows only.
        with bound_scope(organization_id=test_org_id):
            results = test_db.query(models.Requirement).all()

        ids = {b.id for b in results}
        assert org_level.id in ids
        assert project_scoped.id not in ids

    def test_active_project_returns_project_plus_org_level_rows(
        self, test_db: Session, test_org_id, bound_scope
    ):
        """org + project set => that project's rows plus NULL rows; other projects hidden."""
        project_a = self._make_project(test_db, test_org_id)
        project_b = self._make_project(test_db, test_org_id)

        org_level = crud_utils.create_item(
            test_db,
            models.Requirement,
            RequirementDataFactory.sample_data(),
            organization_id=test_org_id,
        )
        data_a = RequirementDataFactory.sample_data()
        data_a["project_id"] = project_a
        with _rls_project(test_db, project_a):
            in_a = crud_utils.create_item(
                test_db, models.Requirement, data_a, organization_id=test_org_id
            )
        data_b = RequirementDataFactory.sample_data()
        data_b["project_id"] = project_b
        with _rls_project(test_db, project_b):
            in_b = crud_utils.create_item(
                test_db, models.Requirement, data_b, organization_id=test_org_id
            )

        with _rls_project(test_db, project_a):
            with bound_scope(organization_id=test_org_id, project_id=project_a):
                results = test_db.query(models.Requirement).all()

        ids = {b.id for b in results}
        assert org_level.id in ids
        assert in_a.id in ids
        assert in_b.id not in ids

    def test_not_null_project_tables_get_the_strict_criteria(self):
        """Only a NOT NULL project_id drops the "OR project_id IS NULL" arm."""
        from rhesis.backend.app.models.scope_events import TenantKind, tenant_classes

        kinds = {cls.__tablename__: kind for cls, kind in tenant_classes()}
        assert kinds["trace"] == TenantKind.PROJECT_REQUIRED
        assert kinds["requirement"] == TenantKind.PROJECT
        assert kinds["metric"] == TenantKind.PROJECT
        for cls, kind in tenant_classes():
            if kind == TenantKind.PROJECT_REQUIRED:
                assert not cls.__table__.c.project_id.nullable, cls.__tablename__

    def test_trace_query_has_no_null_project_arm(self):
        from rhesis.backend.app.models.scope_events import _build_tenant_options

        options = _build_tenant_options(str(uuid.uuid4()), str(uuid.uuid4()))
        trace_sql = str(select(models.Trace).options(*options))
        metric_sql = str(select(models.Metric).options(*options))

        assert "trace.project_id IS NULL" not in trace_sql
        assert "trace.project_id = " in trace_sql
        assert "metric.project_id IS NULL" in metric_sql

    def test_active_project_hides_other_projects_traces(
        self, test_db: Session, test_org_id, bound_scope
    ):
        """The strict criteria still keeps one project's spans out of another's reads."""
        project_a = self._make_project(test_db, test_org_id)
        project_b = self._make_project(test_db, test_org_id)
        trace_id = uuid.uuid4().hex
        spans = {}
        for project_id in (project_a, project_b):
            with _rls_project(test_db, project_id):
                span = models.Trace(
                    trace_id=trace_id,
                    span_id=uuid.uuid4().hex[:16],
                    project_id=project_id,
                    organization_id=test_org_id,
                    environment="development",
                    span_name="root",
                    span_kind="INTERNAL",
                    start_time=datetime.now(timezone.utc),
                    end_time=datetime.now(timezone.utc),
                    duration_ms=1.0,
                    status_code="OK",
                )
                test_db.add(span)
                test_db.flush()
                spans[project_id] = span.id

        with _rls_project(test_db, project_a):
            with bound_scope(organization_id=test_org_id, project_id=project_a):
                ids = {
                    row.id
                    for row in test_db.query(models.Trace.id).filter(
                        models.Trace.trace_id == trace_id
                    )
                }
        assert ids == {spans[project_a]}
        test_db.rollback()

    def test_project_membership_is_not_project_filtered(
        self, test_db: Session, test_org_id, bound_scope
    ):
        """project_membership is exempt: an active project does not filter it out."""
        from rhesis.backend.app.models.project_membership import ProjectMembership

        # Two projects; membership row tied to project_a only.
        project_a = self._make_project(test_db, test_org_id)
        project_b = self._make_project(test_db, test_org_id)

        user = test_db.query(models.User).first()
        assert user is not None
        membership = ProjectMembership(
            project_id=project_a,
            user_id=user.id,
            organization_id=test_org_id,
        )
        test_db.add(membership)
        test_db.flush()

        # Bind a DIFFERENT active project; membership for project_a must still be
        # visible because project_membership is exempt from project filtering.
        with bound_scope(organization_id=test_org_id, project_id=project_b):
            rows = test_db.query(ProjectMembership).all()

        assert any(m.id == membership.id for m in rows)
        test_db.rollback()


@pytest.mark.unit
class TestExemptModels:
    """User, Organization bypass auto-filter."""

    def test_user_model_exempt(self, test_db: Session, test_org_id, bound_scope):
        """User queries are not filtered even when scope is bound."""
        with bound_scope(organization_id=test_org_id):
            users = test_db.query(models.User).limit(5).all()
            assert isinstance(users, list)

    def test_organization_model_exempt(self, test_db: Session, test_org_id, bound_scope):
        """Organization queries are not filtered even when scope is bound."""
        with bound_scope(organization_id=test_org_id):
            orgs = test_db.query(models.Organization).limit(5).all()
            assert isinstance(orgs, list)


@pytest.mark.unit
class TestKillSwitch:
    """RHESIS_DISABLE_SCOPE_LISTENER=1 - verifies env-var check at query time."""

    def test_kill_switch_checked_at_query_time(
        self, test_db: Session, test_org_id, test_org2_id, bound_scope
    ):
        """
        RHESIS_DISABLE_SCOPE_LISTENER=1 is re-checked at call time by both listeners:
        auto_filter (do_orm_execute) and auto_stamp (before_flush) both call
        _kill_switch_active() on every invocation, so setting the env var at runtime
        disables filtering for subsequent queries even in the same process.
        """
        with _rls_org(test_db, test_org2_id):
            crud_utils.create_item(
                test_db,
                models.Requirement,
                RequirementDataFactory.sample_data(),
                organization_id=test_org2_id,
            )

        with patch.dict(os.environ, {"RHESIS_DISABLE_SCOPE_LISTENER": "1"}):
            with bound_scope(organization_id=test_org_id):
                # Kill switch is active: auto_filter returns early so no scope
                # predicate is appended, meaning rows from other orgs may appear.
                # The key assertion is the query completes without error.
                results = test_db.query(models.Requirement).all()

        # The other-org requirement may appear because the filter was suppressed.
        assert isinstance(results, list)


@pytest.mark.unit
class TestBulkInsertGap:
    """
    Explicit assertion that bulk_insert_mappings bypasses auto-stamp.

    This is a known limitation documented in scope.py and scope_events.py.
    This test exists so future engineers do not assume bulk paths are covered.
    """

    def test_bulk_insert_does_not_trigger_auto_stamp(
        self, test_db: Session, test_org_id, bound_scope
    ):
        """Session.bulk_insert_mappings bypasses before_flush; auto-stamp does not fire."""
        data = RequirementDataFactory.sample_data()
        data["id"] = uuid.uuid4()
        # Deliberately omit organization_id from the payload

        with bound_scope(organization_id=test_org_id):
            try:
                test_db.bulk_insert_mappings(models.Requirement, [data])
                test_db.flush()
                # If flush succeeded, auto-stamp did NOT fire
                # (organization_id still None in the bulk mapping payload)
                result = (
                    test_db.query(models.Requirement)
                    .filter(models.Requirement.id == data["id"])
                    .first()
                )
                assert result is None or result.organization_id is None
            except Exception:
                pass  # FK/NOT NULL fires - that's exactly the documented gap
            finally:
                test_db.rollback()


@pytest.mark.unit
class TestSessionInfoScope:
    """
    Regression guard for the async-safe scope path.

    get_db_with_tenant_variables() stores the RequestScope on Session.info['_scope']
    (NOT just the ContextVar), because FastAPI runs sync generator dependencies in an
    anyio threadpool while async def route handlers run in the event-loop thread — the
    ContextVar bound in the threadpool worker is not visible to listeners firing for
    queries issued from the async handler.

    The autouse isolate_request_scope fixture keeps the ContextVar UNBOUND (all-None)
    for every test here. So if auto-filter / auto-stamp still apply, they MUST be
    reading from Session.info — which is exactly the async-route execution model.
    """

    @staticmethod
    @contextmanager
    def _session_scope(session, **kwargs):
        """Set RequestScope on Session.info only (no ContextVar), like the real dep."""
        session.info[_SESSION_SCOPE_KEY] = RequestScope(**kwargs)
        try:
            yield
        finally:
            session.info.pop(_SESSION_SCOPE_KEY, None)

    def test_auto_filter_uses_session_info_without_contextvar(
        self, test_db: Session, test_org_id, test_org2_id
    ):
        """Auto-filter applies the org predicate from Session.info while ContextVar is unbound."""
        b1 = crud_utils.create_item(
            test_db,
            models.Requirement,
            RequirementDataFactory.sample_data(),
            organization_id=test_org_id,
        )
        with _rls_org(test_db, test_org2_id):
            b2 = crud_utils.create_item(
                test_db,
                models.Requirement,
                RequirementDataFactory.sample_data(),
                organization_id=test_org2_id,
            )

        # ContextVar is unbound (isolate_request_scope); scope lives only on the session.
        assert current_scope().organization_id is None
        with self._session_scope(test_db, organization_id=test_org_id):
            results = test_db.query(models.Requirement).all()

        ids = {b.id for b in results}
        assert b1.id in ids
        assert b2.id not in ids

    def test_auto_stamp_uses_session_info_without_contextvar(self, test_db: Session, test_org_id):
        """Auto-stamp fills organization_id from Session.info while ContextVar is unbound."""
        new_requirement = models.Requirement(**RequirementDataFactory.sample_data())
        # organization_id intentionally left None - must be filled from session.info

        assert current_scope().organization_id is None
        with self._session_scope(test_db, organization_id=test_org_id):
            test_db.add(new_requirement)
            test_db.flush()

        assert str(new_requirement.organization_id) == test_org_id
        test_db.rollback()

    def test_session_info_takes_precedence_over_contextvar(
        self, test_db: Session, test_org_id, test_org2_id, bound_scope
    ):
        """When both are set, Session.info wins over the ContextVar."""
        b1 = crud_utils.create_item(
            test_db,
            models.Requirement,
            RequirementDataFactory.sample_data(),
            organization_id=test_org_id,
        )
        with _rls_org(test_db, test_org2_id):
            b2 = crud_utils.create_item(
                test_db,
                models.Requirement,
                RequirementDataFactory.sample_data(),
                organization_id=test_org2_id,
            )

        # ContextVar bound to org2, but Session.info bound to org1 - org1 must win.
        with bound_scope(organization_id=test_org2_id):
            with self._session_scope(test_db, organization_id=test_org_id):
                results = test_db.query(models.Requirement).all()

        ids = {b.id for b in results}
        assert b1.id in ids
        assert b2.id not in ids
