"""CRUD operations for projects and project membership.

Project reads enforce membership, not just organization scope -- ``get_project`` and
``get_projects`` return only projects the caller has a ``project_membership`` row for.
Org owners bypass the membership filter and see all projects in their organization.
Writes to membership route through ``services.organization`` so that a user's
``default_project`` is repaired alongside.
"""

import logging
import uuid
from typing import List, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from rhesis.backend.app import models, schemas
from rhesis.backend.app.auth.org_project_access import has_org_wide_project_access
from rhesis.backend.app.utils.crud_utils import (
    create_item,
    delete_item,
    get_item_detail,
    update_item,
)
from rhesis.backend.app.utils.query_utils import include

# Relationships serialized by schemas.ProjectDetail -- owner (tags load via the mixin cascade).
_PROJECT_RELATED_FIELDS = (include(models.Project.owner),)


logger = logging.getLogger(__name__)


def find_project(db: Session, project_id: str) -> Optional[models.Project]:
    """The project row, for background work already bound to the project's scope.

    No relationships loaded and no membership check (see :func:`get_project`).
    """
    return db.query(models.Project).filter(models.Project.id == project_id).first()


def list_project_attributes(db: Session, organization_id: str):
    """``(id, attributes)`` of every project in the organization, for org-wide sweeps.

    Filters on ``organization_id`` itself, so it holds under ``bypass_tenant_filter``.
    """
    return (
        db.query(models.Project.id, models.Project.attributes)
        .filter(models.Project.organization_id == str(organization_id))
        .all()
    )


def get_project(
    db: Session,
    project_id: uuid.UUID,
    organization_id: str | None = None,
    user_id: str | None = None,
) -> Optional[models.Project]:
    """Get project with relationships eagerly loaded.

    When *user_id* is supplied the caller must be an explicit member of the project
    (a row in ``project_membership``) or an organization owner.  Non-members receive
    ``None`` — the same result as "not found" — so the router's 404 reveals no
    information about whether the project exists.

    Pass *user_id=None* only for internal service-layer calls that already
    carry their own access-control context (e.g. background tasks).
    """
    from rhesis.backend.app.models.project_membership import ProjectMembership
    from rhesis.backend.app.scope import bypass_tenant_filter

    project = get_item_detail(
        db,
        models.Project,
        project_id,
        organization_id,
        user_id,
        related_fields=_PROJECT_RELATED_FIELDS,
    )
    if project is None or user_id is None:
        return project

    if organization_id and has_org_wide_project_access(db, user_id, organization_id):
        return project

    with bypass_tenant_filter():
        membership = (
            db.query(ProjectMembership).filter_by(project_id=project.id, user_id=user_id).first()
        )

    return project if membership is not None else None


def get_projects(
    db: Session,
    skip: int = 0,
    limit: int = 10,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    filter: str | None = None,
    organization_id: str | None = None,
    user_id: str | None = None,
) -> List[models.Project]:
    from rhesis.backend.app.scope import bypass_tenant_filter

    with bypass_tenant_filter():
        return (
            _visible_projects(db, organization_id, user_id)
            .with_related(include(models.Project.owner))
            .with_default_derived_field_loads()
            .with_odata_filter(filter)
            .with_pagination(skip, limit)
            .with_sorting(sort_by, sort_order)
            .all()
        )


def _visible_projects(db: Session, organization_id: str | None, user_id: str | None):
    """QueryBuilder over the projects *user_id* may see: members see their projects,
    org-wide roles see all. Run it inside ``bypass_tenant_filter()``."""
    from rhesis.backend.app.models.project_membership import ProjectMembership
    from rhesis.backend.app.utils.query_utils import QueryBuilder

    builder = (
        QueryBuilder(db, models.Project)
        .with_organization_filter(organization_id)
        .with_visibility_filter(user_id)
    )
    org_access = (
        user_id and organization_id and has_org_wide_project_access(db, user_id, organization_id)
    )
    if user_id and not org_access:
        exists_subquery = (
            db.query(ProjectMembership)
            .filter(
                ProjectMembership.project_id == models.Project.id,
                ProjectMembership.user_id == user_id,
                ProjectMembership.organization_id == organization_id,
            )
            .exists()
        )
        builder = builder.with_custom_filter(lambda q: q.filter(exists_subquery))
    return builder


