from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any, AsyncGenerator, Callable, Dict, List, Optional, Union

from jinja2 import Environment, FileSystemLoader, Template
from pydantic import AliasChoices, BaseModel, ConfigDict, Field

from rhesis.sdk.entities.test import TestConfiguration
from rhesis.sdk.entities.test_set import TestSet
from rhesis.sdk.enums import TestType
from rhesis.sdk.models import get_model
from rhesis.sdk.models.base import BaseLLM, ModelCallRefused
from rhesis.sdk.synthesizers.source_grounding import (
    SourceGrounding,
    TestGenerationError,
    fails_every_call,
)
from rhesis.sdk.synthesizers.utils import (
    canonical_requirement,
    create_test_set,
    multi_turn_config_problem,
    stamp_multi_turn,
)

if TYPE_CHECKING:
    from rhesis.sdk.services.chunker import ChunkingStrategy
    from rhesis.sdk.services.extractor import SourceSpecification

logger = logging.getLogger(__name__)

# A batch failing this many times in a row (bad/error LLM response) gives up
# on that batch rather than retrying forever.
_MAX_BATCH_RETRIES = 3


class GenerationConfig(BaseModel):
    """Configuration for multi-turn test generation.

    The plural names are canonical. The singular spellings are accepted as aliases
    because they were the shape callers used before, and silently dropping them meant
    generating against the default requirements instead of the requested ones.
    Anything else unknown is rejected rather than ignored, so the next typo in a field
    name surfaces at construction instead of as quietly mis-attributed tests.
    """

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    generation_prompt: str
    requirements: Optional[list[str]] = Field(
        default=None, validation_alias=AliasChoices("requirements", "requirement")
    )
    # Requirement name -> what it requires (e.g. its acceptance criteria).
    requirement_descriptions: Optional[dict[str, str]] = None
    categories: Optional[list[str]] = Field(
        default=None, validation_alias=AliasChoices("categories", "category")
    )
    topics: Optional[list[str]] = Field(
        default=None, validation_alias=AliasChoices("topics", "topic")
    )
    additional_context: Optional[str] = None


class Test(BaseModel):
    test_configuration: TestConfiguration
    requirement: str
    category: str
    topic: str
    # Note: test_type is NOT included in the schema sent to the LLM
    # It will be added programmatically after generation


class Tests(BaseModel):
    tests: List[Test]


# Flat schema for LLM batch generation (easier for the model to produce).
# Repacked to nested Test structure after generation.
class FlatTest(BaseModel):
    test_configuration_goal: str
    test_configuration_instructions: str
    test_configuration_restrictions: str
    test_configuration_scenario: str
    test_configuration_min_turns: int = Field(ge=1, le=50)
    test_configuration_max_turns: int = Field(ge=1, le=50)
    requirement: str
    category: str
    topic: str


class FlatTests(BaseModel):
    tests: List[FlatTest]


