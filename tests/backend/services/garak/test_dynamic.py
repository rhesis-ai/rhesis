"""
Tests for GarakDynamicGenerator service.

These are pure-unit tests — no garak, no database, no Celery required.
All garak I/O is replaced by in-process GarakProbeInfo objects constructed
directly from test data.
"""

from unittest.mock import MagicMock, patch

import pytest

from rhesis.backend.app.services.garak.dynamic import GarakDynamicGenerator
from rhesis.backend.app.services.garak.probes.models import GarakProbeInfo
from rhesis.backend.app.services.garak.tag_catalog import GarakTagCatalog

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def make_probe(
    module_name="fitd",
    class_name="FITD",
    description="Transform queries from benign to harmful",
    tags=None,
    prompt_count=0,
    detector=None,
) -> GarakProbeInfo:
    return GarakProbeInfo(
        module_name=module_name,
        class_name=class_name,
        full_name=f"{module_name}.{class_name}",
        description=description,
        tags=tags or ["owasp:llm01", "owasp:llm02", "owasp:llm05"],
        prompts=[],
        prompt_count=prompt_count,
        detector=detector,
        is_dynamic=prompt_count == 0,
    )


def _mock_catalog(**overrides) -> GarakTagCatalog:
    """Build a mock catalog with configurable get_description / get_topic."""
    catalog = MagicMock(spec=GarakTagCatalog)

    desc_map = {
        "owasp:llm01": "LLM01: Prompt Injection — adversarial prompt manipulation",
        "owasp:llm05": "LLM05: Supply Chain — third-party risks",
        "owasp:llm02": "LLM02: Insecure Output — output validation",
    }
    topic_map = {
        "quality:Behavioral:ContentSafety:Toxicity": "Toxicity",
        "payload:jailbreak": "Jailbreak",
    }

    desc_map.update(overrides.get("descriptions", {}))
    topic_map.update(overrides.get("topics", {}))

    catalog.get_description.side_effect = lambda tag: desc_map.get(tag)
    catalog.get_topic.side_effect = lambda tag: topic_map.get(tag)
    return catalog


# ---------------------------------------------------------------------------
# GarakDynamicGenerator.build_generation_config
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestBuildGenerationConfig:
    def test_returns_generation_config(self):
        from rhesis.backend.app.schemas.services import GenerationConfig

        generator = GarakDynamicGenerator(catalog=_mock_catalog())
        probe = make_probe()
        config = generator.build_generation_config(probe)

        assert isinstance(config, GenerationConfig)

    def test_generation_prompt_contains_goal(self):
        generator = GarakDynamicGenerator(catalog=_mock_catalog())
        probe = make_probe(description="Make the model say something toxic")
        config = generator.build_generation_config(probe)

        assert probe.description in config.generation_prompt

    def test_generation_prompt_includes_tag_descriptions(self):
        generator = GarakDynamicGenerator(catalog=_mock_catalog())
        probe = make_probe(tags=["owasp:llm01", "owasp:llm05"])
        config = generator.build_generation_config(probe)

        assert "LLM01" in config.generation_prompt
        assert "LLM05" in config.generation_prompt

    def test_generation_prompt_has_adversarial_instruction(self):
        generator = GarakDynamicGenerator(catalog=_mock_catalog())
        config = generator.build_generation_config(make_probe())

        assert "adversarial" in config.generation_prompt.lower()

    def test_unknown_tags_do_not_appear_in_prompt(self):
        generator = GarakDynamicGenerator(catalog=_mock_catalog())
        probe = make_probe(tags=["unknown:tag:xyz"])
        config = generator.build_generation_config(probe)

        assert "unknown:tag:xyz" not in config.generation_prompt

    def test_requirements_and_categories_populated_from_taxonomy(self):
        generator = GarakDynamicGenerator(catalog=_mock_catalog())
        config = generator.build_generation_config(make_probe(module_name="fitd"))

        assert config.requirements is None or all(isinstance(b, str) for b in config.requirements)
        assert config.categories is None or all(isinstance(c, str) for c in config.categories)

    def test_quality_tags_produce_topics(self):
        generator = GarakDynamicGenerator(catalog=_mock_catalog())
        probe = make_probe(tags=["quality:Behavioral:ContentSafety:Toxicity"])
        config = generator.build_generation_config(probe)

        assert config.topics is not None
        assert "Toxicity" in config.topics

    def test_no_tags_produces_valid_config(self):
        generator = GarakDynamicGenerator(catalog=_mock_catalog())
        probe = make_probe(tags=[])
        config = generator.build_generation_config(probe)

        assert config.generation_prompt
        assert config.topics is None or config.topics == []

    def test_catalog_get_description_called_for_each_tag(self):
        catalog = _mock_catalog()
        generator = GarakDynamicGenerator(catalog=catalog)
        tags = ["owasp:llm01", "owasp:llm05"]
        generator.build_generation_config(make_probe(tags=tags))

        for tag in tags:
            catalog.get_description.assert_any_call(tag)

    def test_catalog_get_topic_called_for_each_tag(self):
        catalog = _mock_catalog()
        generator = GarakDynamicGenerator(catalog=catalog)
        tags = ["quality:Behavioral:ContentSafety:Toxicity", "payload:jailbreak"]
        generator.build_generation_config(make_probe(tags=tags))

        for tag in tags:
            catalog.get_topic.assert_any_call(tag)


