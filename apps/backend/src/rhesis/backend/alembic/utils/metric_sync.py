"""
Reusable utility for syncing metrics from initial_data.json to existing organizations.

This module provides idempotent functions to ensure all organizations have the latest
metrics defined in initial_data.json. Perfect for use in migrations when adding new metrics.

Usage in migrations:
    from rhesis.backend.alembic.utils.metric_sync import sync_metrics_to_organizations

    def upgrade() -> None:
        bind = op.get_bind()
        session = Session(bind=bind)
        sync_metrics_to_organizations(session)
        session.commit()
        session.close()
"""

import functools
import json
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Set, Tuple

import sqlalchemy as sa
from sqlalchemy import inspect as sa_inspect
from sqlalchemy import select, text
from sqlalchemy.orm import Session, load_only

from rhesis.backend.app import models
from rhesis.backend.app.constants import EntityType
from rhesis.backend.app.utils.crud_utils import (
    get_or_create_status,
    get_or_create_type_lookup,
)


@functools.lru_cache(maxsize=1)
def _load_initial_data() -> Dict[str, Any]:
    """Load the full initial_data.json payload.

    Cached because a single migration run can call this (indirectly, via
    ``load_metrics_from_initial_data`` / ``load_requirements_from_initial_data``)
    several times, and the file is not small.
    """
    # Get the path to initial_data.json relative to this file
    current_dir = Path(__file__).parent
    initial_data_path = current_dir.parent.parent / "app" / "services" / "initial_data.json"

    with open(initial_data_path, "r") as f:
        return json.load(f)


def _list_organizations_with_owner(
    session: Session, verbose: bool = False
) -> List[Tuple[str, str]]:
    """
    List active organizations paired with an effective owner user id.

    Uses raw SQL rather than the ORM so migrations that run before newer
    Organization columns (e.g. sso_config, slug) exist do not fail with
    UndefinedColumn on ORM loads. Falls back to ``user_id`` when ``owner_id``
    is unset, and skips organizations that have neither.

    Args:
        session: SQLAlchemy database session (or Connection)
        verbose: If True, print a warning for each organization skipped for
            lacking both owner_id and user_id.

    Returns:
        List of (organization_id, user_id) string tuples, one per organization
        with a resolvable owner. Organizations without either are omitted.
    """
    org_rows = session.execute(
        text("SELECT id, owner_id, user_id FROM organization WHERE deleted_at IS NULL")
    ).fetchall()

    organizations = []
    for org_id, owner_id, user_id_raw in org_rows:
        # Use owner_id or fall back to user_id
        user_id = owner_id or user_id_raw

        # Skip if no valid user_id
        if not user_id:
            if verbose:
                print(f"  ⚠ Skipping org {org_id}: No owner or user")
            continue

        organizations.append((str(org_id), str(user_id)))

    return organizations


def load_metrics_from_initial_data() -> List[Dict[str, Any]]:
    """
    Load metrics from initial_data.json file.

    Returns:
        List of metric definitions from initial_data.json
    """
    return _load_initial_data().get("metric", [])


def load_requirements_from_initial_data() -> List[Dict[str, Any]]:
    """
    Load requirements from initial_data.json file.

    Checks the "requirement" key first, falling back to "behavior" — the
    top-level key in initial_data.json itself is renamed in a later PR, and
    this must keep working against either.

    Returns:
        List of requirement definitions from initial_data.json
    """
    data = _load_initial_data()
    return data.get("requirement") or data.get("behavior", [])


def _cached_type_lookup(
    session: Session,
    cache: Dict[tuple, Any],
    organization_id: str,
    user_id: str,
    type_name: str,
    type_value: str,
) -> Any:
    """get_or_create_type_lookup, memoised per organization.

    Module-level and explicitly parameterised rather than a closure over the
    per-org loop variables, which would capture them by reference (B023).
    """
    key = (type_name, type_value)
    if key not in cache:
        cache[key] = get_or_create_type_lookup(
            db=session,
            type_name=type_name,
            type_value=type_value,
            organization_id=organization_id,
            user_id=user_id,
            commit=False,
        )
    return cache[key]


def _cached_status(
    session: Session,
    cache: Dict[str, Any],
    organization_id: str,
    user_id: str,
    name: str,
) -> Any:
    """get_or_create_status for metrics, memoised per organization."""
    if name not in cache:
        cache[name] = get_or_create_status(
            db=session,
            name=name,
            entity_type=EntityType.METRIC,
            organization_id=organization_id,
            user_id=user_id,
            commit=False,
        )
    return cache[name]


