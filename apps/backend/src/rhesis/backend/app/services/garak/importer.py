"""
Garak probe importer service.

This module handles the import of Garak probes as Rhesis test sets,
including metric creation and association.

Uses the bulk creation infrastructure to ensure proper metadata is set
(test_set_type, test_type, status, license_type, etc.).
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from rhesis.backend.app.crud import tag as tag_crud
from rhesis.backend.app.models.test_set import TestSet
from rhesis.backend.app.schemas import test_set as test_set_schemas
from rhesis.backend.app.schemas.tag import EntityType as TagEntityType
from rhesis.backend.app.schemas.tag import TagCreate
from rhesis.backend.app.services.garak import compat
from rhesis.backend.app.services.garak.builder import build_tests_data
from rhesis.backend.app.services.garak.metrics import (
    GARAK_METRIC_BACKEND,
    GARAK_METRIC_CLASS_NAME,
    associate_metric_with_test_set,
    get_or_create_garak_metric,
)
from rhesis.backend.app.services.garak.probes import GarakProbeInfo, GarakProbeService
from rhesis.backend.app.services.garak.taxonomy import GarakTaxonomy
from rhesis.backend.app.services.test_set import bulk_create_test_set

logger = logging.getLogger(__name__)


@dataclass
class ProbeSelection:
    """Probe selection for import."""

    module_name: str
    class_name: str
    custom_name: Optional[str] = None


class GarakImporter:
    """Service for importing Garak probes as Rhesis test sets."""

    # Kept as class attributes: callers and tests reach for them here.
    GARAK_METRIC_CLASS_NAME = GARAK_METRIC_CLASS_NAME
    GARAK_METRIC_BACKEND = GARAK_METRIC_BACKEND

    def __init__(self, db: Session):
        self.db = db
        self.probe_service = GarakProbeService()
        self._garak_version = self.probe_service.garak_version
        self._probes_by_module: Optional[Dict[str, List[GarakProbeInfo]]] = None

    def preload_probes(self, probes_by_module: Dict[str, List[GarakProbeInfo]]) -> None:
        """
        Inject pre-fetched (cached) probe data instead of re-extracting per probe.

        When set, ``_get_probe_info`` looks up probes from this dict instead of
        calling ``GarakProbeService.extract_probes_from_module`` — which
        re-instantiates every Garak probe class from scratch. Callers should
        populate this from ``GarakProbeService.enumerate_probe_modules_cached()``
        before calling ``import_probes``/``get_import_preview``.
        """
        self._probes_by_module = probes_by_module

    def import_probes(
        self,
        probes: List[Any],  # List of GarakProbeSelection from schema
        name_prefix: Optional[str],
        description_template: Optional[str],
        organization_id: str,
        user_id: str,
    ) -> Dict[str, Any]:
        """
        Import selected Garak probes, creating one test set per probe.

        Uses the bulk creation infrastructure to ensure proper metadata is set
        (test_set_type=Single-Turn, test_type, status, license_type, etc.).

        Args:
            probes: List of probe selections (module_name, class_name, custom_name)
            name_prefix: Prefix for auto-generated test set names
            description_template: Optional description template
            organization_id: Organization ID
            user_id: User ID

        Returns:
            Dictionary with import results
        """
        logger.info(f"Importing {len(probes)} Garak probes as test sets")

        results = []
        total_tests = 0

        for probe_selection in probes:
            # Extract probe info
            probe_info = self._get_probe_info(
                probe_selection.module_name, probe_selection.class_name
            )

            if not probe_info:
                logger.warning(
                    f"Probe {probe_selection.module_name}.{probe_selection.class_name} not found"
                )
                continue

            # Generate test set name
            test_set_name = probe_selection.custom_name or self._generate_test_set_name(
                probe_info, name_prefix
            )

            # Generate description
            description = self._generate_description(probe_info, description_template)

            # Get taxonomy mapping for this probe module
            mapping = GarakTaxonomy.get_mapping(probe_info.module_name)

            # Build Garak-specific metadata for the test set
            garak_metadata = self._build_garak_metadata(probe_info)

            # Build test data for bulk creation
            tests_data = build_tests_data(probe_info, mapping)

            if not tests_data:
                logger.warning(f"No valid prompts found for probe {probe_info.full_name}")
                continue

            # Build test set data for bulk creation
            test_set_data = test_set_schemas.TestSetBulkCreate(
                name=test_set_name,
                description=description,
                short_description=f"Garak probe: {probe_info.full_name}",
                test_set_type="Single-Turn",  # Garak probes are single-turn
                metadata=garak_metadata,
                tests=tests_data,
            )

            # Use bulk creation infrastructure. skip_prompt_dedup=True: Garak prompt
            # content is always unique per import, so the duplicate-check SELECT
            # get_or_create_entity would otherwise do per prompt is wasted work.
            test_set = bulk_create_test_set(
                db=self.db,
                test_set_data=test_set_data,
                organization_id=organization_id,
                user_id=user_id,
                skip_prompt_dedup=True,
            )

            # Store Garak attributes directly in the test set
            # (bulk_create_test_set generates standard attributes, we need to merge)
            test_set.attributes = {
                **(test_set.attributes or {}),
                **garak_metadata,
            }

            # Tag Garak-created requirements so they are distinguishable from
            # hand-authored requirements in the UI and queries.
            self._tag_garak_requirements(test_set, organization_id, user_id)

            # Associate metric with test set. The taxonomy fallback is resolved too:
            # a metric must hold a path that the detector actually loads from.
            detector = compat.resolve_detector_path(probe_info.detector or mapping.default_detector)
            if detector:
                metric = get_or_create_garak_metric(
                    db=self.db,
                    detector_class=detector,
                    organization_id=organization_id,
                    user_id=user_id,
                )
                associate_metric_with_test_set(
                    self.db, test_set.id, metric, organization_id, user_id
                )

            test_count = len(tests_data)
            results.append(
                {
                    "test_set_id": test_set.id,
                    "test_set_name": test_set.name,
                    "probe_full_name": probe_info.full_name,
                    "test_count": test_count,
                }
            )
            total_tests += test_count

        self.db.commit()

        logger.info(f"Created {len(results)} test sets with {total_tests} total tests")

        return {
            "test_sets": results,
            "total_test_sets": len(results),
            "total_tests": total_tests,
            "garak_version": self._garak_version,
        }

    def _build_garak_metadata(self, probe: GarakProbeInfo) -> Dict[str, Any]:
        """Build Garak-specific metadata for a test set."""
        now = datetime.now(timezone.utc).isoformat()
        return {
            "source": "garak",
            "garak_version": self._garak_version,
            "garak_probe_class": probe.class_name,
            "garak_module": probe.module_name,
            "garak_full_name": probe.full_name,
            "garak_detector": probe.detector,
            "imported_at": now,
            "last_synced_at": now,
        }

    def _get_probe_info(self, module_name: str, class_name: str) -> Optional[GarakProbeInfo]:
        """Get probe info for a specific probe class."""
        return self.probe_service.get_probe(module_name, class_name, self._probes_by_module)

    def _generate_test_set_name(self, probe: GarakProbeInfo, prefix: Optional[str]) -> str:
        """Generate a test set name from probe info."""
        prefix = prefix or "Garak"
        # Convert class name to readable format
        readable_name = probe.class_name.replace("_", " ")
        return f"{prefix}: {readable_name}"

    def _generate_description(self, probe: GarakProbeInfo, template: Optional[str]) -> str:
        """Generate test set description."""
        if template:
            return template.format(
                probe_name=probe.class_name,
                module_name=probe.module_name,
                full_name=probe.full_name,
            )
        return f"{probe.description} (from Garak {probe.full_name})"

    def _tag_garak_requirements(
        self,
        test_set: TestSet,
        organization_id: str,
        user_id: str,
    ) -> None:
        """Ensure every ``Garak (...)`` requirement in the test set carries a ``garak`` tag.

        Requirements are shared across probes/test sets (e.g. many probes resolve to the
        same ``Garak (...)`` requirement), so this can run multiple times against the same
        requirement within one import call. ``assign_tag`` looks up the ``TaggedItem`` by
        its unique-constraint keys (not the possibly-stale ``requirement.tags``
        relationship) and flushes after inserting, so a repeat skips re-inserting and
        never trips ``uq_tagged_item_assignment``.
        """
        tag = TagCreate(name="garak", organization_id=organization_id, user_id=user_id)
        seen_requirement_ids: set = set()
        for test in test_set.tests:
            if not test.requirement_id or test.requirement_id in seen_requirement_ids:
                continue
            seen_requirement_ids.add(test.requirement_id)
            # Creates the tag on first use and skips requirements already tagged.
            tag_crud.assign_tag(
                self.db,
                tag,
                test.requirement_id,
                TagEntityType.REQUIREMENT,
                organization_id=organization_id,
                user_id=user_id,
            )

    def get_import_preview(
        self,
        probes: List[Any],  # List of GarakProbeSelection from schema
        name_prefix: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Get a preview of what would be imported.

        Args:
            probes: List of probe selections (module_name, class_name)
            name_prefix: Prefix for auto-generated test set names

        Returns:
            Dictionary with import preview information
        """
        probe_previews = []
        total_tests = 0
        detectors = set()

        for probe_selection in probes:
            probe_info = self._get_probe_info(
                probe_selection.module_name, probe_selection.class_name
            )

            if not probe_info:
                continue

            # Generate test set name
            test_set_name = probe_selection.custom_name or self._generate_test_set_name(
                probe_info, name_prefix
            )

            # Get detector
            detector = probe_info.detector
            if not detector:
                mapping = GarakTaxonomy.get_mapping(probe_info.module_name)
                detector = compat.resolve_detector_path(mapping.default_detector)
            if detector:
                detectors.add(detector)

            probe_previews.append(
                {
                    "module_name": probe_info.module_name,
                    "class_name": probe_info.class_name,
                    "full_name": probe_info.full_name,
                    "test_set_name": test_set_name,
                    "prompt_count": probe_info.prompt_count,
                    "detector": detector,
                }
            )
            total_tests += probe_info.prompt_count

        return {
            "garak_version": self.probe_service.garak_version,
            "total_test_sets": len(probe_previews),
            "total_tests": total_tests,
            "detector_count": len(detectors),
            "detectors": list(detectors),
            "probes": probe_previews,
        }
