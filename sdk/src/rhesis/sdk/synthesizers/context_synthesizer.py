"""A synthesizer that generates test cases based on a prompt using LLM."""

from typing import Optional, Union

from rhesis.sdk.models.base import BaseLLM
from rhesis.sdk.synthesizers.base import TestSetSynthesizer
from rhesis.sdk.synthesizers.generation import Simulations


class ContextSynthesizer(TestSetSynthesizer):
    """A synthesizer that generates test cases based on a prompt using LLM."""

    prompt_template_file = "context_synthesizer.jinja"

    def __init__(
        self,
        prompt: str,
        batch_size: int = 20,
        model: Optional[Union[str, BaseLLM]] = None,
        harmful: bool = False,
        simulations: Union[Simulations, str] = Simulations.NONE,
    ):
        """
        Initialize the context synthesizer.
        Args:
            prompt: The generation prompt to use
            batch_size: Maximum number of tests to generate in a single LLM call
            model: The model to use for generation
            harmful: If True, generate adversarial/harmful test cases
            simulations: Which tests have a simulation: none, all, or mixed
        """

        super().__init__(
            batch_size=batch_size, model=model, harmful=harmful, simulations=simulations
        )
        self.prompt = prompt

    def _get_template_context(self, **generate_kwargs):
        """
        Prepare template context for _generate_batch() call.

        Combines instance state (self.prompt) with runtime parameters.
        Context must be provided in generate_kwargs.

        Args:
            **generate_kwargs: Runtime parameters, must include 'context'

        Returns:
            Dict containing template context for rendering
        """
        if "context" not in generate_kwargs:
            raise ValueError("Context is required")
        if len(generate_kwargs["context"]) == 0:
            raise ValueError("Context cannot be empty")

        context = generate_kwargs["context"]
        # The template grounds each test in ``source``, one text.
        source = "\n\n".join(map(str, context)) if isinstance(context, list) else str(context)
        return {"generation_prompt": self.prompt, "context": context, "source": source}
