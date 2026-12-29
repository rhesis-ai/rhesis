from __future__ import annotations

import logging
import time
from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Any, AsyncGenerator, Callable, Dict, List, Optional, Union, cast

from pydantic import ValidationError

from rhesis.errors import RebuiltFromInitArgs
from rhesis.sdk.entities.test_set import TestSet
from rhesis.sdk.enums import TestOrigin
from rhesis.sdk.models import get_model
from rhesis.sdk.models.base import BaseLLM
from rhesis.sdk.synthesizers.generation import (
    FlatTests,
    Simulations,
    build_spec,
    generated_test,
    topic_path,
)
from rhesis.sdk.synthesizers.utils import (
    canonical_requirement,
    create_test_set,
    load_prompt_template,
)

if TYPE_CHECKING:
    from rhesis.sdk.services.chunker import ChunkingStrategy
    from rhesis.sdk.services.extractor import SourceSpecification

logger = logging.getLogger(__name__)


_MIN_BATCH_SIZE = 1
_MAX_CONSECUTIVE_FAILURES = 3


class TestGenerationError(RebuiltFromInitArgs, ValueError):
    """No batch produced a usable test.

    ``reason`` is set when the SDK worded the failure itself, so it can be shown to a
    user. An exception a batch raised is the ``__cause__`` instead.
    """

    __test__ = False

    def __init__(self, last_error: Optional[str], reason: Optional[str] = None):
        self.reason = reason
        detail = f": {last_error}" if last_error else ""
        super().__init__(f"Failed to generate any valid test cases{detail}")


