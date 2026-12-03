"""A synthesizer that generates test cases based on a prompt using LLM."""

from __future__ import annotations

from typing import TYPE_CHECKING, List, Optional, Union

from rhesis.sdk.models.base import BaseLLM
from rhesis.sdk.synthesizers.base import TestSetSynthesizer
from rhesis.sdk.synthesizers.content import Content

if TYPE_CHECKING:
    from rhesis.sdk.services.chunker import ChunkingStrategy
    from rhesis.sdk.services.extractor import SourceSpecification


class Synthesizer(TestSetSynthesizer):
    """A synthesizer that generates test cases based on a user specification."""

    prompt_template_file = "synthesizer.jinja"

    def __init__(
        self,
        prompt: str,
        requirements: Optional[List[str]] = None,
        categories: Optional[List[str]] = None,
        topics: Optional[List[str]] = None,
        sources: Optional[List[SourceSpecification]] = None,
        batch_size: int = 20,
        model: Optional[Union[str, BaseLLM]] = None,
        chunking_strategy: Optional[ChunkingStrategy] = None,
        harmful: bool = False,
        content: Union[Content, str] = Content.QUESTIONS,
    ):
        """
        Initialize the synthesizer.
        Args:
            prompt: The generation prompt to use
            requirements: List of requirements to test
            categories: List of categories to test
            topics: List of topics to test
            sources: List of source specifications to use
            batch_size: Maximum number of tests to generate in a single LLM call
            model: The model to use for generation
            chunking_strategy: Strategy for chunking source content
            harmful: If True, generate adversarial/harmful test cases
            content: Questions, conversations, or both
        """

        super().__init__(
            batch_size=batch_size,
            model=model,
            sources=sources,
            chunking_strategy=chunking_strategy,
            harmful=harmful,
            content=content,
        )
        self.prompt = prompt
        self.requirements = requirements
        self.categories = categories
        self.topics = topics

    def _requested_requirements(self) -> Optional[List[str]]:
        return self.requirements

    def _get_template_context(self, **generate_kwargs):
        """
        Prepare template context for _generate_batch() call.

        Combines instance state (self.prompt, requirements, categories, topics)
        with runtime parameters.

        Args:
            **generate_kwargs: Runtime parameters for generation

        Returns:
            Dict containing template context for rendering
        """
        return {
            "generation_prompt": self.prompt,
            "requirements": self.requirements,
            "categories": self.categories,
            "topics": self.topics,
            **generate_kwargs,
        }
