import uuid

from fastapi import Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session

from rhesis.backend.app import models, schemas
from rhesis.backend.app.auth.user_utils import require_current_user_or_token
from rhesis.backend.app.crud import prompt_template as prompt_template_crud
from rhesis.backend.app.dependencies import (
    get_tenant_context,
    get_tenant_db_session,
)
from rhesis.backend.app.models.user import User
from rhesis.backend.app.routers.base import RhesisRouter
from rhesis.backend.app.utils.database_exceptions import handle_database_exceptions
from rhesis.backend.app.utils.decorators import with_count_header

router = RhesisRouter(
    prefix="/prompt_templates",
    tags=["prompt_templates"],
    responses={404: {"description": "Not found"}},
    dependencies=[Depends(require_current_user_or_token)],
    resource="prompt_template",
)


@handle_database_exceptions(
    entity_name="prompt_template",
    custom_unique_message="prompt_template.py with this name already exists",
)
@router.post("/", response_model=schemas.PromptTemplate)
def create_prompt_template(
    template: schemas.PromptTemplateCreate,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Create a new prompt template."""
    organization_id, user_id = tenant_context
    return prompt_template_crud.create_prompt_template(
        db=db, prompt_template=template, organization_id=organization_id, user_id=user_id
    )


@router.get("/", response_model=list[schemas.PromptTemplate])
@with_count_header(model=models.PromptTemplate)
def read_prompt_templates(
    response: Response,
    skip: int = 0,
    limit: int = 10,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    filter: str | None = Query(None, alias="$filter", description="OData filter expression"),
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Get all prompt templates with their related objects"""
    organization_id, user_id = tenant_context
    return prompt_template_crud.get_prompt_templates(
        db=db,
        skip=skip,
        limit=limit,
        sort_by=sort_by,
        sort_order=sort_order,
        filter=filter,
        organization_id=organization_id,
        user_id=user_id,
    )


@router.get("/{prompt_template_id}", response_model=schemas.PromptTemplate)
def read_prompt_template(
    prompt_template_id: uuid.UUID,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    organization_id, user_id = tenant_context
    db_template = prompt_template_crud.get_prompt_template(
        db, prompt_template_id=prompt_template_id, organization_id=organization_id, user_id=user_id
    )
    if db_template is None:
        raise HTTPException(status_code=404, detail="Prompt Template not found")
    return db_template


@router.delete("/{prompt_template_id}", response_model=schemas.PromptTemplate)
def delete_prompt_template(
    prompt_template_id: uuid.UUID,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    organization_id, user_id = tenant_context
    db_prompt_template = prompt_template_crud.delete_prompt_template(
        db, prompt_template_id=prompt_template_id, organization_id=organization_id, user_id=user_id
    )
    if db_prompt_template is None:
        raise HTTPException(status_code=404, detail="Prompt Template not found")
    return db_prompt_template


@router.put("/{prompt_template_id}", response_model=schemas.PromptTemplate)
def update_prompt_template(
    prompt_template_id: uuid.UUID,
    prompt_template: schemas.PromptTemplateUpdate,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    organization_id, user_id = tenant_context
    db_prompt_template = prompt_template_crud.update_prompt_template(
        db,
        prompt_template_id=prompt_template_id,
        prompt_template=prompt_template,
        organization_id=organization_id,
        user_id=user_id,
    )
    if db_prompt_template is None:
        raise HTTPException(status_code=404, detail="Prompt Template not found")
    return db_prompt_template
