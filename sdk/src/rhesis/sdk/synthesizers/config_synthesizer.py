"""A synthesizer that generates test cases based on a prompt using LLM."""

from __future__ import annotations

from typing import TYPE_CHECKING, Dict, List, Optional, Union

from pydantic import BaseModel, ConfigDict

from rhesis.sdk.models.base import BaseLLM
from rhesis.sdk.synthesizers.base import TestSetSynthesizer
from rhesis.sdk.synthesizers.content import Content

if TYPE_CHECKING:
    from rhesis.sdk.services.chunker import ChunkingStrategy
    from rhesis.sdk.services.extractor import SourceSpecification


class GenerationConfig(BaseModel):
    """What to generate tests for. Unknown keys fail, so a typo can't drop a target."""

    model_config = ConfigDict(extra="forbid")

    generation_prompt: Optional[str] = None  # Describe what you want to test

    requirements: Optional[List[str]] = None
    # Requirement name -> what it requires (e.g. its acceptance criteria). A name alone
    # gets generic tests; the description is what the tests should exercise.
    requirement_descriptions: Optional[Dict[str, str]] = None
    # The first level of each test's topic path.
    categories: Optional[List[str]] = None
    topics: Optional[List[str]] = None

    additional_context: Optional[str] = None  # Additional context


class ConfigSynthesizer(TestSetSynthesizer):
    """A synthesizer that generates test cases based on a generation config using LLM."""

    prompt_template_file = "config_synthesizer.jinja"

    def __init__(
        self,
        config: GenerationConfig,
        batch_size: int = 20,
        model: Optional[Union[str, BaseLLM]] = None,
        sources: Optional[List[SourceSpecification]] = None,
        chunking_strategy: Optional[ChunkingStrategy] = None,
        harmful: bool = False,
        content: Union[Content, str] = Content.QUESTIONS,
    ):
        """
        Initialize the ConfigSynthesizer.
        Args:
            config: The generation config to use
            batch_size: Maximum number of tests to generate in a single LLM call
            model: The model to use for generation
            sources: Optional list of source specifications to use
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
        self.config = config

    def _requested_requirements(self) -> Optional[List[str]]:
        return self.config.requirements

    def _get_template_context(self, **generate_kwargs):
        """
        Prepare template context for _generate_batch() call.

        Combines config state with runtime parameters.

        Args:
            **generate_kwargs: Runtime parameters for generation

        Returns:
            Dict containing template context for rendering
        """
        return {**self.config.model_dump(), **generate_kwargs}
