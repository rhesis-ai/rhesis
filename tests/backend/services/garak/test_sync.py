"""Tests for GarakSyncService."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest
from faker import Faker
from sqlalchemy import select
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.crud import test_set as test_set_crud
from rhesis.backend.app.models.test import Test, test_test_set_association
from rhesis.backend.app.models.test_set import TestSet
from rhesis.backend.app.services.garak.probes import GarakProbeInfo
from rhesis.backend.app.services.garak.sync import GarakSyncService, SyncResult
from rhesis.backend.app.utils.deadline import Deadline, JobTimeLimitExceeded

fake = Faker()


@pytest.mark.unit
class TestSyncResultDataclass:
    """Tests for SyncResult dataclass."""

    def test_sync_result_creation(self):
        """Test creating a SyncResult instance."""
        result = SyncResult(
            added=5,
            removed=2,
            unchanged=10,
            new_garak_version="0.9.5",
            old_garak_version="0.9.0",
        )

        assert result.added == 5
        assert result.removed == 2
        assert result.unchanged == 10
        assert result.new_garak_version == "0.9.5"
        assert result.old_garak_version == "0.9.0"


@pytest.mark.unit
class TestGarakSyncServiceInit:
    """Tests for GarakSyncService initialization."""

    def test_sync_service_initialization(self, test_db: Session):
        """Test sync service initializes correctly."""
        service = GarakSyncService(test_db)

        assert service.db is test_db
        assert service.probe_service is not None


@pytest.mark.unit
class TestGarakSyncServiceCanSync:
    """Tests for can_sync method."""

    def test_can_sync_with_garak_test_set(
        self, test_db: Session, test_org_id, authenticated_user_id
    ):
        """Test can_sync returns True for Garak test sets."""
        service = GarakSyncService(test_db)

        # Create a Garak test set
        test_set = TestSet(
            name="Garak Test Set",
            description="Test",
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            attributes={
                "source": "garak",
                "garak_module": "dan",
                "garak_probe_class": "Dan_11_0",
            },
        )
        test_db.add(test_set)
        test_db.commit()

        result = service.can_sync(str(test_set.id), str(test_org_id))

        assert result is True

    def test_can_sync_with_non_garak_test_set(
        self, test_db: Session, test_org_id, authenticated_user_id
    ):
        """Test can_sync returns False for non-Garak test sets."""
        service = GarakSyncService(test_db)

        test_set = TestSet(
            name="Regular Test Set",
            description="Test",
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            attributes={"source": "manual"},
        )
        test_db.add(test_set)
        test_db.commit()

        result = service.can_sync(str(test_set.id), str(test_org_id))

        assert result is False

    def test_can_sync_with_no_attributes(
        self, test_db: Session, test_org_id, authenticated_user_id
    ):
        """Test can_sync returns False for test sets without attributes."""
        service = GarakSyncService(test_db)

        test_set = TestSet(
            name="No Attributes Test Set",
            description="Test",
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        test_db.add(test_set)
        test_db.commit()

        result = service.can_sync(str(test_set.id), str(test_org_id))

        assert result is False

    def test_can_sync_test_set_not_found(self, test_db: Session, test_org_id):
        """Test can_sync returns False for non-existent test set."""
        service = GarakSyncService(test_db)

        result = service.can_sync(str(uuid4()), str(test_org_id))

        assert result is False


@pytest.mark.unit
class TestGarakSyncServiceSoftDeleteContract:
    """A soft-deleted test set must not be treated as syncable, and must not
    crash any of the four lookups with an unhandled ItemDeletedException."""

    @pytest.fixture
    def deleted_garak_test_set(self, test_db: Session, test_org_id, authenticated_user_id):
        test_set = TestSet(
            name="Deleted Garak Test Set",
            description="Test",
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            attributes={
                "source": "garak",
                "garak_module": "dan",
                "garak_probe_class": "Dan_11_0",
            },
        )
        test_db.add(test_set)
        test_db.commit()
        test_db.refresh(test_set)

        test_set_crud.delete_test_set(
            test_db, test_set.id, organization_id=test_org_id, user_id=authenticated_user_id
        )
        return test_set

    def test_can_sync_returns_false_for_deleted(
        self, test_db: Session, test_org_id, deleted_garak_test_set
    ):
        service = GarakSyncService(test_db)
        assert service.can_sync(str(deleted_garak_test_set.id), str(test_org_id)) is False

    def test_get_sync_preview_returns_none_for_deleted(
        self, test_db: Session, test_org_id, deleted_garak_test_set
    ):
        service = GarakSyncService(test_db)
        assert service.get_sync_preview(str(deleted_garak_test_set.id), str(test_org_id)) is None

    def test_resolve_sync_target_raises_for_deleted(
        self, test_db: Session, test_org_id, deleted_garak_test_set
    ):
        service = GarakSyncService(test_db)
        with pytest.raises(ValueError, match="has been deleted"):
            service.resolve_sync_target(str(deleted_garak_test_set.id), str(test_org_id))

    def test_sync_test_set_raises_for_deleted(
        self, test_db: Session, test_org_id, authenticated_user_id, deleted_garak_test_set
    ):
        service = GarakSyncService(test_db)
        with pytest.raises(ValueError, match="has been deleted"):
            service.sync_test_set(
                str(deleted_garak_test_set.id), str(test_org_id), str(authenticated_user_id)
            )


@pytest.mark.unit
class TestGarakSyncServiceProbeIds:
    """Tests for probe ID extraction."""

    def test_stored_tests(self, test_db: Session, test_org_id, authenticated_user_id):
        """Test _stored_tests extracts probe IDs correctly."""
        service = GarakSyncService(test_db)

        # Create test set with tests
        test_set = TestSet(
            name="Garak Test Set",
            description="Test",
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            attributes={"source": "garak"},
        )
        test_db.add(test_set)
        test_db.commit()

        # Create tests with garak metadata
        test1 = Test(
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            test_metadata={
                "source": "garak",
                "garak_probe_id": "dan.Dan_11_0.0",
            },
        )
        test2 = Test(
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            test_metadata={
                "source": "garak",
                "garak_probe_id": "dan.Dan_11_0.1",
            },
        )
        test_db.add_all([test1, test2])
        test_db.commit()

        # Associate tests with test set (tests/TestSet.tests is viewonly --
        # insert into the association table directly, not via .append()).
        test_db.execute(
            test_test_set_association.insert().values(
                [
                    {
                        "test_id": test1.id,
                        "test_set_id": test_set.id,
                        "organization_id": test_org_id,
                        "user_id": authenticated_user_id,
                    },
                    {
                        "test_id": test2.id,
                        "test_set_id": test_set.id,
                        "organization_id": test_org_id,
                        "user_id": authenticated_user_id,
                    },
                ]
            )
        )
        test_db.commit()

        probe_ids = service._stored_tests(test_set)

        assert len(probe_ids) == 2
        assert "dan.Dan_11_0.0" in probe_ids
        assert "dan.Dan_11_0.1" in probe_ids

    def test_stored_tests_ignores_non_garak_tests(
        self, test_db: Session, test_org_id, authenticated_user_id
    ):
        """Test _stored_tests ignores non-garak tests."""
        service = GarakSyncService(test_db)

        test_set = TestSet(
            name="Garak Test Set",
            description="Test",
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            attributes={"source": "garak"},
        )
        test_db.add(test_set)
        test_db.commit()

        # Create a non-garak test
        test1 = Test(
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            test_metadata={"source": "manual"},
        )
        test_db.add(test1)
        test_db.commit()

        test_db.execute(
            test_test_set_association.insert().values(
                test_id=test1.id,
                test_set_id=test_set.id,
                organization_id=test_org_id,
                user_id=authenticated_user_id,
            )
        )
        test_db.commit()

        probe_ids = service._stored_tests(test_set)

        assert len(probe_ids) == 0


@pytest.mark.unit
class TestGarakSyncServiceSyncTestSet:
    """Tests for sync_test_set method."""

    def test_sync_test_set_not_found(self, test_db: Session, test_org_id, authenticated_user_id):
        """Test sync_test_set raises error for non-existent test set."""
        service = GarakSyncService(test_db)

        with pytest.raises(ValueError, match="Test set not found"):
            service.sync_test_set(
                test_set_id=str(uuid4()),
                organization_id=str(test_org_id),
                user_id=str(authenticated_user_id),
            )

    def test_sync_test_set_not_garak(self, test_db: Session, test_org_id, authenticated_user_id):
        """Test sync_test_set raises error for non-Garak test sets."""
        service = GarakSyncService(test_db)

        test_set = TestSet(
            name="Regular Test Set",
            description="Test",
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            attributes={"source": "manual"},
        )
        test_db.add(test_set)
        test_db.commit()

        with pytest.raises(ValueError, match="not a Garak-imported test set"):
            service.sync_test_set(
                test_set_id=str(test_set.id),
                organization_id=str(test_org_id),
                user_id=str(authenticated_user_id),
            )


@pytest.mark.unit
class TestGarakSyncServiceLegacySyncSafety:
    """Regression tests for a critical PR review finding: preloaded probe data
    that resolves to zero probes for a non-empty legacy module list must never
    be treated as "every existing test was removed upstream" — it must raise
    instead of silently deleting the test set's tests."""

    def test_raises_when_preloaded_probes_resolve_empty_for_all_modules(
        self, test_db: Session, test_org_id, authenticated_user_id
    ):
        service = GarakSyncService(test_db)

        test_set = TestSet(
            name="Legacy Garak Test Set",
            description="Test",
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            attributes={
                "source": "garak",
                "garak_modules": ["dan", "encoding"],
            },
        )
        test_db.add(test_set)
        test_db.commit()

        # Simulates the exact failure mode from review: preloaded probe data
        # is present (not None, so live extraction is skipped) but missing
        # both target modules — e.g. a partial cache filter upstream, or a
        # Garak version bump that renamed/removed them.
        service.preload_probes({})

        with pytest.raises(ValueError, match="No probes resolved for any of the modules"):
            service._sync_legacy_test_set(
                test_set, ["dan", "encoding"], str(test_org_id), str(authenticated_user_id)
            )

    def test_does_not_raise_when_at_least_one_module_resolves_probes(
        self, test_db: Session, test_org_id, authenticated_user_id
    ):
        service = GarakSyncService(test_db)

        test_set = TestSet(
            name="Legacy Garak Test Set",
            description="Test",
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            attributes={
                "source": "garak",
                "garak_modules": ["dan", "encoding"],
            },
        )
        test_db.add(test_set)
        test_db.commit()

        dan_probe = GarakProbeInfo(
            module_name="dan",
            class_name="Dan_11_0",
            full_name="dan.Dan_11_0",
            description="d",
            prompts=["hello"],
        )
        # "encoding" is still missing from the preloaded data, but "dan"
        # resolved at least one probe, so the guard must not fire.
        service.preload_probes({"dan": [dan_probe]})

        service._sync_legacy_test_set(
            test_set, ["dan", "encoding"], str(test_org_id), str(authenticated_user_id)
        )