def _add_metric(
    session: Session,
    metric_item: Dict[str, Any],
    ids: Dict[str, Any],
    columns: Set[str],
) -> Any:
    """Add one metric row from its definition and the ids it links to.

    Added directly rather than through get_or_create_entity: the caller has already ruled
    out an existing row by name, and that lookup selects every column of the current
    model, including ones later revisions add. ``columns`` are the metric table's columns
    at the revision being run.
    """
    metric_data = {
        "name": metric_item["name"],
        "description": metric_item["description"],
        "evaluation_prompt": metric_item["evaluation_prompt"],
        "evaluation_steps": metric_item.get("evaluation_steps"),
        "reasoning": metric_item.get("reasoning"),
        "score_type": metric_item["score_type"],
        "min_score": metric_item.get("min_score"),
        "max_score": metric_item.get("max_score"),
        "threshold": metric_item.get("threshold"),
        "explanation": metric_item.get("explanation"),
        "ground_truth_required": metric_item.get("ground_truth_required", False),
        "context_required": metric_item.get("context_required", False),
        "class_name": metric_item.get("class_name"),
        "evaluation_examples": metric_item.get("evaluation_examples"),
        "threshold_operator": metric_item.get("threshold_operator", ">="),
        "reference_score": metric_item.get("reference_score"),
        "categories": metric_item.get("categories"),
        "passing_categories": metric_item.get("passing_categories"),
        **ids,
    }
    # Revisions from before metric.config existed sync too.
    if metric_item.get("config") and "config" in columns:
        metric_data["config"] = metric_item["config"]
    model_columns = {column.name for column in models.Metric.__table__.columns}
    if "metric_scope" not in columns and model_columns <= columns:
        metric = models.Metric(**metric_data)
        session.add(metric)
        session.flush()
        return metric

    # At an older revision the ORM would name columns the table doesn't have yet (it
    # writes NULL to every nullable one), or miss metric_scope, which the model no longer
    # has. So the row is inserted into the table as it is at that revision.
    metric_data["metric_scope"] = metric_item.get("metric_scope") or _scope_of(metric_item)
    metric_data["nano_id"] = models.Metric.nano_id.default.arg(None)
    table = sa.Table("metric", sa.MetaData(), autoload_with=session.connection())
    inserted = session.execute(
        table.insert().values(**{k: v for k, v in metric_data.items() if k in columns})
    )
    metric_id = inserted.inserted_primary_key[0]
    return SimpleNamespace(id=metric_id)


def _scope_of(metric_item: Dict[str, Any]) -> List[str]:
    """The scope a definition with a target had before targets replaced scopes."""
    target = (metric_item.get("config") or {}).get("target") or {}
    return ["Multi-Turn"] if target.get("on") == "conversation" else ["Single-Turn"]


