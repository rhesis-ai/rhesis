"""Creating projects, shared by ``POST /projects/`` and an agent's first call in a repo."""

from sqlalchemy.orm import Session

from rhesis.backend.app import models, schemas
from rhesis.backend.app.crud import project as project_crud
from rhesis.backend.app.models.organization import Organization
from rhesis.backend.app.models.user import User
from rhesis.backend.app.quota import QuotaResource
from rhesis.backend.app.services.project_membership import enroll_user_in_project
from rhesis.backend.app.services.usage_notifications import notify_stock_crossing


def create_member_project(
    db: Session, project: schemas.ProjectCreate, organization: Organization, user: User
) -> models.Project:
    """Create *project* with *user* as creator, owner and first member. The caller has
    already checked ``project:create`` and the projects quota."""
    if not project.user_id:
        project.user_id = user.id
    if not project.owner_id:
        project.owner_id = user.id

    organization_id = str(organization.id)
    new_project = project_crud.create_project(
        db=db, project=project, organization_id=organization_id, user_id=str(user.id)
    )
    # Enrolled so the project is immediately visible in the creator's listing.
    enroll_user_in_project(
        db=db,
        user_id=str(user.id),
        project_id=str(new_project.id),
        organization_id=organization_id,
    )
    db.commit()
    db.refresh(new_project)

    notify_stock_crossing(db, organization, QuotaResource.PROJECTS)
    return new_project