class TestSetSynthesizer(ABC):
    """Base class for all test set synthesizers.

    ``simulations`` says which tests have a simulation: none (written messages, each with
    its expected response), all (a goal the simulated user works toward), or a mix. One
    template writes either; it reads ``simulated`` from its context.
    """

    prompt_template_file: str

    def __init__(
        self,
        batch_size: int = 5,
        model: Optional[Union[str, BaseLLM]] = None,
        sources: Optional[List[SourceSpecification]] = None,
        chunking_strategy: Optional[ChunkingStrategy] = None,
        harmful: bool = False,
        simulations: Union[Simulations, str] = Simulations.NONE,
    ):
        """
        Initialize the base synthesizer.

        Args:
            batch_size: Maximum number of items to process in a single LLM call
            model: The model to use for generation (string name or BaseLLM instance)
            sources: Optional list of source specifications to extract content from
            chunking_strategy: Strategy for chunking source content when using
                ``sources`` (defaults to RecursiveChunker with 1500 chunk_size
                on first document-backed generation; not loaded until then)
        """
        if batch_size < _MIN_BATCH_SIZE:
            raise ValueError(f"batch_size must be >= {_MIN_BATCH_SIZE}, got {batch_size}")
        self.batch_size = batch_size
        self.harmful = harmful
        self.simulations = Simulations(simulations)
        self.prompt_template = load_prompt_template(self.prompt_template_file)
        self.sources = sources
        # Last error message seen from a failed batch (if any), surfaced in the
        # final "Failed to generate any valid test cases" error so callers get
        # more than just that generic sentence -- see _process_batch_response.
        self.last_error: Optional[str] = None
        # The last exception a batch raised.
        self.last_exception: Optional[Exception] = None
        # Default RecursiveChunker is applied in _generate_with_sources (lazy import).
        self.chunker = chunking_strategy

        if isinstance(model, str) or model is None:
            self.model = get_model(model)
        else:
            self.model = model

    @abstractmethod
    def _get_template_context(self, **generate_kwargs: Any) -> Dict[str, Any]:
        """
        Prepare template context for _generate_batch() call.

        Subclasses should combine instance attributes (from __init__)
        with runtime parameters (from generate()) to build the template context.

        Args:
            **generate_kwargs: Runtime parameters passed to generate()

        Returns:
            Dict containing template context to pass to _generate_batch()
        """
        pass

    def _get_synthesizer_name(self) -> str:
        """
        Return the name of the synthesizer for metadata.

        By default, returns the class name. Subclasses can override
        if they need a custom name.

        Returns:
            str: The synthesizer name (e.g., "PromptSynthesizer", "ConfigSynthesizer")
        """
        return self.__class__.__name__

    def _compute_tests_per_chunk(self, num_tests: int, num_chunks: int) -> list[int]:
        tests_per_chunk = [(num_tests + i) // num_chunks for i in range(num_chunks)]
        tests_per_chunk.reverse()
        return tests_per_chunk

    def _generate_with_sources(
        self,
        num_tests: int,
        on_progress: Optional[Callable[[int, int], None]] = None,
        **kwargs: Any,
    ) -> tuple[List[Dict[str, Any]], dict[str, Any]]:
        from rhesis.sdk.services.chunker import (
            ChunkingService,
            ChunkingStrategy,
            RecursiveChunker,
        )
        from rhesis.sdk.services.extractor import ExtractionService, SourceSpecification

        if self.chunker is None:
            self.chunker = RecursiveChunker(chunk_size=1500)

        # Process documents with source tracking
        if not isinstance(self.sources, list) or not all(
            isinstance(source, SourceSpecification) for source in self.sources
        ):
            raise ValueError("sources must be a list of SourceBase objects")

        if not isinstance(self.chunker, ChunkingStrategy):
            raise ValueError("chunker must be a ChunkingStrategy object")

        logger.info(
            "[Synthesizer] _generate_with_sources: extracting %d sources",
            len(self.sources),
        )
        extract_start = time.time()
        processed_sources = ExtractionService.extract(self.sources)
        logger.info(
            "[Synthesizer] Extraction completed in %.1fs",
            time.time() - extract_start,
        )

        chunk_start = time.time()
        chunks = ChunkingService(processed_sources, strategy=self.chunker).chunk()
        logger.info(
            "[Synthesizer] Chunking completed in %.1fs: %d chunks from %d sources",
            time.time() - chunk_start,
            len(chunks),
            len(processed_sources),
        )

        tests_per_chunk = self._compute_tests_per_chunk(num_tests, len(chunks))
        if num_tests < len(chunks):
            logger.warning(
                "[Synthesizer] num_tests (%d) < num_chunks (%d), some chunks will be skipped",
                num_tests,
                len(chunks),
            )
        else:
            logger.info(
                "[Synthesizer] Generating %d tests across %d chunks",
                num_tests,
                len(chunks),
            )

        if num_tests >= len(chunks):
            coverage_percent = 100
            used_chunks = len(chunks)
        else:
            coverage_percent = num_tests / len(chunks)
            used_chunks = num_tests

        all_test_cases = []

        # Generate tests for each chunk
        for i, chunk in enumerate(chunks):
            if tests_per_chunk[i] == 0:
                continue
            logger.info(
                "[Synthesizer] Chunk %d/%d: generating %d tests (%d chars content, source=%s)",
                i + 1,
                min(num_tests, len(chunks)),
                tests_per_chunk[i],
                len(chunk.content),
                chunk.source.name,
            )

            def _chunk_progress(current: int, total: int) -> None:
                if on_progress:
                    on_progress(len(all_test_cases) + current, num_tests)

            result = self._generate_without_sources(
                num_tests=tests_per_chunk[i],
                on_progress=_chunk_progress,
                offset=sum(tests_per_chunk[:i]),
                **kwargs,
                source=chunk.content,
            )

            # Add context and document mapping to each test
            for test in result:
                test["origin"] = TestOrigin.DOCUMENT
                test["metadata"] = {
                    **(test.get("metadata") or {}),
                    "sources": [
                        {
                            "source": chunk.source.name,
                            "name": chunk.source.name,
                            "description": chunk.source.description,
                            "content": chunk.content,
                        }
                    ],
                    "generated_by": self._get_synthesizer_name(),
                    "context_index": i,
                    "context_length": len(chunk.content),
                }

            all_test_cases.extend(result)

        # Get document names for TestSet metadata

        source_names = [chunk.source.name for chunk in chunks]
        test_set_metadata = {
            "documents_used": source_names,
            "coverage_percent": coverage_percent,
            "contexts_total": len(chunks),
            "contexts_used": used_chunks,
            "tests_per_context": tests_per_chunk,
        }
        return all_test_cases, test_set_metadata

    def _render(self, simulated: bool, num_tests: int, template_context: Dict[str, Any]) -> str:
        """The prompt that asks for ``num_tests`` tests, with a simulation or without."""
        return self.prompt_template.render(
            **{**template_context, "simulated": simulated, "num_tests": num_tests}
        )

    def _process_batch_response(
        self,
        response: Any,
        expected_size: int,
        batch_index: int,
        simulated: bool,
        template_context: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        """Process a single response from model.generate or model.generate_batch."""
        if isinstance(response, dict) and "error" in response:
            self.last_error = str(response["error"])
            logger.error(
                "[Synthesizer] Batch %d: LLM returned error: %s",
                batch_index,
                self.last_error,
            )
            return []

        if not isinstance(response, dict) or "tests" not in response:
            self.last_error = f"Unexpected response type: {type(response).__name__}"
            logger.error(
                "[Synthesizer] Batch %d: unexpected response type=%s: %s",
                batch_index,
                type(response).__name__,
                str(response)[:500],
            )
            return []

        return self._generated_tests(response["tests"][:expected_size], simulated, template_context)

    def _generate_without_sources(
        self,
        num_tests: int = 5,
        on_progress: Optional[Callable[[int, int], None]] = None,
        offset: int = 0,
        **kwargs: Any,
    ) -> List[Dict[str, Any]]:
        """Generate ``num_tests`` tests, with and without a simulation as ``simulations`` asks.

        Args:
            num_tests: Total number of test cases to generate. Defaults to 5.
            on_progress: Optional callback ``(current, total)`` for live progress.
            **kwargs: Additional keyword arguments for test set generation

        Returns:
            List of test case dicts
        """
        if not isinstance(num_tests, int):
            raise TypeError("num_tests must be an integer")

        template_context = self._get_template_context(**kwargs)
        template_context.setdefault("harmful", self.harmful)

        all_test_cases: List[Dict[str, Any]] = []
        generation_start = time.time()

        logger.info(
            "[Synthesizer] Starting generation: num_tests=%d, simulations=%s, batch_size=%d, "
            "model=%s",
            num_tests,
            self.simulations.value,
            self.batch_size,
            getattr(self.model, "model_name", type(self.model).__name__),
        )

        for simulated, count in self.simulations.split(num_tests, offset):
            all_test_cases.extend(
                self._generate_kind(
                    simulated, count, on_progress, len(all_test_cases), num_tests, template_context
                )
            )

        total_elapsed = time.time() - generation_start
        logger.info(
            "[Synthesizer] Generation complete: %d/%d tests in %.1fs (%.1f tests/sec)",
            len(all_test_cases),
            num_tests,
            total_elapsed,
            len(all_test_cases) / total_elapsed if total_elapsed > 0 else 0,
        )

        if not all_test_cases:
            # Only the cause if no later batch failed for another reason.
            if self.last_exception is not None and str(self.last_exception) == self.last_error:
                raise TestGenerationError(self.last_error) from self.last_exception
            raise TestGenerationError(self.last_error, reason=self.last_error)

        return all_test_cases

    def _generate_kind(
        self,
        simulated: bool,
        num_tests: int,
        on_progress: Optional[Callable[[int, int], None]],
        progress_offset: int,
        progress_total: int,
        template_context: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        """Tests with a simulation, or without: batches in parallel, then sequential retries
        for what's short."""
        tests: List[Dict[str, Any]] = []
        try:
            tests.extend(self._generate_parallel_batches(num_tests, simulated, **template_context))
            if on_progress:
                on_progress(progress_offset + len(tests), progress_total)
        except Exception:
            logger.exception(
                "[Synthesizer] Parallel batch generation failed, "
                "falling back to sequential generation"
            )

        remaining = num_tests - len(tests)
        if remaining > 0:
            tests.extend(
                self._generate_with_retry(
                    remaining,
                    simulated,
                    on_progress=on_progress,
                    progress_offset=progress_offset + len(tests),
                    progress_total=progress_total,
                    **template_context,
                )
            )
        return tests

    def _generate_with_retry(
        self,
        num_tests: int,
        simulated: bool,
        on_progress: Optional[Callable[[int, int], None]] = None,
        progress_offset: int = 0,
        progress_total: Optional[int] = None,
        **template_context: Any,
    ) -> List[Dict[str, Any]]:
        """Generate tests sequentially with batch size reduction on failure."""
        all_test_cases: List[Dict[str, Any]] = []
        remaining = num_tests
        current_batch_size = self.batch_size
        consecutive_failures = 0
        total = progress_total if progress_total is not None else num_tests

        while remaining > 0:
            if consecutive_failures >= _MAX_CONSECUTIVE_FAILURES:
                logger.error(
                    "[Synthesizer] Stopping after %d consecutive failures "
                    "(batch_size=%d, generated=%d/%d)",
                    consecutive_failures,
                    current_batch_size,
                    len(all_test_cases),
                    num_tests,
                )
                break

            batch_request_size = min(remaining, current_batch_size)

            try:
                tests = self._generate_batch(batch_request_size, simulated, **template_context)
            except Exception as e:
                self.last_error = str(e)
                self.last_exception = e
                logger.exception(
                    "[Synthesizer] Exception in batch generation (batch_size=%d)",
                    batch_request_size,
                )
                tests = []

            if tests:
                all_test_cases.extend(tests)
                remaining -= len(tests)
                consecutive_failures = 0
                if on_progress:
                    on_progress(progress_offset + len(all_test_cases), total)
                logger.info(
                    "[Synthesizer] Batch succeeded: %d tests (remaining=%d)",
                    len(tests),
                    remaining,
                )
            else:
                consecutive_failures += 1
                if current_batch_size > _MIN_BATCH_SIZE:
                    current_batch_size = max(_MIN_BATCH_SIZE, current_batch_size // 2)
                    logger.warning(
                        "[Synthesizer] Batch failed (attempt %d/%d), reducing batch size to %d",
                        consecutive_failures,
                        _MAX_CONSECUTIVE_FAILURES,
                        current_batch_size,
                    )
                else:
                    logger.warning(
                        "[Synthesizer] Batch failed (attempt %d/%d) at minimum batch size %d",
                        consecutive_failures,
                        _MAX_CONSECUTIVE_FAILURES,
                        _MIN_BATCH_SIZE,
                    )

        return all_test_cases

    def _generate_parallel_batches(
        self, num_tests: int, simulated: bool, **template_context: Any
    ) -> List[Dict[str, Any]]:
        """Generate tests across multiple batches using model.generate_batch."""
        num_full_batches = num_tests // self.batch_size
        remainder = num_tests % self.batch_size

        batch_sizes = [self.batch_size] * num_full_batches
        if remainder > 0:
            batch_sizes.append(remainder)

        prompts = [self._render(simulated, bs, template_context) for bs in batch_sizes]

        logger.info(
            "[Synthesizer] Parallel batch generation: %d batches (%d x %d + %d remainder)",
            len(batch_sizes),
            num_full_batches,
            self.batch_size,
            remainder,
        )

        batch_start = time.time()
        responses = cast(
            List[Dict[str, Any]],
            self.model.generate_batch(prompts=prompts, schema=FlatTests),
        )
        batch_elapsed = time.time() - batch_start

        if len(responses) != len(batch_sizes):
            raise ValueError(
                f"generate_batch returned {len(responses)} responses for "
                f"{len(batch_sizes)} prompts; counts must match"
            )

        all_tests: List[Dict[str, Any]] = []
        for i, (response, expected_size) in enumerate(zip(responses, batch_sizes, strict=True)):
            tests = self._process_batch_response(
                response, expected_size, i + 1, simulated, template_context
            )
            all_tests.extend(tests)

        logger.info(
            "[Synthesizer] Parallel batch generation: %d tests across %d batches in %.1fs",
            len(all_tests),
            len(batch_sizes),
            batch_elapsed,
        )

        return all_tests

    def _requested_requirements(self) -> Optional[List[str]]:
        """The requirements generated tests must belong to, or None for none."""
        return None

    def _generated_tests(
        self,
        flat_tests: List[Dict[str, Any]],
        simulated: bool,
        template_context: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        """Build each flat answer into a ``TestSpec``, dropping the ones a saved test can't be.

        A requirement the model re-cased is mapped back to the requested spelling, so it
        doesn't create a second requirement; one that was never requested is dropped. With
        no requirements requested, tests get none: generation doesn't invent them. The
        caller asks for more while a batch is short.
        """
        allowed = self._requested_requirements()
        tests: List[Dict[str, Any]] = []
        dropped: List[str] = []
        unsavable: List[str] = []
        for flat in flat_tests:
            requirement = canonical_requirement(flat.get("requirement"), allowed)
            if allowed and requirement is None:
                dropped.append(str(flat.get("requirement")))
                continue
            try:
                spec = build_spec(flat, simulated)
            except ValidationError as e:
                unsavable.append(e.errors()[0]["msg"])
                continue
            # A fixed topic in the context (OWASP's section) wins over the model's echo of it.
            topic = topic_path(
                flat.get("category"), template_context.get("topic") or flat.get("topic")
            )
            tests.append(
                {
                    **generated_test(spec, flat.get("language_code")),
                    "requirement": requirement,
                    "topic": topic,
                    "metadata": {"generated_by": self._get_synthesizer_name()},
                }
            )
        if dropped:
            # Kept as the reason if every batch ends up empty.
            self.last_error = f"tests named requirements outside {allowed}: {sorted(set(dropped))}"
            logger.warning(
                "[Synthesizer] Dropped %d test(s) with a requirement outside the requested "
                "set %s: %s",
                len(dropped),
                allowed,
                sorted(set(dropped)),
            )
        if unsavable:
            self.last_error = f"generated tests a saved test can't be: {sorted(set(unsavable))}"
            logger.warning(
                "[Synthesizer] Dropped %d test(s) a saved test can't be: %s",
                len(unsavable),
                sorted(set(unsavable)),
            )
        return tests

    def _generate_batch(
        self,
        num_tests: int,
        simulated: bool,
        **kwargs: Any,
    ) -> List[Dict[str, Any]]:
        """Generate a batch of test cases with improved error handling."""
        prompt = self._render(simulated, num_tests, kwargs)

        logger.debug(
            "[Synthesizer] _generate_batch: calling model.generate for %d tests, simulated=%s "
            "(prompt length=%d chars)",
            num_tests,
            simulated,
            len(prompt),
        )

        llm_start = time.time()
        response = cast(
            Dict[str, Any],
            self.model.generate(prompt=prompt, schema=FlatTests),
        )
        logger.debug(
            "[Synthesizer] _generate_batch: LLM responded in %.1fs",
            time.time() - llm_start,
        )

        return self._process_batch_response(response, num_tests, 0, simulated, kwargs)

    def generate(
        self,
        num_tests: int = 5,
        on_progress: Optional[Callable[[int, int], None]] = None,
        **kwargs: Any,
    ) -> TestSet:
        """Generate test cases.

        Args:
            num_tests: Number of tests to generate.
            on_progress: Optional callback ``(current, total)`` invoked after
                each batch completes so callers can report live progress.
        """
        logger.info(
            "[Synthesizer] generate() called: num_tests=%d, synthesizer=%s, simulations=%s, "
            "has_sources=%s, model=%s",
            num_tests,
            self._get_synthesizer_name(),
            self.simulations.value,
            self.sources is not None,
            getattr(self.model, "model_name", type(self.model).__name__),
        )
        overall_start = time.time()

        test_set_metadata = {}
        if self.sources is not None:
            tests, test_set_metadata = self._generate_with_sources(
                num_tests, on_progress=on_progress, **kwargs
            )
        else:
            tests = self._generate_without_sources(num_tests, on_progress=on_progress, **kwargs)

        logger.info(
            "[Synthesizer] Test generation phase complete: %d tests in %.1fs, creating TestSet...",
            len(tests),
            time.time() - overall_start,
        )

        test_set = create_test_set(
            tests,
            model=self.model,
            synthesizer_name=self._get_synthesizer_name(),
            batch_size=self.batch_size,
            num_tests=len(tests),
            requested_tests=num_tests,
            simulations=self.simulations.value,
            **test_set_metadata,
        )

        logger.info(
            "[Synthesizer] generate() complete: %d tests, total time %.1fs",
            len(tests),
            time.time() - overall_start,
        )
        return test_set

    async def generate_stream(
        self, num_tests: int = 5, **kwargs: Any
    ) -> AsyncGenerator[Dict[str, Any], None]:
        """Yield test dicts one-by-one as they parse from the LLM token stream.

        Uses ``model.generate_stream()`` with ``IncrementalJsonArrayParser``
        for incremental delivery. Falls back gracefully when the model's
        ``generate_stream()`` returns the full response in a single chunk.
        """
        from rhesis.sdk.synthesizers.streaming import IncrementalJsonArrayParser

        template_context = self._get_template_context(**kwargs)
        template_context.setdefault("harmful", self.harmful)

        for simulated, count in self.simulations.split(num_tests):
            prompt = self._render(simulated, count, template_context)
            parser = IncrementalJsonArrayParser()
            token_stream = self.model.generate_stream(prompt=prompt, schema=FlatTests)
            async for chunk in token_stream:
                for flat in parser.feed(chunk):
                    for test in self._generated_tests([flat], simulated, template_context):
                        yield test
