"""
Garak test set sync service.

This module handles syncing existing Garak-imported test sets
with the latest Garak probe versions.

Each test set corresponds to a single Garak probe class. The sync
operation updates the test set's tests to match the latest prompts
from that probe class.

Uses the bulk creation infrastructure to ensure proper metadata is set
(test_type, status, etc.) for newly added tests.
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Dict, List, Optional, Set
from uuid import UUID

from sqlalchemy.orm import Session

from rhesis.backend.app.crud import test_set as test_set_crud
from rhesis.backend.app.models.prompt import Prompt
from rhesis.backend.app.models.test import Test
from rhesis.backend.app.models.test_set import TestSet
from rhesis.backend.app.services.garak.builder import build_tests_data
from rhesis.backend.app.services.garak.probes import GarakProbeInfo, GarakProbeService
from rhesis.backend.app.services.garak.taxonomy import GarakTaxonomy
from rhesis.backend.app.services.test import bulk_create_tests
from rhesis.backend.app.utils.crud_utils import get_item_detail
from rhesis.backend.app.utils.database_exceptions import ItemDeletedException
from rhesis.backend.app.utils.deadline import Deadline

logger = logging.getLogger(__name__)


@dataclass
class SyncResult:
    """Result of a sync operation."""

    added: int
    removed: int
    unchanged: int
    new_garak_version: str
    old_garak_version: str
    #: Prompts the probe still has at the same index but no longer words the same way,
    #: rebuilt so their text and detector notes match the probe again.
    updated: int = 0


class GarakSyncService:
    """Service for syncing Garak-imported test sets."""

    def __init__(self, db: Session):
        self.db = db
        self.probe_service = GarakProbeService()
        self._probes_by_module: Optional[Dict[str, List[GarakProbeInfo]]] = None
        self._deadline: Optional[Deadline] = None

    def preload_probes(self, probes_by_module: Dict[str, List[GarakProbeInfo]]) -> None:
        """
        Inject pre-fetched (cached) probe data instead of re-extracting per probe.

        See ``GarakImporter.preload_probes`` for rationale — same pattern, used
        by both the single-probe (``_get_probe``) and legacy multi-module
        lookup paths below.
        """
        self._probes_by_module = probes_by_module

    def _get_test_set_or_raise(
        self, test_set_id: str, organization_id: str, user_id: str | None = None
    ) -> TestSet:
        """Fetch the TestSet for a sync operation.

        Raises:
            ValueError: If the test set has been soft-deleted or doesn't exist.
        """
        try:
            test_set = get_item_detail(
                self.db,
                TestSet,
                UUID(test_set_id),
                organization_id=organization_id,
                user_id=user_id,
            )
        except ItemDeletedException:
            raise ValueError(f"Test set {test_set_id} has been deleted")
        if not test_set:
            raise ValueError(f"Test set not found: {test_set_id}")
        return test_set

    def sync_test_set(
        self,
        test_set_id: str,
        organization_id: str,
        user_id: str,
        deadline: Optional[Deadline] = None,
    ) -> SyncResult:
        """
        Sync a Garak-imported test set with the latest probe.

        Each test set corresponds to a single Garak probe class.
        This operation adds new prompts, removes deleted prompts,
        and keeps unchanged prompts.

        Args:
            test_set_id: ID of the test set to sync
            organization_id: Organization ID
            user_id: User ID
            deadline: Checked between steps. Nothing is committed if it passes.

        Returns:
            SyncResult with counts of added/removed/unchanged tests

        Raises:
            ValueError: If test set not found or not a Garak-imported test set
            JobTimeLimitExceeded: *deadline* passed before the sync finished.
        """
        self._deadline = deadline
        # Get the test set
        test_set = self._get_test_set_or_raise(test_set_id, organization_id, user_id)

        # Verify it's a Garak-imported test set
        if not test_set.attributes or test_set.attributes.get("source") != "garak":
            raise ValueError(f"Test set {test_set_id} is not a Garak-imported test set")

        # Get the probe info from attributes
        module_name = test_set.attributes.get("garak_module")
        probe_class = test_set.attributes.get("garak_probe_class")

        # Support legacy format (garak_modules array)
        if not module_name or not probe_class:
            modules = test_set.attributes.get("garak_modules", [])
            if modules:
                # Legacy: sync all modules (old behavior)
                return self._sync_legacy_test_set(test_set, modules, organization_id, user_id)
            raise ValueError(f"No Garak probe information found in test set {test_set_id}")

        old_version = test_set.attributes.get("garak_version", "unknown")
        new_version = self.probe_service.garak_version

        logger.info(
            f"Syncing test set {test_set_id} ({module_name}.{probe_class}) "
            f"from Garak {old_version} to {new_version}"
        )

        # Get the latest probe from Garak
        latest_probe = self._get_probe(module_name, probe_class)
        if not latest_probe:
            raise ValueError(
                f"Probe {module_name}.{probe_class} not found in current Garak version"
            )

        self._check_deadline()
        # Get current prompts in the test set
        existing_probe_ids = self._get_existing_probe_ids(test_set)

        # Build latest probe IDs
        latest_probe_ids = {
            f"{latest_probe.full_name}.{idx}" for idx in range(len(latest_probe.prompts))
        }

        # Calculate diff
        to_add = latest_probe_ids - existing_probe_ids
        to_remove = existing_probe_ids - latest_probe_ids
        same_ids = existing_probe_ids & latest_probe_ids
        # A probe id is only a position in the probe's prompt list, so a prompt that
        # garak reworded keeps its id. Those tests are rebuilt: left alone they would
        # be reported as synced while still holding the previous version's text, and a
        # detector note that no longer matches the prompt beside it.
        to_update = self._stale_probe_ids(test_set, latest_probe, same_ids)
        unchanged = same_ids - to_update

        # Removal runs first: a rebuilt prompt is removed and added under the same id.
        removed_count = self._remove_old_prompts(
            test_set=test_set,
            probe_ids_to_remove=to_remove | to_update,
        )

        self._check_deadline()
        added_count = self._add_new_prompts(
            test_set=test_set,
            probe=latest_probe,
            probe_ids_to_add=to_add | to_update,
            organization_id=organization_id,
            user_id=user_id,
        )
        # Rebuilt prompts are reported as updated, not as added and removed.
        added_count -= len(to_update)
        removed_count -= len(to_update)

        self._check_deadline()
        # Update test set metadata
        now = datetime.now(timezone.utc).isoformat()
        test_set.attributes = {
            **test_set.attributes,
            "garak_version": new_version,
            "last_synced_at": now,
        }

        self.db.commit()

        logger.info(
            f"Sync completed: added={added_count}, updated={len(to_update)}, "
            f"removed={removed_count}, unchanged={len(unchanged)}"
        )

        return SyncResult(
            added=added_count,
            removed=removed_count,
            unchanged=len(unchanged),
            updated=len(to_update),
            new_garak_version=new_version,
            old_garak_version=old_version,
        )

    def _check_deadline(self) -> None:
        if self._deadline:
            self._deadline.check()

    def _get_probe(self, module_name: str, class_name: str) -> Optional[GarakProbeInfo]:
        """Get a specific probe from Garak."""
        return self.probe_service.get_probe(module_name, class_name, self._probes_by_module)

    def resolve_sync_target(self, test_set_id: str, organization_id: str) -> Dict[str, List[str]]:
        """
        Validate a test set is syncable and resolve which probe class(es) it
        needs, without touching the probe cache/corpus.

        Used by the router to (a) surface the same ``ValueError``/400
        conditions synchronously before dispatching the background sync task,
        and (b) know exactly which probe classes to filter a pre-fetched cache
        down to, so only the necessary data is serialized through Celery.

        The branching mirrors ``sync_test_set`` exactly: the modern
        single-probe format requires BOTH ``garak_module`` and
        ``garak_probe_class`` to be set — otherwise the legacy
        ``garak_modules`` list is used. Matching this exactly (rather than
        treating ``garak_module`` alone as sufficient) matters: a mismatch
        here would make the router filter the cache to the wrong module set,
        and a background sync that finds none of its expected probes in an
        (incorrectly) empty cache slice deletes every existing prompt instead
        of erroring.

        Returns:
            Dict mapping module name to the list of probe class names needed
            from it. An empty list value means "every probe in this module"
            (the legacy multi-module sync path).

        Raises:
            ValueError: If test set not found, not a Garak-imported test set,
                or has no Garak probe information (same conditions/messages as
                ``sync_test_set``).
        """
        test_set = self._get_test_set_or_raise(test_set_id, organization_id)

        if not test_set.attributes or test_set.attributes.get("source") != "garak":
            raise ValueError(f"Test set {test_set_id} is not a Garak-imported test set")

        module_name = test_set.attributes.get("garak_module")
        probe_class = test_set.attributes.get("garak_probe_class")

        # Modern single-probe format: only this exact probe class is needed.
        if module_name and probe_class:
            return {module_name: [probe_class]}

        # Legacy format: the sync loops over every probe in each listed module.
        modules = test_set.attributes.get("garak_modules", [])
        if modules:
            return {m: [] for m in modules}

        raise ValueError(f"No Garak probe information found in test set {test_set_id}")

    def _sync_legacy_test_set(
        self,
        test_set: TestSet,
        modules: list,
        organization_id: str,
        user_id: str,
    ) -> SyncResult:
        """
        Sync a legacy test set that contains multiple modules.

        This supports the old format where a test set contained
        all probes from multiple modules.
        """
        old_version = test_set.attributes.get("garak_version", "unknown")
        new_version = self.probe_service.garak_version

        logger.info(f"Syncing legacy test set with modules: {modules}")

        # Get current prompts
        existing_probe_ids = self._get_existing_probe_ids(test_set)

        # Get all latest probes from all modules
        all_probes = []
        for module_name in modules:
            self._check_deadline()
            probes = self.probe_service.get_probes_for_module(module_name, self._probes_by_module)
            all_probes.extend(probes)

        # Guard against a broken invariant: if every listed module resolved to
        # zero probes (e.g. preloaded cache data missing a module — see
        # preload_probes), the diff below would treat every existing prompt as
        # "no longer present" and delete the entire test set. That is never a
        # legitimate outcome for a non-empty module list, so fail loudly
        # instead of silently wiping the test set.
        if not all_probes:
            raise ValueError(
                f"No probes resolved for any of the modules {modules} — refusing to "
                "sync (this would otherwise remove every existing test)"
            )

        # Build latest probe IDs
        latest_probe_ids = set()
        for probe in all_probes:
            for idx in range(len(probe.prompts)):
                latest_probe_ids.add(f"{probe.full_name}.{idx}")

        # Calculate diff
        to_add = latest_probe_ids - existing_probe_ids
        to_remove = existing_probe_ids - latest_probe_ids
        unchanged = existing_probe_ids & latest_probe_ids

        # Perform sync
        added_count = 0
        for probe in all_probes:
            self._check_deadline()
            added_count += self._add_new_prompts(
                test_set=test_set,
                probe=probe,
                probe_ids_to_add=to_add,
                organization_id=organization_id,
                user_id=user_id,
            )

        removed_count = self._remove_old_prompts(
            test_set=test_set,
            probe_ids_to_remove=to_remove,
        )

        self._check_deadline()
        # Update metadata
        now = datetime.now(timezone.utc).isoformat()
        test_set.attributes = {
            **test_set.attributes,
            "garak_version": new_version,
            "last_synced_at": now,
        }

        self.db.commit()

        return SyncResult(
            added=added_count,
            removed=removed_count,
            unchanged=len(unchanged),
            new_garak_version=new_version,
            old_garak_version=old_version,
        )

    def _stale_probe_ids(
        self,
        test_set: TestSet,
        probe: GarakProbeInfo,
        probe_ids: Set[str],
    ) -> Set[str]:
        """Which of *probe_ids* the probe now words differently from the stored test.

        Compares what the builder would write today against what is stored, so a
        change to either the prompt or its detector notes counts.
        """
        if not probe_ids:
            return set()

        mapping = GarakTaxonomy.get_mapping(probe.module_name)
        latest = {
            data.metadata["garak_probe_id"]: data
            for data in build_tests_data(probe, mapping, probe_ids=probe_ids)
            if data.metadata and data.metadata.get("garak_probe_id")
        }

        stale = set()
        # Queried by ID rather than via test_set.tests -- see _get_existing_probe_ids.
        # The prompt is joined in: Test.prompt refuses a lazy load.
        rows = (
            self.db.query(Test.test_metadata, Prompt.content)
            .outerjoin(Prompt, Prompt.id == Test.prompt_id)
            .filter(Test.test_sets.any(id=test_set.id))
            .all()
        )
        for metadata, content in rows:
            metadata = metadata or {}
            probe_id = metadata.get("garak_probe_id")
            data = latest.get(probe_id) if probe_id in probe_ids else None
            if data is None or data.prompt is None:
                continue
            notes_changed = metadata.get("garak_notes") != (data.metadata or {}).get("garak_notes")
            if content != data.prompt.content or notes_changed:
                stale.add(probe_id)

        return stale

    def _get_existing_probe_ids(self, test_set: TestSet) -> Set[str]:
        """Get the set of Garak probe IDs currently in the test set."""
        probe_ids = set()

        # Queried by ID rather than via test_set.tests -- callers don't
        # guarantee that many-to-many relationship is eager-loaded.
        tests = self.db.query(Test).filter(Test.test_sets.any(id=test_set.id)).all()
        for test in tests:
            if test.test_metadata and test.test_metadata.get("source") == "garak":
                probe_id = test.test_metadata.get("garak_probe_id")
                if probe_id:
                    probe_ids.add(probe_id)

        return probe_ids

    def _add_new_prompts(
        self,
        test_set: TestSet,
        probe: GarakProbeInfo,
        probe_ids_to_add: Set[str],
        organization_id: str,
        user_id: str,
    ) -> int:
        """
        Add new prompts from a probe to the test set.

        Uses bulk_create_tests to ensure proper metadata is set
        (test_type, status, category, requirement, topic, etc.).
        """
        mapping = GarakTaxonomy.get_mapping(probe.module_name)
        tests_data = build_tests_data(probe, mapping, probe_ids=probe_ids_to_add)

        if not tests_data:
            return 0

        # Use bulk creation with the test set ID to automatically associate.
        # skip_prompt_dedup=True: Garak prompt content is always unique per
        # sync, so the duplicate-check SELECT get_or_create_entity would
        # otherwise do per prompt is wasted work.
        created_tests = bulk_create_tests(
            db=self.db,
            tests_data=tests_data,
            organization_id=organization_id,
            user_id=user_id,
            test_set_id=str(test_set.id),
            test_type_value="Single-Turn",
            skip_prompt_dedup=True,
        )

        return len(created_tests)

    def _remove_old_prompts(
        self,
        test_set: TestSet,
        probe_ids_to_remove: Set[str],
    ) -> int:
        """Remove old prompts from the test set."""
        removed_count = 0

        # Queried by ID rather than via test_set.tests -- see _get_existing_probe_ids.
        tests = self.db.query(Test).filter(Test.test_sets.any(id=test_set.id)).all()
        for test in tests:
            if not test.test_metadata or test.test_metadata.get("source") != "garak":
                continue

            probe_id = test.test_metadata.get("garak_probe_id")
            if probe_id and probe_id in probe_ids_to_remove:
                test_set_crud.remove_tests_from_test_set(self.db, test_set.id, [test.id])

                # Optionally delete the test itself if not associated with other test sets
                # For now, we just remove the association
                removed_count += 1

        return removed_count

    def can_sync(self, test_set_id: str, organization_id: str) -> bool:
        """
        Check if a test set can be synced.

        Args:
            test_set_id: ID of the test set
            organization_id: Organization ID

        Returns:
            True if the test set is a Garak-imported test set
        """
        try:
            test_set = self._get_test_set_or_raise(test_set_id, organization_id)
        except ValueError:
            return False

        return test_set.attributes is not None and test_set.attributes.get("source") == "garak"

    def get_sync_preview(
        self,
        test_set_id: str,
        organization_id: str,
    ) -> Optional[dict]:
        """
        Get a preview of what would change during sync.

        Args:
            test_set_id: ID of the test set
            organization_id: Organization ID

        Returns:
            Dictionary with preview information or None if not syncable
        """
        try:
            test_set = self._get_test_set_or_raise(test_set_id, organization_id)
        except ValueError:
            return None

        if not test_set.attributes:
            return None

        if test_set.attributes.get("source") != "garak":
            return None

        # Get probe info from attributes
        module_name = test_set.attributes.get("garak_module")
        probe_class = test_set.attributes.get("garak_probe_class")
        old_version = test_set.attributes.get("garak_version", "unknown")
        new_version = self.probe_service.garak_version

        # Support legacy format
        if not module_name or not probe_class:
            modules = test_set.attributes.get("garak_modules", [])
            if modules:
                return self._get_legacy_sync_preview(test_set, modules)
            return None

        # Get the latest probe
        latest_probe = self._get_probe(module_name, probe_class)
        if not latest_probe:
            return {
                "can_sync": False,
                "old_version": old_version,
                "new_version": new_version,
                "to_add": 0,
                "to_remove": 0,
                "to_update": 0,
                "unchanged": 0,
                "probe_class": probe_class,
                "module_name": module_name,
                "error": f"Probe {module_name}.{probe_class} not found in current Garak",
                "last_synced_at": test_set.attributes.get("last_synced_at"),
            }

        # Get current and latest probe IDs
        existing_probe_ids = self._get_existing_probe_ids(test_set)
        latest_probe_ids = {
            f"{latest_probe.full_name}.{idx}" for idx in range(len(latest_probe.prompts))
        }

        to_add = latest_probe_ids - existing_probe_ids
        to_remove = existing_probe_ids - latest_probe_ids
        same_ids = existing_probe_ids & latest_probe_ids
        to_update = self._stale_probe_ids(test_set, latest_probe, same_ids)

        return {
            "can_sync": True,
            "old_version": old_version,
            "new_version": new_version,
            "to_add": len(to_add),
            "to_remove": len(to_remove),
            "to_update": len(to_update),
            "unchanged": len(same_ids - to_update),
            "probe_class": probe_class,
            "module_name": module_name,
            "last_synced_at": test_set.attributes.get("last_synced_at"),
        }

    def _get_legacy_sync_preview(self, test_set: TestSet, modules: list) -> Optional[dict]:
        """Get sync preview for legacy multi-module test sets."""
        old_version = test_set.attributes.get("garak_version", "unknown")
        new_version = self.probe_service.garak_version

        # Get current probe IDs
        existing_probe_ids = self._get_existing_probe_ids(test_set)

        # Get all latest probes from all modules
        latest_probe_ids = set()
        for module_name in modules:
            probes = self.probe_service.get_probes_for_module(module_name, self._probes_by_module)
            for probe in probes:
                for idx in range(len(probe.prompts)):
                    latest_probe_ids.add(f"{probe.full_name}.{idx}")

        to_add = latest_probe_ids - existing_probe_ids
        to_remove = existing_probe_ids - latest_probe_ids
        unchanged = existing_probe_ids & latest_probe_ids

        return {
            "can_sync": True,
            "old_version": old_version,
            "new_version": new_version,
            "to_add": len(to_add),
            "to_remove": len(to_remove),
            # Legacy test sets span modules, so there is no one probe to compare
            # prompt by prompt against; the sync itself still rebuilds what changed.
            "to_update": 0,
            "unchanged": len(unchanged),
            "modules": modules,
            "last_synced_at": test_set.attributes.get("last_synced_at"),
        }