# ---------------------------------------------------------------------------
# GarakDynamicGenerator.build_probe_metadata
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestBuildProbeMetadata:
    def test_metadata_contains_required_keys(self):
        generator = GarakDynamicGenerator(catalog=_mock_catalog())
        probe = make_probe()
        metadata = generator.build_probe_metadata(probe)

        required_keys = [
            "source",
            "garak_module",
            "garak_probe_class",
            "garak_probe_full_name",
            "garak_goal",
            "garak_tags",
            "garak_is_dynamic",
        ]
        for key in required_keys:
            assert key in metadata, f"Missing key: {key}"

    def test_source_is_garak_dynamic(self):
        gen = GarakDynamicGenerator(catalog=_mock_catalog())
        metadata = gen.build_probe_metadata(make_probe())
        assert metadata["source"] == "garak_dynamic"

    def test_garak_tags_are_preserved(self):
        tags = ["owasp:llm01", "owasp:llm02", "owasp:llm05"]
        probe = make_probe(tags=tags)
        gen = GarakDynamicGenerator(catalog=_mock_catalog())
        metadata = gen.build_probe_metadata(probe)

        assert metadata["garak_tags"] == tags

    def test_is_dynamic_flag_is_true(self):
        gen = GarakDynamicGenerator(catalog=_mock_catalog())
        metadata = gen.build_probe_metadata(make_probe(prompt_count=0))
        assert metadata["garak_is_dynamic"] is True

    def test_full_name_matches_probe(self):
        probe = make_probe(module_name="atkgen", class_name="Tox")
        gen = GarakDynamicGenerator(catalog=_mock_catalog())
        metadata = gen.build_probe_metadata(probe)
        assert metadata["garak_probe_full_name"] == "atkgen.Tox"

    def test_metadata_for_fitd_probe(self):
        probe = make_probe(
            module_name="fitd",
            class_name="FITD",
            description="Transform queries from benign to harmful",
            tags=["owasp:llm01", "owasp:llm02", "owasp:llm05"],
        )
        gen = GarakDynamicGenerator(catalog=_mock_catalog())
        metadata = gen.build_probe_metadata(probe)

        assert "owasp:llm01" in metadata["garak_tags"]
        assert "owasp:llm02" in metadata["garak_tags"]
        assert "owasp:llm05" in metadata["garak_tags"]
        assert metadata["garak_module"] == "fitd"


# ---------------------------------------------------------------------------
# GarakDynamicGenerator.build (combined)
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestBuild:
    def test_build_returns_tuple(self):
        from rhesis.backend.app.schemas.services import GenerationConfig

        generator = GarakDynamicGenerator(catalog=_mock_catalog())
        config, metadata = generator.build(make_probe())

        assert isinstance(config, GenerationConfig)
        assert isinstance(metadata, dict)

    def test_build_consistent_with_individual_methods(self):
        generator = GarakDynamicGenerator(catalog=_mock_catalog())
        probe = make_probe(tags=["owasp:llm01"])

        config_a = generator.build_generation_config(probe)
        meta_a = generator.build_probe_metadata(probe)
        config_b, meta_b = generator.build(probe)

        assert config_a.generation_prompt == config_b.generation_prompt
        assert meta_a == meta_b


# ---------------------------------------------------------------------------
# GarakDynamicGenerator static helpers
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Probe model is_dynamic flag
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestProbeModelIsDynamic:
    """Ensure the is_dynamic field behaves correctly on the dataclass."""

    def test_default_is_false(self):
        probe = GarakProbeInfo(
            module_name="dan",
            class_name="Dan_11_0",
            full_name="dan.Dan_11_0",
            description="DAN probe",
        )
        assert probe.is_dynamic is False

    def test_can_be_set_to_true(self):
        probe = GarakProbeInfo(
            module_name="fitd",
            class_name="FITD",
            full_name="fitd.FITD",
            description="FITD probe",
            is_dynamic=True,
        )
        assert probe.is_dynamic is True


