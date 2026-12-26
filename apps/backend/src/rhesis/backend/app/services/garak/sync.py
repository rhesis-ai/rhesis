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
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from uuid import UUID

from sqlalchemy.orm import Session

from rhesis.backend.app.crud import test as test_crud
from rhesis.backend.app.crud import test_set as test_set_crud
from rhesis.backend.app.models.test_set import TestSet
from rhesis.backend.app.schemas.test_set import TestData
from rhesis.backend.app.services.garak.builder import build_tests_data
from rhesis.backend.app.services.garak.probes import GarakProbeInfo, GarakProbeService
from rhesis.backend.app.services.garak.taxonomy import GarakTaxonomy
from rhesis.backend.app.services.test import bulk_create_tests
from rhesis.backend.app.utils.crud_utils import get_item_detail
from rhesis.backend.app.utils.database_exceptions import ItemDeletedException
from rhesis.backend.app.utils.deadline import Deadline

logger = logging.getLogger(__name__)

# Ids per unlink statement, well under Postgres' limit on bind parameters.
_UNLINK_BATCH = 1000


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


@dataclass
class StoredTest:
    """What a garak test in the set holds today."""

    test_id: UUID
    content: Optional[str]
    notes: Optional[Dict[str, Any]]


@dataclass
class SyncPlan:
    """What a sync would change, shared by the sync and its preview."""

    to_add: List[TestData] = field(default_factory=list)
    to_update: List[TestData] = field(default_factory=list)
    unchanged: int = 0
    #: Tests whose prompt the probe no longer has.
    removed_test_ids: List[UUID] = field(default_factory=list)
    #: Tests that ``to_update`` replaces.
    replaced_test_ids: List[UUID] = field(default_factory=list)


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
        This operation adds new prompts, removes deleted prompts, replaces
        reworded ones, and keeps unchanged prompts.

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

        logger.info(
            f"Syncing test set {test_set_id} ({module_name}.{probe_class}) "
            f"to Garak {self.probe_service.garak_version}"
        )

        # Get the latest probe from Garak
        latest_probe = self._get_probe(module_name, probe_class)
        if not latest_probe:
            raise ValueError(
                f"Probe {module_name}.{probe_class} not found in current Garak version"
            )

        return self._apply_sync(test_set, [latest_probe], organization_id, user_id)

    def _apply_sync(
        self,
        test_set: TestSet,
        probes: List[GarakProbeInfo],
        organization_id: str,
        user_id: str,
    ) -> SyncResult:
        """Make the test set match *probes*, and commit."""
        old_version = test_set.attributes.get("garak_version", "unknown")
        new_version = self.probe_service.garak_version

        self._check_deadline()
        plan = self._plan_sync(test_set, probes)

        self._check_deadline()
        self._unlink_tests(test_set, plan.removed_test_ids + plan.replaced_test_ids)

        self._check_deadline()
        self._add_tests(test_set, plan.to_add + plan.to_update, organization_id, user_id)

        self._check_deadline()
        test_set.attributes = {
            **test_set.attributes,
            "garak_version": new_version,
            "last_synced_at": datetime.now(timezone.utc).isoformat(),
        }

        self.db.commit()

        result = SyncResult(
            added=len(plan.to_add),
            removed=len(plan.removed_test_ids),
            unchanged=plan.unchanged,
            updated=len(plan.to_update),
            new_garak_version=new_version,
            old_garak_version=old_version,
        )
        logger.info(f"Sync completed: {result}")
        return result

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
        logger.info(f"Syncing legacy test set with modules: {modules}")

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

        return self._apply_sync(test_set, all_probes, organization_id, user_id)

    def _plan_sync(self, test_set: TestSet, probes: List[GarakProbeInfo]) -> SyncPlan:
        """Compare what the probes would import today against what the set holds.

        A probe id is only a position in the probe's prompt list, so a prompt that
        garak reworded keeps its id. Those tests are replaced: left alone they would
        be reported as synced while still holding the previous version's text, and a
        detector note that no longer matches the prompt beside it.
        """
        stored = self._stored_tests(test_set)
        plan = SyncPlan()
        for probe in probes:
            for data in build_tests_data(probe, GarakTaxonomy.get_mapping(probe.module_name)):
                current = stored.pop(data.metadata["garak_probe_id"], None)
                if current is None:
                    plan.to_add.append(data)
                elif any(
                    test.content != data.prompt.content
                    or test.notes != data.metadata.get("garak_notes")
                    for test in current
                ):
                    plan.to_update.append(data)
                    plan.replaced_test_ids.extend(test.test_id for test in current)
                else:
                    plan.unchanged += 1
        # Whatever no probe claimed is no longer in garak.
        plan.removed_test_ids = [test.test_id for tests in stored.values() for test in tests]
        return plan

    def _stored_tests(self, test_set: TestSet) -> Dict[str, List[StoredTest]]:
        """The garak tests in the set, by probe id."""
        stored: Dict[str, List[StoredTest]] = {}
        for test_id, metadata, content in test_set_crud.get_test_contents(self.db, test_set.id):
            metadata = metadata or {}
            probe_id = metadata.get("garak_probe_id")
            if metadata.get("source") == "garak" and probe_id:
                stored.setdefault(probe_id, []).append(
                    StoredTest(test_id, content, metadata.get("garak_notes"))
                )
        return stored

    def _add_tests(
        self,
        test_set: TestSet,
        tests_data: List[TestData],
        organization_id: str,
        user_id: str,
    ) -> None:
        """Create the tests through the bulk path, which sets their type, status and topic."""
        if not tests_data:
            return
        # skip_prompt_dedup=True: Garak prompt content is always unique per sync, so
        # the duplicate-check SELECT per prompt is wasted work.
        bulk_create_tests(
            db=self.db,
            tests_data=tests_data,
            organization_id=organization_id,
            user_id=user_id,
            test_set_id=str(test_set.id),
            test_type_value="Single-Turn",
            skip_prompt_dedup=True,
        )

    def _unlink_tests(self, test_set: TestSet, test_ids: List[UUID]) -> None:
        """Take tests out of the set, and delete the ones nothing else refers to.

        A test with results or other history stays, so past runs still show it.
        """
        for start in range(0, len(test_ids), _UNLINK_BATCH):
            batch = test_ids[start : start + _UNLINK_BATCH]
            test_set_crud.remove_tests_from_test_set(self.db, test_set.id, batch)
            test_crud.soft_delete_unused_tests(self.db, batch, removed_from=test_set.id)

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

        return {
            **self._preview_counts(test_set, [latest_probe]),
            "probe_class": probe_class,
            "module_name": module_name,
            "last_synced_at": test_set.attributes.get("last_synced_at"),
        }

    def _get_legacy_sync_preview(self, test_set: TestSet, modules: list) -> Optional[dict]:
        """Get sync preview for legacy multi-module test sets."""
        probes = [
            probe
            for module_name in modules
            for probe in self.probe_service.get_probes_for_module(
                module_name, self._probes_by_module
            )
        ]
        return {
            **self._preview_counts(test_set, probes),
            "modules": modules,
            "last_synced_at": test_set.attributes.get("last_synced_at"),
        }

    def _preview_counts(self, test_set: TestSet, probes: List[GarakProbeInfo]) -> dict:
        plan = self._plan_sync(test_set, probes)
        return {
            "can_sync": True,
            "old_version": test_set.attributes.get("garak_version", "unknown"),
            "new_version": self.probe_service.garak_version,
            "to_add": len(plan.to_add),
            "to_remove": len(plan.removed_test_ids),
            "to_update": len(plan.to_update),
            "unchanged": plan.unchanged,
        }