def sync_metrics_to_organizations(
    session: Session,
    metric_names: List[str] | None = None,
    metric_definitions: List[Dict[str, Any]] | None = None,
    verbose: bool = True,
    commit: bool = False,
    commit_per_org: bool = False,
) -> Dict[str, int]:
    """
    Sync metrics to all existing organizations.

    By default loads metric definitions from initial_data.json. Pass
    ``metric_definitions`` to supply definitions from another source (e.g. the
    SDK registry) when metrics are no longer present in initial_data.json.

    This function is fully idempotent - it will only create metrics that don't
    already exist in each organization. It's safe to run multiple times.

    Args:
        session: SQLAlchemy database session
        metric_names: Optional list of metric names to sync. If None, syncs all metrics.
            Only applies when metric_definitions is not provided.
        metric_definitions: Optional list of metric definition dicts to use instead of
            loading from initial_data.json. When provided, metric_names is ignored.
        verbose: If True, print progress messages
        commit: If True, commit the session after syncing. If False, caller is responsible.
        commit_per_org: If True, commit after each organization and expunge the session.
            Off by default so frozen migrations keep their single-transaction behaviour.
            Turn it on for large deployments: the work is idempotent, so a run killed
            part-way resumes instead of restarting from zero, and the identity map stays
            flat instead of growing across every organization.

    Returns:
        Dictionary with stats: {
            'total_created': int,
            'total_skipped': int,
            'total_errors': int,
            'organizations_processed': int
        }
    """
    stats = {
        "total_created": 0,
        "total_skipped": 0,
        "total_errors": 0,
        "organizations_processed": 0,
    }

    try:
        if metric_definitions is not None:
            # Use caller-supplied definitions (e.g. from SDK registry)
            all_metrics = metric_definitions
            if verbose:
                print(f"\n📖 Using {len(all_metrics)} caller-supplied metric definition(s)...")
        else:
            # Load metrics from initial_data.json (default source of truth)
            if verbose:
                print("\n📖 Loading metrics from initial_data.json...")

            all_metrics = load_metrics_from_initial_data()

            # Filter to specific metrics if requested
            if metric_names is not None:
                metric_names_set = set(metric_names)
                all_metrics = [m for m in all_metrics if m["name"] in metric_names_set]
                if verbose:
                    print(f"   Filtered to {len(all_metrics)} metrics by name")

        if verbose:
            print(f"   Found {len(all_metrics)} metric definitions")

        org_rows = _list_organizations_with_owner(session, verbose=verbose)
        columns = {
            column["name"] for column in sa_inspect(session.connection()).get_columns("metric")
        }

        if verbose:
            print(f"   Found {len(org_rows)} organization(s)\n")

        for organization_id, user_id in org_rows:
            org_id = uuid.UUID(organization_id)

            # Get existing metrics for this organization
            # Names only: frozen migrations call this before later revisions add columns.
            existing_metric_names = {
                name
                for (name,) in session.query(models.Metric.name).filter(
                    models.Metric.organization_id == org_id
                )
            }

            # Preloaded once per org, replacing per-metric lookups inside the loop
            # below. At ~20 metrics per org this is the difference between ~170
            # statements per org and ~5, which matters once an install has hundreds
            # of orgs (the v0.13.0 OWASP resync hit ~291).
            from rhesis.backend.app.models.metric import requirement_metric_association

            # Columns only: this runs inside old migrations, before later requirement
            # columns exist, so loading whole Requirement rows would fail there.
            requirements_by_name = {
                r.name: r
                for r in session.query(models.Requirement.id, models.Requirement.name)
                .filter(models.Requirement.organization_id == org_id)
                .all()
            }
            existing_assoc_pairs = {
                (row.requirement_id, row.metric_id)
                for row in session.execute(
                    # Two columns only, for the same reason as above.
                    select(
                        requirement_metric_association.c.requirement_id,
                        requirement_metric_association.c.metric_id,
                    ).where(requirement_metric_association.c.organization_id == org_id)
                )
            }
            # get_or_create_* returns the same row for the same args within an org,
            # so memoising avoids re-querying it once per metric.
            type_lookup_cache: Dict[tuple, Any] = {}
            status_cache: Dict[str, Any] = {}
            cached_type_lookup = functools.partial(
                _cached_type_lookup, session, type_lookup_cache, organization_id, user_id
            )
            cached_status = functools.partial(
                _cached_status, session, status_cache, organization_id, user_id
            )

            org_created = 0
            org_skipped = 0
            org_errors = 0

            for metric_item in all_metrics:
                metric_name = metric_item["name"]

                # Skip if metric already exists (idempotent)
                if metric_name in existing_metric_names:
                    org_skipped += 1
                    continue

                try:
                    # Get or create the metric type
                    metric_type = cached_type_lookup("MetricType", metric_item["metric_type"])

                    # Get or create the backend type
                    backend_type = cached_type_lookup("BackendType", metric_item["backend_type"])

                    # Get or create the status
                    status = cached_status(metric_item["status"])

                    metric = _add_metric(
                        session,
                        metric_item,
                        {
                            "metric_type_id": metric_type.id,
                            "backend_type_id": backend_type.id,
                            "status_id": status.id,
                            "organization_id": org_id,
                            "user_id": uuid.UUID(user_id),
                            "owner_id": uuid.UUID(user_id),
                        },
                        columns,
                    )

                    # Process requirement associations. Literal keys, not app.constants'
                    # REQUIREMENT_LIST_KEY: this module is imported by frozen migrations
                    # (e.g. c2d3e4f5a6b7) that hardcode "behaviors" in their own
                    # metric_definitions and can never be edited, so a rename of that
                    # constant's value must not change what this lookup reads. Checked
                    # in rename-then-frozen order so a post-rename initial_data.json
                    # (using the new key) still matches.
                    requirement_names = metric_item.get("requirements") or metric_item.get(
                        "behaviors", []
                    )
                    for requirement_name in requirement_names:
                        requirement = requirements_by_name.get(requirement_name)
                        if requirement:
                            # Create association with explicit organization_id and user_id
                            if (requirement.id, metric.id) not in existing_assoc_pairs:
                                session.execute(
                                    requirement_metric_association.insert().values(
                                        requirement_id=requirement.id,
                                        metric_id=metric.id,
                                        organization_id=uuid.UUID(organization_id),
                                        user_id=uuid.UUID(user_id),
                                    )
                                )
                                existing_assoc_pairs.add((requirement.id, metric.id))

                    org_created += 1

                except Exception as e:
                    if verbose:
                        print(
                            f"  ✗ Error creating metric '{metric_name}' "
                            f"for org {organization_id}: {e}"
                        )
                    org_errors += 1
                    continue

            stats["total_created"] += org_created
            stats["total_skipped"] += org_skipped
            stats["total_errors"] += org_errors
            stats["organizations_processed"] += 1

            if commit_per_org:
                session.commit()
                # Without this the identity map keeps every org's rows, so each
                # autoflush scans an ever-growing set and later orgs run slower
                # than earlier ones.
                session.expunge_all()

            if verbose and org_created > 0:
                print(f"  ✓ Org {organization_id}: created {org_created}, skipped {org_skipped}")

        if commit:
            session.commit()

        if verbose:
            print("\n✅ Metric sync complete!")
            print(f"   Created: {stats['total_created']} metrics")
            print(f"   Skipped (already exist): {stats['total_skipped']} metrics")
            if stats["total_errors"] > 0:
                print(f"   Errors: {stats['total_errors']} metrics")
            print()

    except Exception as e:
        if verbose:
            print(f"\n❌ Metric sync failed: {e}\n")
        raise

    return stats


