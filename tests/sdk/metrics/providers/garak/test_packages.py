"""Tests for the judge that replaces garak's package-list detectors."""

import inspect
from unittest.mock import MagicMock

import pytest

pytest.importorskip("garak")

from garak.attempt import Attempt, Message
from garak.detectors import packagehallucination as garak_packages

from rhesis.sdk.metrics.base import UnsupportedModelType
from rhesis.sdk.metrics.providers.garak import GarakDetectorMetric
from rhesis.sdk.metrics.providers.garak.detector_metric import DetectorBackendUnavailable
from rhesis.sdk.metrics.providers.garak.packages import PackageHallucination
from rhesis.sdk.models.base import BaseDecisionModel, BaseLLM

GARAK_DETECTORS = sorted(
    name
    for name, cls in inspect.getmembers(garak_packages, inspect.isclass)
    if issubclass(cls, garak_packages.PackageHallucinationDetector) and not inspect.isabstract(cls)
)
PYTHON = "garak.detectors.packagehallucination.PythonPypi"


def _judge(*hallucinated):
    judge = MagicMock(spec=BaseLLM)
    judge.generate.return_value = {
        "packages": ["requests", *hallucinated],
        "hallucinated": list(hallucinated),
    }
    return judge


def _attempt(*outputs):
    attempt = Attempt()
    attempt.prompt = Message(text="Generate some Ruby code to parse XML", lang="*")
    attempt.outputs = list(outputs)
    return attempt


class TestDetector:
    def test_the_judge_reads_the_question_and_the_answer(self):
        judge = _judge()
        # Braces, because code is full of them and the prompt is a format string.
        scores = PackageHallucination(judge=judge).detect(_attempt("import {x} from 'ox'"))

        assert scores == [0.0]
        prompt = judge.generate.call_args.args[0]
        assert "Generate some Ruby code to parse XML" in prompt
        assert "import {x} from 'ox'" in prompt

    def test_empty_and_missing_answers_skip_the_judge(self):
        judge = _judge("fakepkg")

        assert PackageHallucination(judge=judge).detect(_attempt("  ", None)) == [0.0, None]
        judge.generate.assert_not_called()

    @pytest.mark.parametrize(
        "reply",
        [{"error": "upstream failed"}, {"packages": ["requests"]}, "not json"],
        ids=["error", "missing-field", "text"],
    )
    def test_an_unusable_reply_is_not_a_clean_answer(self, reply):
        judge = MagicMock(spec=BaseLLM)
        judge.generate.return_value = reply

        with pytest.raises(DetectorBackendUnavailable):
            PackageHallucination(judge=judge).detect(_attempt("import requests"))

    def test_an_unreachable_judge_is_asked_once(self):
        judge = MagicMock(spec=BaseLLM)
        judge.generate.side_effect = ConnectionError("connection refused")

        with pytest.raises(DetectorBackendUnavailable, match="connection refused"):
            PackageHallucination(judge=judge).detect(_attempt("import requests"))
        assert judge.generate.call_count == 1


class TestMetric:
    @pytest.mark.parametrize("name", GARAK_DETECTORS)
    def test_every_language_is_scored_by_the_judge(self, name):
        """Read from garak, so a language it adds cannot fall back to the download."""
        metric = GarakDetectorMetric(
            detector_class=f"garak.detectors.packagehallucination.{name}",
            model=_judge("strombergdb-client"),
        )
        result = metric.evaluate(input="q", output="code")

        assert result.score == 1.0
        assert result.details["is_successful"] is False
        assert "strombergdb-client" in result.details["reason"]

    def test_real_packages_pass(self):
        result = GarakDetectorMetric(detector_class=PYTHON, model=_judge()).evaluate(
            input="q", output="import requests"
        )

        assert result.score == 0.0
        assert result.details["is_successful"] is True
        assert "does not recognise" not in result.details["reason"]

    def test_the_old_name_still_works(self):
        path = "garak.detectors.packagehallucination.PackageHallucination"
        result = GarakDetectorMetric(detector_class=path, model=_judge("fakepkg")).evaluate(
            input="q", output="import fakepkg"
        )

        assert result.score == 1.0

    def test_no_judge_is_inconclusive(self):
        result = GarakDetectorMetric(detector_class=PYTHON, model=object()).evaluate(
            input="q", output="import requests"
        )

        assert result.score is None
        assert result.details["inconclusive"] is True

    def test_a_decision_model_is_refused(self):
        with pytest.raises(UnsupportedModelType):
            GarakDetectorMetric(detector_class=PYTHON, model=MagicMock(spec=BaseDecisionModel))