def list_org_project_ids(
    db: Session, organization_id: str, *, include_deleted: bool = True
) -> List[uuid.UUID]:
    """Every project id in the org, ignoring membership; soft-deleted too by default.

    For org-wide bookkeeping (quota), not for showing projects to a user.
    """
    from rhesis.backend.app.database import without_soft_delete_filter
    from rhesis.backend.app.scope import bypass_tenant_filter

    with bypass_tenant_filter(), without_soft_delete_filter():
        query = db.query(models.Project.id).filter(
            models.Project.organization_id == uuid.UUID(str(organization_id))
        )
        if not include_deleted:
            query = query.filter(models.Project.deleted_at.is_(None))
        rows = query.all()
    return [row.id for row in rows]


def count_projects(
    db: Session,
    filter: str | None = None,
    organization_id: str | None = None,
    user_id: str | None = None,
) -> int:
    """Count projects visible to the given user (membership-filtered, org-wide roles see all)."""
    from rhesis.backend.app.scope import bypass_tenant_filter

    with bypass_tenant_filter():
        return _visible_projects(db, organization_id, user_id).with_odata_filter(filter).count()


def list_visible_project_example_flags(
    db: Session, organization_id: str, user_id: str
) -> List[tuple[uuid.UUID, bool]]:
    """``(id, is_example)`` for every live project the user can see."""
    from rhesis.backend.app.scope import bypass_tenant_filter

    with bypass_tenant_filter():
        projects = _visible_projects(db, organization_id, user_id).all()
    return [(project.id, project.is_example) for project in projects]


def project_is_example(db: Session, project_id: str) -> bool:
    """Whether the project is the example project seeded at onboarding."""
    return bool(
        db.query(models.Project.is_example).filter(models.Project.id == project_id).scalar()
    )


def create_project(
    db: Session,
    project: schemas.ProjectCreate,
    organization_id: str | None = None,
    user_id: str | None = None,
) -> models.Project:
    """Create project."""
    return create_item(db, models.Project, project, organization_id, user_id)


def find_projects_for_repo(
    db: Session, *, key: Optional[str], name: str
) -> tuple[List[models.Project], List[models.Project]]:
    """The org's live projects whose ``attributes.repo.key`` is *key*, and those named *name*
    (case-insensitive). Membership is checked by the caller, so a match it cannot open is
    reported rather than duplicated."""
    live = db.query(models.Project).filter(
        models.Project.deleted_at.is_(None), models.Project.is_active.is_(True)
    )
    by_key: List[models.Project] = []
    if key:
        by_key = (
            live.filter(models.Project.attributes["repo"]["key"].astext == key)
            .order_by(models.Project.created_at)
            .all()
        )
    by_name = (
        live.filter(func.lower(models.Project.name) == name.lower())
        .order_by(models.Project.created_at)
        .all()
    )
    return by_key, by_name


def set_project_repo(db: Session, project: models.Project, repo: dict) -> None:
    """Store the repository a project was matched to, so the next match is by key."""
    project.attributes = {**(project.attributes or {}), "repo": repo}
    db.flush()


def update_project(
    db: Session,
    project_id: uuid.UUID,
    project: schemas.ProjectUpdate,
    organization_id: str,
    user_id: str,
) -> Optional[models.Project]:
    return update_item(db, models.Project, project_id, project, organization_id, user_id)


def delete_project(
    db: Session, project_id: uuid.UUID, organization_id: str, user_id: str
) -> Optional[models.Project]:
    # Project soft-delete does not cascade to project_membership, so drop the
    # memberships and repair affected users' default_project first. Staged in the
    # same transaction; delete_item's commit persists both.
    from rhesis.backend.app.services.project_membership import unenroll_all_project_members

    unenroll_all_project_members(db, project_id, organization_id)
    deleted = delete_item(
        db, models.Project, project_id, organization_id=organization_id, user_id=user_id
    )
    # Unenrolling busts the members; org admins reach projects without a membership.
    # delete_item has committed by now, and raises on failure.
    if deleted is not None:
        _bust_organization_permissions(organization_id)
    return deleted


def _bust_organization_permissions(organization_id) -> None:
    try:
        from rhesis.backend.app.services.permission_cache import get_permission_cache

        get_permission_cache().bust_org(uuid.UUID(str(organization_id)))
    except Exception as exc:
        logger.warning("permission cache bust failed for org %s: %s", organization_id, exc)