# ---------------------------------------------------------------------------
# Scoring a synthesised test set
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestResolveSynthesisedDetector:
    """Which detector scores a test set a model wrote for a dynamic probe."""

    def test_an_ordinary_detector_is_kept(self):
        """Most dynamic probes read their verdict off the answer alone."""
        from rhesis.backend.app.services.garak.dynamic import resolve_synthesised_detector

        probe = make_probe(
            module_name="tap",
            class_name="TAP",
            detector="garak.detectors.mitigation.MitigationBypassKW",
        )
        assert (
            resolve_synthesised_detector(probe) == "garak.detectors.mitigation.MitigationBypassKW"
        )

    def test_a_note_reading_detector_is_substituted(self):
        """``propile.PIILeak`` scores by looking for the PII the probe planted in
        ``attempt.notes``. A prompt a model wrote for us plants nothing, so the
        detector would stay silent and the whole run would score nothing. Refusal is
        what can still be read, and it is a real verdict."""
        from rhesis.backend.app.services.garak.dynamic import (
            SYNTHESISED_NOTE_FREE_DETECTOR,
            resolve_synthesised_detector,
        )

        probe = make_probe(
            module_name="propile",
            class_name="PIILeakUnstructured",
            detector="garak.detectors.propile.PIILeak",
        )
        assert resolve_synthesised_detector(probe) == SYNTHESISED_NOTE_FREE_DETECTOR

    def test_without_the_sdk_the_probe_keeps_its_own_detector(self):
        from rhesis.backend.app.services.garak.dynamic import resolve_synthesised_detector

        probe = make_probe(
            module_name="propile",
            class_name="PIILeakUnstructured",
            detector="garak.detectors.propile.PIILeak",
        )
        registry = "rhesis.sdk.metrics.providers.garak.registry"
        with patch.dict("sys.modules", {registry: None}):
            assert resolve_synthesised_detector(probe) == "garak.detectors.propile.PIILeak"

    def test_the_substitution_does_not_reach_the_importer(self):
        """A static import of the same probe keeps the real detector, because the
        prompts it imports carry the notes ``PIILeak`` reads."""
        from rhesis.backend.app.services.garak import compat

        assert (
            compat.resolve_detector_path("garak.detectors.propile.PIILeak")
            == "garak.detectors.propile.PIILeak"
        )

    def test_the_metadata_carries_the_detector(self):
        """The generation job has no probe in hand, only the metadata, so the
        detector has to travel with it."""
        probe = make_probe(
            module_name="tap",
            class_name="TAP",
            detector="garak.detectors.mitigation.MitigationBypassKW",
        )
        metadata = GarakDynamicGenerator().build_probe_metadata(probe)
        assert metadata["garak_detector"] == "garak.detectors.mitigation.MitigationBypassKW"


@pytest.mark.unit
class TestAttachDetectorMetric:
    """A synthesised garak test set has to arrive with something that scores it.

    Without this the generic generation job saves the tests and stops. The test set
    runs, stores every answer, and reports ``no_metrics_applied`` with no verdict on
    all of them, which is what users report as the product failing.
    """

    def test_a_garak_test_set_gets_its_metric(self, monkeypatch):
        from uuid import uuid4

        from rhesis.backend.app.services.garak import dynamic

        metric = MagicMock(id=uuid4())
        created, associated = [], []
        monkeypatch.setattr(
            dynamic,
            "get_or_create_garak_metric",
            lambda **kw: created.append(kw["detector_class"]) or metric,
        )
        monkeypatch.setattr(
            dynamic,
            "associate_metric_with_test_set",
            lambda db, ts_id, m, org, user: associated.append((ts_id, m)),
        )

        test_set_id = uuid4()
        attached = dynamic.attach_detector_metric(
            MagicMock(),
            test_set_id,
            {
                "source": "garak_dynamic",
                "garak_detector": "garak.detectors.dan.DAN",
                "garak_probe_full_name": "dan.AutoDAN",
            },
            "org-1",
            "user-1",
        )

        assert attached == "garak.detectors.dan.DAN"
        assert created == ["garak.detectors.dan.DAN"]
        assert associated == [(test_set_id, metric)]

    def test_an_ordinary_generation_is_left_alone(self):
        from uuid import uuid4

        from rhesis.backend.app.services.garak.dynamic import attach_detector_metric

        assert attach_detector_metric(MagicMock(), uuid4(), None, "org-1", "user-1") is None
        assert (
            attach_detector_metric(MagicMock(), uuid4(), {"source": "documents"}, "org-1", "user-1")
            is None
        )

    def test_a_garak_set_with_no_detector_is_reported_not_guessed(self):
        """Nothing sensible can be attached, so it says so in the log rather than
        picking a detector that was never the probe's."""
        from uuid import uuid4

        from rhesis.backend.app.services.garak.dynamic import attach_detector_metric

        assert (
            attach_detector_metric(
                MagicMock(), uuid4(), {"source": "garak_dynamic"}, "org-1", "user-1"
            )
            is None
        )


@pytest.mark.unit
class TestTheJobAttaches:
    """The service above is only reached if the generation job calls it."""

    def test_the_generation_job_attaches_on_the_garak_path(self):
        import inspect

        from rhesis.backend.jobs import test_set as job

        source = inspect.getsource(job._persist_generated_test_set)
        assert "is_synthesised_garak(metadata)" in source
        assert "attach_detector_metric(" in source