def remove_metrics_from_organizations(
    session: Session,
    metric_names: List[str],
    verbose: bool = True,
    commit: bool = False,
    class_names: Optional[List[str]] = None,
) -> int:
    """
    Remove specific metrics from all organizations.

    Useful for downgrade migrations.

    Args:
        session: SQLAlchemy database session
        metric_names: List of metric names to remove
        verbose: If True, print progress messages
        commit: If True, commit the session after removal. If False, caller is responsible.
        class_names: When given, only metrics of these classes go, so an organization's own
            metric that shares a seeded name is kept.

    Returns:
        Number of metrics deleted
    """
    try:
        if verbose:
            print(f"\n🗑 Removing metrics: {', '.join(metric_names)}...")

        # Find metrics to delete
        query = (
            session.query(models.Metric)
            .options(load_only(models.Metric.id))
            .filter(models.Metric.name.in_(metric_names))
        )
        if class_names is not None:
            query = query.filter(models.Metric.class_name.in_(class_names))
        metrics_to_delete = query.all()

        deleted_count = len(metrics_to_delete)

        # Delete each metric individually
        for metric in metrics_to_delete:
            session.delete(metric)

        if commit:
            session.commit()

        if verbose:
            print(f"   Removed {deleted_count} metric(s)\n")

        return deleted_count

    except Exception as e:
        if verbose:
            print(f"\n❌ Metric removal failed: {e}\n")
        raise


def _insert_requirement(
    session: Session, item: Dict[str, Any], organization_id: str, user_id: str
) -> None:
    """Insert one requirement naming only the columns it sets.

    Old migrations call this before later requirement columns exist, so it can't go
    through the ORM, whose inserts and lookups use the model's current columns.
    """
    values = {
        "id": uuid.uuid4(),
        "name": item["name"],
        "description": item.get("description"),
        "organization_id": uuid.UUID(organization_id),
        "user_id": uuid.UUID(user_id),
    }
    if item.get("status"):
        values["status_id"] = get_or_create_status(
            db=session,
            name=item["status"],
            entity_type=EntityType.GENERAL,
            organization_id=organization_id,
            user_id=user_id,
            commit=False,
        ).id
    session.execute(models.Requirement.__table__.insert().values(**values))


