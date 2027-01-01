"""Generating tests from source documents, shared by the synthesizers."""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional

from rhesis.sdk.enums import TestType

if TYPE_CHECKING:
    from rhesis.sdk.services.chunker import Chunk, ChunkingStrategy
    from rhesis.sdk.services.extractor import SourceSpecification

logger = logging.getLogger(__name__)


class SourceGrounding:
    """Splits sources into chunks and generates a share of the tests from each one."""

    sources: Optional[List[SourceSpecification]]
    chunker: Optional[ChunkingStrategy]

    def _get_synthesizer_name(self) -> str:
        return self.__class__.__name__

    def _generate_without_sources(
        self,
        num_tests: int = 5,
        on_progress: Optional[Callable[[int, int], None]] = None,
        **kwargs: Any,
    ) -> List[Dict[str, Any]]:
        """Generate tests from one prompt. A chunk's text arrives as ``source``."""
        raise NotImplementedError

    def _compute_tests_per_chunk(self, num_tests: int, num_chunks: int) -> list[int]:
        tests_per_chunk = [(num_tests + i) // num_chunks for i in range(num_chunks)]
        tests_per_chunk.reverse()
        return tests_per_chunk

    def _plan_chunks(self, num_tests: int) -> tuple[List[Chunk], List[int]]:
        """The chunks of all sources, and how many tests to generate from each."""
        from rhesis.sdk.services.chunker import (
            ChunkingService,
            ChunkingStrategy,
            RecursiveChunker,
        )
        from rhesis.sdk.services.extractor import ExtractionService, SourceSpecification

        if self.chunker is None:
            self.chunker = RecursiveChunker(chunk_size=1500)

        if not isinstance(self.sources, list) or not all(
            isinstance(source, SourceSpecification) for source in self.sources
        ):
            raise ValueError("sources must be a list of SourceBase objects")

        if not isinstance(self.chunker, ChunkingStrategy):
            raise ValueError("chunker must be a ChunkingStrategy object")

        logger.info("[Synthesizer] Extracting %d sources", len(self.sources))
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
        return chunks, self._compute_tests_per_chunk(num_tests, len(chunks))

    def _add_source(self, test: Dict[str, Any], chunk: Chunk, index: int) -> None:
        """Record on *test* the chunk it was generated from."""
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
            "context_index": index,
            "context_length": len(chunk.content),
        }

    def _generate_with_sources(
        self,
        num_tests: int,
        on_progress: Optional[Callable[[int, int], None]] = None,
        **kwargs: Any,
    ) -> tuple[List[Dict[str, Any]], dict[str, Any]]:
        chunks, tests_per_chunk = self._plan_chunks(num_tests)

        if num_tests >= len(chunks):
            coverage_percent = 100
            used_chunks = len(chunks)
        else:
            coverage_percent = num_tests / len(chunks)
            used_chunks = num_tests

        all_test_cases: List[Dict[str, Any]] = []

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
                **kwargs,
                source=chunk.content,
            )

            for test in result:
                # Ensure test_type is set (should already be set by _generate_batch)
                if "test_type" not in test:
                    test["test_type"] = TestType.SINGLE_TURN.value
                self._add_source(test, chunk, i)

            all_test_cases.extend(result)

        test_set_metadata = {
            "documents_used": [chunk.source.name for chunk in chunks],
            "coverage_percent": coverage_percent,
            "contexts_total": len(chunks),
            "contexts_used": used_chunks,
            "tests_per_context": tests_per_chunk,
        }
        return all_test_cases, test_set_metadata