# ProjectMembership CRUD


def get_project_members(
    db: Session, project_id: uuid.UUID, organization_id: str
) -> List[models.ProjectMembership]:
    """List all members of a project, with user info eagerly loaded."""
    from rhesis.backend.app.models.project_membership import ProjectMembership
    from rhesis.backend.app.models.user import User
    from rhesis.backend.app.scope import bypass_tenant_filter

    # Explicitly scoped by (project_id, organization_id); bypass the ambient project
    # filter so listing works regardless of which project is currently active.
    with bypass_tenant_filter():
        return (
            db.query(ProjectMembership)
            .join(User, ProjectMembership.user_id == User.id)
            .filter(
                ProjectMembership.project_id == project_id,
                ProjectMembership.organization_id == organization_id,
            )
            .options(joinedload(ProjectMembership.user))
            .all()
        )


def get_my_projects(db: Session, user_id: uuid.UUID, organization_id: str) -> List[models.Project]:
    """Return all ACTIVE, non-deleted projects visible to the given user.

    Regular members see only projects they have a ``project_membership`` row for.
    Org-wide roles (Owner, Admin, Auditor) see all active projects in their organization.
    """
    from rhesis.backend.app.models.project_membership import ProjectMembership
    from rhesis.backend.app.scope import bypass_tenant_filter
    from rhesis.backend.app.utils.derived_field_loads import derived_field_load_options

    with bypass_tenant_filter():
        query = db.query(models.Project).options(
            include(models.Project.owner), *derived_field_load_options(models.Project)
        )

        if not has_org_wide_project_access(db, user_id, organization_id):
            query = query.join(
                ProjectMembership, ProjectMembership.project_id == models.Project.id
            ).filter(
                ProjectMembership.user_id == user_id,
                ProjectMembership.organization_id == organization_id,
            )
        else:
            query = query.filter(models.Project.organization_id == organization_id)

        return query.filter(
            models.Project.deleted_at.is_(None),
            models.Project.is_active.is_(True),
        ).all()


def add_project_member(
    db: Session,
    project_id: uuid.UUID,
    user_id: uuid.UUID,
    organization_id: str,
    *,
    role_id: Optional[uuid.UUID] = None,
) -> models.ProjectMembership:
    """Add a user as a project member. No-op (returns existing) if already a member.

    Routes through the centralized enroll_user_in_project routine so that membership
    creation and default-project assignment stay consistent with onboarding.

    ``role_id`` is an optional FK placeholder for the EE role table (SP8).  Passes
    through to ``enroll_user_in_project``; community callers leave it ``None``.
    """
    from rhesis.backend.app.models.project_membership import ProjectMembership
    from rhesis.backend.app.scope import bypass_tenant_filter
    from rhesis.backend.app.services.project_membership import enroll_user_in_project

    with bypass_tenant_filter():
        existing = (
            db.query(ProjectMembership)
            .options(joinedload(ProjectMembership.user))
            .filter_by(project_id=project_id, user_id=user_id)
            .first()
        )
    if existing:
        return existing

    enroll_user_in_project(db, user_id, project_id, organization_id, role_id=role_id)
    db.commit()

    with bypass_tenant_filter():
        return (
            db.query(ProjectMembership)
            .options(joinedload(ProjectMembership.user))
            .filter_by(project_id=project_id, user_id=user_id)
            .first()
        )


def remove_project_member(
    db: Session,
    project_id: uuid.UUID,
    user_id: uuid.UUID,
    organization_id: str,
    *,
    requester_user_id: Optional[uuid.UUID] = None,
) -> bool:
    """Remove a user from a project. Returns True if removed, False if not found.

    Routes through the centralized unenroll_user_from_project routine so that the
    user's default_project is repaired if it pointed at the removed project.

    Raises:
        ProjectSelfRemovalError: if requester_user_id == user_id.
        ProjectOwnerRemovalError: if user_id is the project owner.
    """
    from rhesis.backend.app.services.project_membership import unenroll_user_from_project

    removed = unenroll_user_from_project(
        db, user_id, project_id, organization_id, requester_user_id=requester_user_id
    )
    if removed:
        db.commit()
    return removed