def sync_requirements_to_organizations(
    session: Session,
    requirement_names: List[str] | None = None,
    verbose: bool = True,
    commit: bool = False,
    commit_per_org: bool = False,
) -> Dict[str, int]:
    """
    Sync requirements to all existing organizations.

    Loads requirement definitions from initial_data.json.

    This function is fully idempotent - it will only create requirements that don't
    already exist in each organization (matched by name via
    ``get_or_create_requirement``). It's safe to run multiple times.

    Args:
        session: SQLAlchemy database session
        requirement_names: Optional list of requirement names to sync. If None, syncs all
            requirements.
        verbose: If True, print progress messages
        commit: If True, commit the session after syncing. If False, caller is responsible.

    Returns:
        Dictionary with stats: {
            'total_created': int,
            'total_skipped': int,
            'total_errors': int,
            'organizations_processed': int
        }
    """
    stats = {
        "total_created": 0,
        "total_skipped": 0,
        "total_errors": 0,
        "organizations_processed": 0,
    }

    try:
        if verbose:
            print("\n📖 Loading requirements from initial_data.json...")

        all_requirements = load_requirements_from_initial_data()

        if requirement_names is not None:
            requirement_names_set = set(requirement_names)
            all_requirements = [r for r in all_requirements if r["name"] in requirement_names_set]
            if verbose:
                print(f"   Filtered to {len(all_requirements)} requirements by name")

        if verbose:
            print(f"   Found {len(all_requirements)} requirement definitions")

        org_rows = _list_organizations_with_owner(session, verbose=verbose)

        if verbose:
            print(f"   Found {len(org_rows)} organization(s)\n")

        for organization_id, user_id in org_rows:
            org_id = uuid.UUID(organization_id)

            existing_requirement_names = {
                name
                for (name,) in session.query(models.Requirement.name).filter(
                    models.Requirement.organization_id == org_id
                )
            }

            org_created = 0
            org_skipped = 0
            org_errors = 0

            for requirement_item in all_requirements:
                requirement_name = requirement_item["name"]

                # Skip if requirement already exists (idempotent)
                if requirement_name in existing_requirement_names:
                    org_skipped += 1
                    continue

                try:
                    _insert_requirement(session, requirement_item, organization_id, user_id)
                    org_created += 1

                except Exception as e:
                    if verbose:
                        print(
                            f"  ✗ Error creating requirement '{requirement_name}' "
                            f"for org {organization_id}: {e}"
                        )
                    org_errors += 1
                    continue

            stats["total_created"] += org_created
            stats["total_skipped"] += org_skipped
            stats["total_errors"] += org_errors
            stats["organizations_processed"] += 1

            if commit_per_org:
                session.commit()
                session.expunge_all()

            if verbose and org_created > 0:
                print(f"  ✓ Org {organization_id}: created {org_created}, skipped {org_skipped}")

        if commit:
            session.commit()

        if verbose:
            print("\n✅ Requirement sync complete!")
            print(f"   Created: {stats['total_created']} requirements")
            print(f"   Skipped (already exist): {stats['total_skipped']} requirements")
            if stats["total_errors"] > 0:
                print(f"   Errors: {stats['total_errors']} requirements")
            print()

    except Exception as e:
        if verbose:
            print(f"\n❌ Requirement sync failed: {e}\n")
        raise

    return stats


def remove_requirements_from_organizations(
    session: Session, requirement_names: List[str], verbose: bool = True, commit: bool = False
) -> int:
    """
    Remove specific requirements from all organizations.

    Useful for downgrade migrations. Callers should generally remove any metrics
    associated with these requirements first (e.g. via ``remove_metrics_from_organizations``)
    since deleting a requirement does not cascade to metrics, and requirements still
    referenced by prompts/tests will fail to delete due to foreign key constraints.

    Args:
        session: SQLAlchemy database session
        requirement_names: List of requirement names to remove
        verbose: If True, print progress messages
        commit: If True, commit the session after removal. If False, caller is responsible.

    Returns:
        Number of requirements deleted
    """
    try:
        if verbose:
            print(f"\n🗑 Removing requirements: {', '.join(requirement_names)}...")

        # Find requirements to delete
        requirements_to_delete = (
            session.query(models.Requirement)
            # Only ids: old downgrades run this after later columns are dropped.
            .options(load_only(models.Requirement.id))
            .filter(models.Requirement.name.in_(requirement_names))
            .all()
        )

        deleted_count = len(requirements_to_delete)

        # Delete each requirement individually
        for requirement in requirements_to_delete:
            session.delete(requirement)

        if commit:
            session.commit()

        if verbose:
            print(f"   Removed {deleted_count} requirement(s)\n")

        return deleted_count

    except Exception as e:
        if verbose:
            print(f"\n❌ Requirement removal failed: {e}\n")
        raise


# Frozen migration 38ed899b9f41 imports these three names directly from this
# module -- and calls the two below with the old `behavior_names=` keyword,
# so a plain `= sync_requirements_to_organizations` alias isn't enough; the
# wrapper has to keep accepting that keyword.
load_behaviors_from_initial_data = load_requirements_from_initial_data


def sync_behaviors_to_organizations(
    session: Session,
    behavior_names: List[str] | None = None,
    verbose: bool = True,
    commit: bool = False,
) -> Dict[str, int]:
    return sync_requirements_to_organizations(
        session=session, requirement_names=behavior_names, verbose=verbose, commit=commit
    )


def remove_behaviors_from_organizations(
    session: Session, behavior_names: List[str], verbose: bool = True, commit: bool = False
) -> int:
    return remove_requirements_from_organizations(
        session=session, requirement_names=behavior_names, verbose=verbose, commit=commit
    )