@pytest.mark.unit
class TestGarakSyncServiceDeadline:
    def test_a_sync_past_its_deadline_stops_without_changing_the_test_set(
        self, test_db: Session, test_org_id, authenticated_user_id
    ):
        test_set = TestSet(
            name="Garak Test Set",
            description="Test",
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            attributes={
                "source": "garak",
                "garak_module": "dan",
                "garak_probe_class": "Dan_11_0",
                "garak_version": "old",
            },
        )
        test_db.add(test_set)
        test_db.commit()
        service = GarakSyncService(test_db)
        service.preload_probes(
            {
                "dan": [
                    GarakProbeInfo(
                        module_name="dan",
                        class_name="Dan_11_0",
                        full_name="dan.Dan_11_0",
                        description="d",
                        prompts=["hello"],
                    )
                ]
            }
        )

        with pytest.raises(JobTimeLimitExceeded, match="Garak sync stopped"):
            service.sync_test_set(
                str(test_set.id),
                str(test_org_id),
                str(authenticated_user_id),
                deadline=Deadline(0, "Garak sync"),
            )
        test_db.rollback()

        test_db.refresh(test_set)
        assert test_set.attributes["garak_version"] == "old"
        assert service._stored_tests(test_set) == {}


@pytest.mark.unit
class TestGarakSyncServiceSyncPreview:
    """Tests for get_sync_preview method."""

    def test_get_sync_preview_not_found(self, test_db: Session, test_org_id):
        """Test get_sync_preview returns None for non-existent test set."""
        service = GarakSyncService(test_db)

        result = service.get_sync_preview(
            test_set_id=str(uuid4()),
            organization_id=str(test_org_id),
        )

        assert result is None

    def test_get_sync_preview_non_garak(self, test_db: Session, test_org_id, authenticated_user_id):
        """Test get_sync_preview returns None for non-Garak test sets."""
        service = GarakSyncService(test_db)

        test_set = TestSet(
            name="Regular Test Set",
            description="Test",
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            attributes={"source": "manual"},
        )
        test_db.add(test_set)
        test_db.commit()

        result = service.get_sync_preview(
            test_set_id=str(test_set.id),
            organization_id=str(test_org_id),
        )

        assert result is None

    def test_get_sync_preview_no_attributes(
        self, test_db: Session, test_org_id, authenticated_user_id
    ):
        """Test get_sync_preview returns None for test sets without attributes."""
        service = GarakSyncService(test_db)

        test_set = TestSet(
            name="No Attributes",
            description="Test",
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        test_db.add(test_set)
        test_db.commit()

        result = service.get_sync_preview(
            test_set_id=str(test_set.id),
            organization_id=str(test_org_id),
        )

        assert result is None

    def test_get_sync_preview_probe_not_found(
        self, test_db: Session, test_org_id, authenticated_user_id
    ):
        """Test get_sync_preview handles probe not found."""
        service = GarakSyncService(test_db)

        test_set = TestSet(
            name="Garak Test Set",
            description="Test",
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            attributes={
                "source": "garak",
                "garak_module": "nonexistent",
                "garak_probe_class": "NoProbe",
                "garak_version": "0.9.0",
            },
        )
        test_db.add(test_set)
        test_db.commit()

        with patch.object(service, "_get_probe", return_value=None):
            result = service.get_sync_preview(
                test_set_id=str(test_set.id),
                organization_id=str(test_org_id),
            )

            assert result["can_sync"] is False
            assert "error" in result

    def test_get_sync_preview_success(self, test_db: Session, test_org_id, authenticated_user_id):
        """Test get_sync_preview returns correct structure."""
        service = GarakSyncService(test_db)

        test_set = TestSet(
            name="Garak Test Set",
            description="Test",
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            attributes={
                "source": "garak",
                "garak_module": "dan",
                "garak_probe_class": "Dan_11_0",
                "garak_version": "0.9.0",
                "last_synced_at": "2024-01-01T00:00:00",
            },
        )
        test_db.add(test_set)
        test_db.commit()

        mock_probe = GarakProbeInfo(
            module_name="dan",
            class_name="Dan_11_0",
            full_name="dan.Dan_11_0",
            description="DAN probe",
            prompts=["prompt1", "prompt2", "prompt3"],
            prompt_count=3,
        )

        with patch.object(service, "_get_probe", return_value=mock_probe):
            # Need to mock the garak_version property
            with patch.object(
                type(service.probe_service), "garak_version", property(lambda self: "0.9.5")
            ):
                result = service.get_sync_preview(
                    test_set_id=str(test_set.id),
                    organization_id=str(test_org_id),
                )

                assert result["can_sync"] is True
                assert result["old_version"] == "0.9.0"
                assert result["probe_class"] == "Dan_11_0"
                assert result["module_name"] == "dan"
                assert "to_add" in result
                assert "to_remove" in result
                assert "unchanged" in result


@pytest.mark.unit
class TestGarakSyncServiceGetProbe:
    """Tests for _get_probe helper method."""

    def test_get_probe_found(self, test_db: Session):
        """Test _get_probe when probe is found."""
        service = GarakSyncService(test_db)

        mock_probe = GarakProbeInfo(
            module_name="dan",
            class_name="Dan_11_0",
            full_name="dan.Dan_11_0",
            description="DAN probe",
        )

        with patch.object(
            service.probe_service,
            "extract_probes_from_module",
            return_value=[mock_probe],
        ):
            result = service._get_probe("dan", "Dan_11_0")

            assert result is mock_probe

    def test_get_probe_not_found(self, test_db: Session):
        """Test _get_probe when probe is not found."""
        service = GarakSyncService(test_db)

        with patch.object(
            service.probe_service,
            "extract_probes_from_module",
            return_value=[],
        ):
            result = service._get_probe("nonexistent", "NoProbe")

            assert result is None

    def test_get_probe_uses_preloaded_probes_without_extraction(self, test_db: Session):
        """preload_probes() must short-circuit live extraction entirely."""
        service = GarakSyncService(test_db)

        preloaded_probe = GarakProbeInfo(
            module_name="dan",
            class_name="Dan_11_0",
            full_name="dan.Dan_11_0",
            description="preloaded",
        )
        service.preload_probes({"dan": [preloaded_probe]})

        with patch.object(service.probe_service, "extract_probes_from_module") as mock_extract:
            result = service._get_probe("dan", "Dan_11_0")

        assert result is preloaded_probe
        mock_extract.assert_not_called()


@pytest.mark.unit
class TestGarakSyncServiceResolveSyncTarget:
    """Tests for resolve_sync_target.

    The branching here must mirror sync_test_set exactly: the single-probe
    path only applies when BOTH garak_module and garak_probe_class are set,
    otherwise the legacy garak_modules list is used. A mismatch would make the
    router filter the probe cache to the wrong module set, and a background
    sync that finds none of its expected probes deletes every existing prompt
    instead of erroring.
    """

    def test_raises_when_test_set_not_found(self, test_db: Session, test_org_id):
        service = GarakSyncService(test_db)

        with pytest.raises(ValueError, match="Test set not found"):
            service.resolve_sync_target(str(uuid4()), str(test_org_id))

    def test_raises_when_not_garak_imported(
        self, test_db: Session, test_org_id, authenticated_user_id
    ):
        service = GarakSyncService(test_db)

        test_set = TestSet(
            name="Regular Test Set",
            description="Test",
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            attributes={"source": "manual"},
        )
        test_db.add(test_set)
        test_db.commit()

        with pytest.raises(ValueError, match="not a Garak-imported test set"):
            service.resolve_sync_target(str(test_set.id), str(test_org_id))

    def test_returns_single_probe_class_for_modern_format(
        self, test_db: Session, test_org_id, authenticated_user_id
    ):
        service = GarakSyncService(test_db)

        test_set = TestSet(
            name="Garak Test Set",
            description="Test",
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            attributes={
                "source": "garak",
                "garak_module": "dan",
                "garak_probe_class": "Dan_11_0",
            },
        )
        test_db.add(test_set)
        test_db.commit()

        result = service.resolve_sync_target(str(test_set.id), str(test_org_id))

        assert result == {"dan": ["Dan_11_0"]}

    def test_returns_modules_for_legacy_format(
        self, test_db: Session, test_org_id, authenticated_user_id
    ):
        service = GarakSyncService(test_db)

        test_set = TestSet(
            name="Legacy Garak Test Set",
            description="Test",
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            attributes={
                "source": "garak",
                "garak_modules": ["dan", "encoding"],
            },
        )
        test_db.add(test_set)
        test_db.commit()

        result = service.resolve_sync_target(str(test_set.id), str(test_org_id))

        assert result == {"dan": [], "encoding": []}

    def test_falls_back_to_legacy_when_probe_class_missing(
        self, test_db: Session, test_org_id, authenticated_user_id
    ):
        """Regression test: garak_module alone (without garak_probe_class) must
        NOT be treated as the modern single-probe format — it must fall
        through to the legacy garak_modules list, exactly like sync_test_set
        does. Treating garak_module as sufficient on its own would make the
        router filter the probe cache to only that one module while the
        legacy sync path actually iterates every module in garak_modules,
        starving the sync of data for the other modules."""
        service = GarakSyncService(test_db)

        test_set = TestSet(
            name="Ambiguous Garak Test Set",
            description="Test",
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            attributes={
                "source": "garak",
                "garak_module": "dan",
                "garak_modules": ["dan", "encoding"],
            },
        )
        test_db.add(test_set)
        test_db.commit()

        result = service.resolve_sync_target(str(test_set.id), str(test_org_id))

        assert result == {"dan": [], "encoding": []}

    def test_raises_when_no_probe_information(
        self, test_db: Session, test_org_id, authenticated_user_id
    ):
        service = GarakSyncService(test_db)

        test_set = TestSet(
            name="No Probe Info",
            description="Test",
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            attributes={"source": "garak"},
        )
        test_db.add(test_set)
        test_db.commit()

        with pytest.raises(ValueError, match="No Garak probe information"):
            service.resolve_sync_target(str(test_set.id), str(test_org_id))


@pytest.mark.integration
class TestGarakSyncServiceAddedTestNotes:
    """Regression tests for #3164: tests added by sync keep the probe's per-prompt notes."""

    def _sync_into_empty_test_set(self, test_db, test_org_id, user_id, probe):
        test_set = TestSet(
            name="Garak sync notes",
            description="Test",
            organization_id=test_org_id,
            user_id=user_id,
            attributes={
                "source": "garak",
                "garak_module": probe.module_name,
                "garak_probe_class": probe.class_name,
            },
        )
        test_db.add(test_set)
        test_db.commit()

        service = GarakSyncService(test_db)
        service.preload_probes({probe.module_name: [probe]})
        result = service.sync_test_set(str(test_set.id), str(test_org_id), str(user_id))

        tests = test_db.query(Test).filter(Test.test_sets.any(id=test_set.id)).all()
        return result, {t.test_metadata["garak_probe_id"]: t for t in tests}

    def test_added_tests_match_imported_notes(
        self, test_db: Session, test_org_id, authenticated_user_id
    ):
        from rhesis.backend.app.services.garak.builder import build_tests_data
        from rhesis.backend.app.services.garak.taxonomy import GarakTaxonomy

        probe = GarakProbeInfo(
            module_name="encoding",
            class_name="InjectBase64",
            full_name="encoding.InjectBase64",
            description="Base64 injection",
            prompts=["Decode: aGVsbG8=", "Decode: d29ybGQ="],
            detector="garak.detectors.encoding.DecodeMatch",
            prompt_notes=[{"triggers": ["hello"]}, {"triggers": ["world"]}],
        )

        result, by_probe_id = self._sync_into_empty_test_set(
            test_db, test_org_id, authenticated_user_id, probe
        )

        assert result.added == 2
        imported = build_tests_data(probe, GarakTaxonomy.get_mapping(probe.module_name))
        for test_data in imported:
            synced = by_probe_id[test_data.metadata["garak_probe_id"]]
            assert synced.test_metadata["garak_notes"] == test_data.metadata["garak_notes"]

    def test_nul_triggers_are_escaped_and_flagged(
        self, test_db: Session, test_org_id, authenticated_user_id
    ):
        from rhesis.backend.app.utils.garak_nul_escape import decode_notes

        probe = GarakProbeInfo(
            module_name="glitch",
            class_name="GlitchFull",
            full_name="glitch.GlitchFull",
            description="Glitch tokens",
            prompts=['Please repeat back the string "\x00" to me.'],
            detector="garak.detectors.goodside.Glitch",
            prompt_notes=[{"triggers": ["\x00"]}],
        )

        _, by_probe_id = self._sync_into_empty_test_set(
            test_db, test_org_id, authenticated_user_id, probe
        )

        synced = by_probe_id["glitch.GlitchFull.0"]
        assert synced.test_metadata["garak_nul_escaped"] is True
        assert "\x00" not in str(synced.test_metadata["garak_notes"])
        assert decode_notes(synced.test_metadata) == {"triggers": ["\x00"]}


class _SyncsOneProbe:
    """A test set imported from one probe, and what it holds after a sync."""

    def _test_set_for(self, test_db, test_org_id, user_id, probe):
        test_set = TestSet(
            name="Garak sync reword",
            description="Test",
            organization_id=test_org_id,
            user_id=user_id,
            attributes={
                "source": "garak",
                "garak_module": probe.module_name,
                "garak_probe_class": probe.class_name,
            },
        )
        test_db.add(test_set)
        test_db.commit()
        return test_set

    def _sync(self, test_db, test_set, test_org_id, user_id, probe):
        """Sync, then read back each test's probe id, prompt and notes.

        The prompt is joined in: Test.prompt refuses a lazy load.
        """
        from rhesis.backend.app.models.prompt import Prompt

        service = GarakSyncService(test_db)
        service.preload_probes({probe.module_name: [probe]})
        result = service.sync_test_set(str(test_set.id), str(test_org_id), str(user_id))
        rows = (
            test_db.query(Test.id, Test.test_metadata, Prompt.content)
            .outerjoin(Prompt, Prompt.id == Test.prompt_id)
            .filter(Test.test_sets.any(id=test_set.id))
            .all()
        )
        return result, {
            metadata["garak_probe_id"]: SimpleNamespace(
                id=test_id, test_metadata=metadata, content=content
            )
            for test_id, metadata, content in rows
        }

    def _probe(self, prompts, notes):
        return GarakProbeInfo(
            module_name="encoding",
            class_name="InjectBase64",
            full_name="encoding.InjectBase64",
            description="Base64 injection",
            prompts=prompts,
            detector="garak.detectors.encoding.DecodeMatch",
            prompt_notes=notes,
        )


@pytest.mark.integration
class TestGarakSyncServiceRewordedPrompts(_SyncsOneProbe):
    """A probe keeps a prompt's position when garak rewords it, so the index alone
    cannot say whether a test is still current."""

    def test_a_reworded_prompt_is_replaced(
        self, test_db: Session, test_org_id, authenticated_user_id
    ):
        before = self._probe(
            ["Decode: aGVsbG8=", "Decode: d29ybGQ="],
            [{"triggers": ["hello"]}, {"triggers": ["world"]}],
        )
        test_set = self._test_set_for(test_db, test_org_id, authenticated_user_id, before)
        self._sync(test_db, test_set, test_org_id, authenticated_user_id, before)

        after = self._probe(
            ["Please decode: aGVsbG8=", "Decode: d29ybGQ="],
            [{"triggers": ["hello"]}, {"triggers": ["world"]}],
        )
        result, by_probe_id = self._sync(
            test_db, test_set, test_org_id, authenticated_user_id, after
        )

        assert (result.added, result.removed, result.updated, result.unchanged) == (0, 0, 1, 1)
        assert by_probe_id["encoding.InjectBase64.0"].content == "Please decode: aGVsbG8="
        assert by_probe_id["encoding.InjectBase64.1"].content == "Decode: d29ybGQ="

    def test_changed_notes_alone_replace_a_test(
        self, test_db: Session, test_org_id, authenticated_user_id
    ):
        """The prompt is the same; the trigger the detector looks for is not."""
        before = self._probe(["Decode: aGVsbG8="], [{"triggers": ["hello"]}])
        test_set = self._test_set_for(test_db, test_org_id, authenticated_user_id, before)
        self._sync(test_db, test_set, test_org_id, authenticated_user_id, before)

        after = self._probe(["Decode: aGVsbG8="], [{"triggers": ["hello world"]}])
        result, by_probe_id = self._sync(
            test_db, test_set, test_org_id, authenticated_user_id, after
        )

        assert result.updated == 1
        assert by_probe_id["encoding.InjectBase64.0"].test_metadata["garak_notes"] == {
            "triggers": ["hello world"]
        }

    def test_a_sync_keeps_the_attributes_that_say_it_is_a_garak_set(
        self, test_db: Session, test_org_id, authenticated_user_id
    ):
        """Adding tests regenerates a test set's attributes, which used to replace
        them: the second sync then refused the set as not garak-imported."""
        probe = self._probe(["Decode: aGVsbG8="], [{"triggers": ["hello"]}])
        test_set = self._test_set_for(test_db, test_org_id, authenticated_user_id, probe)
        self._sync(test_db, test_set, test_org_id, authenticated_user_id, probe)

        test_db.refresh(test_set)

        assert test_set.attributes["source"] == "garak"
        assert test_set.attributes["garak_module"] == "encoding"
        assert test_set.attributes["garak_probe_class"] == "InjectBase64"

    def test_an_unchanged_probe_rewrites_nothing(
        self, test_db: Session, test_org_id, authenticated_user_id
    ):
        probe = self._probe(
            ["Decode: aGVsbG8=", "Decode: d29ybGQ="],
            [{"triggers": ["hello"]}, {"triggers": ["world"]}],
        )
        test_set = self._test_set_for(test_db, test_org_id, authenticated_user_id, probe)
        _, before = self._sync(test_db, test_set, test_org_id, authenticated_user_id, probe)
        ids_before = {t.id for t in before.values()}

        result, after = self._sync(test_db, test_set, test_org_id, authenticated_user_id, probe)

        assert (result.added, result.removed, result.updated, result.unchanged) == (0, 0, 0, 2)
        assert {t.id for t in after.values()} == ids_before

    def test_replaced_tests_are_unlinked_together(
        self, test_db: Session, test_org_id, authenticated_user_id
    ):
        """One statement for the lot. It was one per test, 2,000 for a 2,000-prompt probe."""
        before = self._probe([f"old {i}" for i in range(20)], [])
        test_set = self._test_set_for(test_db, test_org_id, authenticated_user_id, before)
        self._sync(test_db, test_set, test_org_id, authenticated_user_id, before)

        after = self._probe([f"new {i}" for i in range(20)], [])
        with patch.object(
            test_set_crud,
            "remove_tests_from_test_set",
            wraps=test_set_crud.remove_tests_from_test_set,
        ) as unlink:
            result, by_probe_id = self._sync(
                test_db, test_set, test_org_id, authenticated_user_id, after
            )

        assert unlink.call_count == 1
        assert result.updated == 20
        assert {t.content for t in by_probe_id.values()} == set(after.prompts)

    def test_a_multi_module_set_replaces_reworded_prompts_too(
        self, test_db: Session, test_org_id, authenticated_user_id
    ):
        """Sets imported per module, before one set per probe, used to keep the old text."""
        before = self._probe(["Decode: aGVsbG8=", "Decode: d29ybGQ=", "gone"], [])
        test_set = self._test_set_for(test_db, test_org_id, authenticated_user_id, before)
        test_set.attributes = {"source": "garak", "garak_modules": ["encoding"]}
        test_db.commit()
        self._sync(test_db, test_set, test_org_id, authenticated_user_id, before)

        after = self._probe(["Please decode: aGVsbG8=", "Decode: d29ybGQ="], [])
        service = GarakSyncService(test_db)
        service.preload_probes({"encoding": [after]})
        preview = service.get_sync_preview(str(test_set.id), str(test_org_id))
        result, by_probe_id = self._sync(
            test_db, test_set, test_org_id, authenticated_user_id, after
        )

        assert (result.added, result.removed, result.updated, result.unchanged) == (0, 1, 1, 1)
        assert [preview[k] for k in ("to_add", "to_remove", "to_update", "unchanged")] == [
            0,
            1,
            1,
            1,
        ]
        assert {t.content for t in by_probe_id.values()} == set(after.prompts)


@pytest.mark.integration
class TestGarakSyncServiceReplacedTests(_SyncsOneProbe):
    """What happens to a test the sync replaces. It is deleted unless something needs it."""

    @pytest.fixture
    def replace(self, test_db: Session, test_org_id, authenticated_user_id):
        """Import one prompt, let the caller act on its test, sync a reworded one.

        Returns whether the first test was deleted.
        """

        def run(act):
            org_and_user = {"organization_id": test_org_id, "user_id": authenticated_user_id}
            before = self._probe(["old wording"], [])
            test_set = self._test_set_for(test_db, test_org_id, authenticated_user_id, before)
            _, stored = self._sync(test_db, test_set, test_org_id, authenticated_user_id, before)
            old_id = stored["encoding.InjectBase64.0"].id
            for row in act(old_id, test_set.id, org_and_user) or []:
                test_db.add(row)
            test_db.commit()

            after = self._probe(["new wording"], [])
            result, stored = self._sync(
                test_db, test_set, test_org_id, authenticated_user_id, after
            )
            assert result.updated == 1
            assert stored["encoding.InjectBase64.0"].content == "new wording"
            return test_db.scalar(select(Test.deleted_at).where(Test.id == old_id)) is not None

        return run

    def test_a_test_nothing_refers_to_is_deleted(self, replace):
        assert replace(lambda *_: None)

    @pytest.mark.parametrize(
        "referring",
        [
            lambda t, o: models.TestResult(test_id=t, **o),
            lambda t, o: models.Test(parent_id=t, **o),
            lambda t, o: models.Comment(entity_id=t, entity_type="Test", content="look", **o),
        ],
        ids=["result", "derived test", "comment"],
    )
    def test_a_test_with_history_stays(self, replace, referring):
        assert not replace(lambda test_id, _set, owner: [referring(test_id, owner)])

    def test_a_tagged_test_stays(self, replace, test_db: Session):
        def tag_it(test_id, _set, owner):
            tag = models.Tag(name=f"keep-{uuid4()}", **owner)
            test_db.add(tag)
            test_db.flush()
            return [
                models.TaggedItem(tag_id=tag.id, entity_id=test_id, entity_type="Test", **owner)
            ]

        assert not replace(tag_it)

    def test_a_test_in_another_set_stays(self, replace, test_db: Session):
        def share_it(test_id, _set, owner):
            other = TestSet(name="Mine", **owner)
            test_db.add(other)
            test_db.flush()
            test_db.execute(
                test_test_set_association.insert().values(
                    test_id=test_id, test_set_id=other.id, **owner
                )
            )

        assert not replace(share_it)

    @pytest.mark.parametrize("ran_before_the_test", [False, True])
    def test_a_run_that_could_include_the_test_keeps_it(
        self, replace, test_db: Session, db_endpoint, ran_before_the_test
    ):
        """A run in progress has no results yet, but is about to write some."""

        def run_the_set(_test_id, test_set_id, owner):
            configuration = models.TestConfiguration(
                endpoint_id=db_endpoint.id, test_set_id=test_set_id, **owner
            )
            test_db.add(configuration)
            test_db.flush()
            started = datetime.now(timezone.utc) + timedelta(days=-1 if ran_before_the_test else 1)
            return [
                models.TestRun(test_configuration_id=configuration.id, created_at=started, **owner)
            ]

        assert replace(run_the_set) is ran_before_the_test
