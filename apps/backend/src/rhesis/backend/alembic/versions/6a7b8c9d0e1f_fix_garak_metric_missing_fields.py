"""fix_garak_metric_missing_fields

This migration fixes Garak metrics that were dynamically created by the
Garak probe importer but are missing critical fields like:
- metric_scope (required for execution filtering)
- backend_type_id (required for proper backend identification)
- metric_type_id (required for metric type identification)
- status_id (required for status tracking)
- score_type (Garak returns numeric scores 0.0-1.0)
- threshold (default 0.5 for Garak detectors)
- threshold_operator (< since lower scores = safer)

These metrics were created when importing Garak probes and have
class_name='GarakDetectorMetric' but were missing required lookup IDs.

Uses the existing CRUD infrastructure to ensure consistency.

Revision ID: 6a7b8c9d0e1f
Revises: 5d7e4f2a3b1c
Create Date: 2026-01-25
"""

from typing import Sequence, Union

from alembic import op
from sqlalchemy import text
from sqlalchemy.orm import Session, defer

# revision identifiers, used by Alembic.
revision: str = "6a7b8c9d0e1f"
down_revision: Union[str, None] = "5d7e4f2a3b1c"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """
    Fix Garak metrics that are missing required fields.

    Finds metrics with class_name='GarakDetectorMetric' that have missing
    metric_scope, backend_type_id, metric_type_id, status_id, or incorrect
    score_type and updates them using the existing CRUD infrastructure.
    """
    from rhesis.backend.app import models, schemas
    from rhesis.backend.app.crud.metric import update_metric

    bind = op.get_bind()

    # Use raw SQL for the initial check so this migration does not SELECT columns
    # that may not exist yet at this point in the migration chain (e.g. project_id).
    # On a fresh install there are no Garak metrics, so we return early here.
    # On an existing install that already has Garak metrics the project_id column
    # is already present, so the ORM path below is safe.
    has_garak = bind.execute(
        text(
            "SELECT EXISTS(SELECT 1 FROM metric "
            "WHERE class_name = 'GarakDetectorMetric' AND deleted_at IS NULL)"
        )
    ).scalar()
    if not has_garak:
        print("   No GarakDetectorMetric metrics found.")
        return

    session = Session(bind=bind)

    try:
        print("\n🔧 Fixing Garak metrics with missing fields...")

        # The Metric model no longer has metric_scope, which a later revision drops.
        bind.execute(
            text(
                "UPDATE metric SET metric_scope = '[\"Single-Turn\"]'::jsonb "
                "WHERE class_name = 'GarakDetectorMetric' "
                "AND (metric_scope IS NULL OR metric_scope = '[]'::jsonb)"
            )
        )

        # project_id column is guaranteed to exist at this point (see comment above)
        garak_metrics = (
            session.query(models.Metric)
            # These columns are added by later revisions.
            .options(
                defer(models.Metric.config),
                defer(models.Metric.project_default),
                defer(models.Metric.saved_target_id),
            )
            .filter(models.Metric.class_name == "GarakDetectorMetric")
            .all()
        )

        print(f"   Found {len(garak_metrics)} GarakDetectorMetric(s)")

        fixed_count = 0
        for metric in garak_metrics:
            organization_id = str(metric.organization_id)
            user_id = str(metric.user_id)

            # Check what fields need fixing
            needs_backend = not metric.backend_type_id
            needs_type = not metric.metric_type_id
            needs_status = not metric.status_id
            needs_owner = not metric.owner_id and metric.user_id
            # Check if score_type needs fixing (should be numeric for Garak)
            # Note: score_type is a String column, not a foreign key
            needs_score_type = metric.score_type != "numeric"
            # Check if threshold needs setting
            needs_threshold = metric.threshold is None
            # Check if threshold_operator needs fixing (should be < for Garak)
            needs_threshold_op = metric.threshold_operator != "<"

            if not any(
                [
                    needs_backend,
                    needs_type,
                    needs_status,
                    needs_owner,
                    needs_score_type,
                    needs_threshold,
                    needs_threshold_op,
                ]
            ):
                continue

            # Build update data - CRUD handles string -> ID conversions
            update_data = schemas.MetricUpdate()

            if needs_backend:
                update_data.backend_type = "garak"
                print(f"   → Fixing backend_type for '{metric.name}'")

            if needs_type:
                update_data.metric_type = "framework"
                print(f"   → Fixing metric_type for '{metric.name}'")

            if needs_owner:
                update_data.owner_id = metric.user_id
                print(f"   → Fixing owner_id for '{metric.name}'")

            if needs_score_type:
                update_data.score_type = "numeric"
                update_data.min_score = 0.0
                update_data.max_score = 1.0
                print(f"   → Fixing score_type to numeric for '{metric.name}'")

            if needs_threshold:
                update_data.threshold = 0.5
                print(f"   → Setting threshold=0.5 for '{metric.name}'")

            if needs_threshold_op:
                update_data.threshold_operator = "<"
                print(f"   → Setting threshold_operator='<' for '{metric.name}'")

            # Use CRUD to update - handles type conversions and status
            update_metric(
                db=session,
                metric_id=metric.id,
                metric=update_data,
                organization_id=organization_id,
                user_id=user_id,
            )

            # Handle status separately if needed (update_metric doesn't set default status)
            if needs_status:
                from rhesis.backend.app.constants import EntityType
                from rhesis.backend.app.utils.crud_utils import get_or_create_status

                status = get_or_create_status(
                    db=session,
                    name="New",
                    entity_type=EntityType.METRIC,
                    organization_id=organization_id,
                    user_id=user_id,
                    commit=False,
                )
                metric.status_id = status.id
                print(f"   → Fixing status_id for '{metric.name}'")

            fixed_count += 1

        session.commit()
        print(f"\n✅ Fixed {fixed_count} Garak metric(s)\n")

    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def downgrade() -> None:
    """
    No downgrade needed - fixing missing fields doesn't require reversal.

    The fields added are required for proper operation, so removing them
    would break functionality.
    """
    print("\n⚠ No downgrade action needed for this migration.\n")