class MultiTurnSynthesizer(SourceGrounding):
    prompt_template_file: str = "base.jinja"

    def __init__(
        self,
        config: GenerationConfig,
        model: Optional[Union[str, BaseLLM]] = None,
        batch_size: int = 10,
        harmful: bool = False,
        sources: Optional[List[SourceSpecification]] = None,
        chunking_strategy: Optional[ChunkingStrategy] = None,
    ):
        """
        Args:
            config: What to generate.
            model: The model to use for generation.
            batch_size: Maximum number of tests to generate in a single LLM call.
            harmful: If True, generate adversarial tests.
            sources: Optional documents to base the tests on.
            chunking_strategy: How to split ``sources`` (default: RecursiveChunker).
        """
        self.config = config
        self.sources = sources
        self.chunker = chunking_strategy
        self.batch_size = batch_size
        self.harmful = harmful
        self.last_error: Optional[str] = None
        self.last_exception: Optional[Exception] = None

        if isinstance(model, str) or model is None:
            self.model = get_model(model)
        else:
            self.model = model

    def load_prompt_template(self, prompt_template_file: str) -> "Template":
        """Load prompt template from assets or use custom prompt."""
        templates_path = Path(__file__).parent / "templates"
        environment = Environment(loader=FileSystemLoader(templates_path))
        template = environment.get_template(prompt_template_file)
        return template

    def _flat_test_to_nested(self, flat: Dict[str, Any]) -> Dict[str, Any]:
        """Repack a flat test dict (LLM output) into the nested Test structure."""
        config: Dict[str, Any] = {
            "goal": flat["test_configuration_goal"],
            "instructions": flat["test_configuration_instructions"],
            "restrictions": flat["test_configuration_restrictions"],
            "scenario": flat["test_configuration_scenario"],
        }
        min_turns = flat.get("test_configuration_min_turns")
        max_turns = flat.get("test_configuration_max_turns")
        if min_turns is not None:
            config["min_turns"] = int(min_turns)
        if max_turns is not None:
            config["max_turns"] = int(max_turns)
        return {
            "test_configuration": config,
            "requirement": flat["requirement"],
            "category": flat["category"],
            "topic": flat["topic"],
        }

    def _canonical_requirement(self, value: Any) -> Optional[str]:
        """Map an LLM-emitted requirement onto the configured set (see canonical_requirement)."""
        return canonical_requirement(value, self.config.requirements)

    def _validated_tests(self, flat_tests: List[Dict[str, Any]]) -> List[dict]:
        """Repack flat LLM tests, dropping any the platform would not save.

        A test is dropped when its requirement was not requested or its configuration
        breaks the rules a saved multi-turn test must meet. The caller asks for more
        while a batch is short, so a dropped test is replaced rather than lost.
        """
        tests: List[dict] = []
        dropped: List[str] = []
        unsavable: List[str] = []
        for flat in flat_tests:
            nested = self._flat_test_to_nested(flat)
            requirement = self._canonical_requirement(nested["requirement"])
            if requirement is None:
                dropped.append(str(nested["requirement"]))
                continue
            problem = multi_turn_config_problem(nested["test_configuration"])
            if problem:
                unsavable.append(problem)
                continue
            nested["requirement"] = requirement
            tests.append(
                {
                    **nested,
                    "test_type": TestType.MULTI_TURN.value,
                    "metadata": {"generated_by": self._get_synthesizer_name()},
                }
            )

        # Kept as the reason if every batch ends up empty.
        if unsavable:
            self.last_error = f"tests could not be saved: {', '.join(sorted(set(unsavable)))}"
        if dropped:
            self.last_error = (
                f"tests named requirements outside {', '.join(self.config.requirements or [])}: "
                f"{', '.join(sorted(set(dropped)))}"
            )
            logger.warning(
                "[MultiTurnSynthesizer] Dropped %d test(s) with a requirement outside "
                "the requested set %s: %s",
                len(dropped),
                self.config.requirements,
                sorted(set(dropped)),
            )
        if unsavable:
            logger.warning(
                "[MultiTurnSynthesizer] Dropped %d test(s) the platform would not save: %s",
                len(unsavable),
                sorted(set(unsavable)),
            )
        return tests

    def _render_prompt(self, num_tests: int, source: Optional[str] = None) -> str:
        return self.load_prompt_template(self.prompt_template_file).render(
            {
                "num_tests": num_tests,
                "harmful": self.harmful,
                "source": source,
                **self.config.model_dump(),
            }
        )

    def _generate_batch(
        self, num_tests: Optional[int] = None, source: Optional[str] = None
    ) -> List[dict]:
        """Generate a single batch of tests.

        Returns an empty list (rather than raising) when the model's
        response doesn't contain usable tests, so a single flaky call --
        e.g. Polyphemus responding with ``{"error": ...}`` while still
        scaling up from zero -- can be retried by the caller instead of
        crashing the whole generation run with a raw ``KeyError``.
        """
        prompt = self._render_prompt(num_tests or self.batch_size, source)

        # Use flat schema for LLM (easier to generate), then repack to nested
        response = self.model.generate(prompt, schema=FlatTests)

        if isinstance(response, dict) and "error" in response:
            self.last_error = str(response["error"])
            logger.error("[MultiTurnSynthesizer] LLM returned error: %s", self.last_error)
            return []

        if not isinstance(response, dict) or "tests" not in response:
            self.last_error = f"Unexpected response type: {type(response).__name__}"
            logger.error(
                "[MultiTurnSynthesizer] Unexpected response type=%s: %s",
                type(response).__name__,
                str(response)[:500],
            )
            return []

        return self._validated_tests(response["tests"])

    async def _stream_tests(
        self, num_tests: int, source: Optional[str] = None
    ) -> AsyncGenerator[Dict[str, Any], None]:
        """Yield at most *num_tests* tests from one prompt."""
        from rhesis.sdk.synthesizers.streaming import IncrementalJsonArrayParser

        parser = IncrementalJsonArrayParser()
        yielded = 0
        # Read to the end even when there are enough tests: usage comes last.
        async for chunk in self.model.generate_stream(
            prompt=self._render_prompt(num_tests, source), schema=FlatTests
        ):
            for flat in parser.feed(chunk):
                for test in self._validated_tests([flat]):
                    if yielded < num_tests:
                        yielded += 1
                        yield test

    def _generate_without_sources(
        self,
        num_tests: int = 5,
        on_progress: Optional[Callable[[int, int], None]] = None,
        source: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Generate tests in batches, returning fewer when some batches keep failing."""
        full_batches, rest = divmod(num_tests, self.batch_size)
        batch_sizes = [self.batch_size] * full_batches + ([rest] if rest else [])

        all_tests: List[dict] = []
        for batch_index, batch_size in enumerate(batch_sizes):
            # Retry while the batch is short, not only when it is empty: validation
            # drops tests whose requirement was never requested, and accepting the
            # gap would silently return fewer tests than the caller asked for.
            batch_tests: List[dict] = []
            stop = False
            for attempt in range(1, _MAX_BATCH_RETRIES + 1):
                try:
                    batch_tests.extend(self._generate_batch(batch_size, source))
                except Exception as e:
                    self.last_error, self.last_exception = str(e), e
                    logger.exception("[MultiTurnSynthesizer] Batch %d failed", batch_index + 1)
                    stop = fails_every_call(e)
                    # A throttled call already waited and tried again.
                    if stop or isinstance(e, ModelCallRefused):
                        break
                if len(batch_tests) >= batch_size:
                    break
                logger.warning(
                    "[MultiTurnSynthesizer] Batch %d/%d attempt %d/%d produced %d of "
                    "%d usable tests (%s), retrying",
                    batch_index + 1,
                    len(batch_sizes),
                    attempt,
                    _MAX_BATCH_RETRIES,
                    len(batch_tests),
                    batch_size,
                    self.last_error,
                )
            all_tests.extend(batch_tests[:batch_size])
            if on_progress:
                on_progress(len(all_tests), num_tests)
            if stop:
                break

        if not all_tests:
            raise self._no_tests_error()
        return all_tests

    def generate(
        self,
        num_tests: int = 5,
        on_progress: Optional[Callable[[int, int], None]] = None,
    ) -> TestSet:
        self.last_error = self.last_exception = None
        source_metadata: Dict[str, Any] = {}
        try:
            if not self.sources:
                all_tests = self._generate_without_sources(num_tests, on_progress=on_progress)
            else:
                all_tests, source_metadata = self._generate_with_sources(
                    num_tests, on_progress=on_progress
                )
        except TestGenerationError as e:
            # Callers tell a refused call or a provider error by its own type.
            if e.__cause__ is not None:
                raise e.__cause__ from e.__cause__.__cause__
            raise

        if len(all_tests) < num_tests:
            logger.warning(
                "[MultiTurnSynthesizer] Generated %d of %d requested tests after "
                "%d retries per batch",
                len(all_tests),
                num_tests,
                _MAX_BATCH_RETRIES,
            )

        test_set = create_test_set(
            tests=all_tests,
            model=self.model,
            synthesizer_name=self._get_synthesizer_name(),
            batch_size=self.batch_size,
            num_tests=len(all_tests),
            requested_tests=num_tests,
            generation_prompt=self.config.generation_prompt,
            **source_metadata,
        )

        return stamp_multi_turn(test_set)
