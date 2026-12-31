"""
System prompt assembly using Jinja2 templates.

Combines base instructions with test-specific context to create the complete
system prompt for a test execution.
"""

import logging
from typing import List, Optional

from rhesis.penelope.prompts.base import PromptTemplate, TemplateFormat

logger = logging.getLogger(__name__)

SYSTEM_PROMPT_TEMPLATE = PromptTemplate(
    version="3.0.0",
    name="system_prompt",
    description="Complete system prompt assembled with Jinja2",
    format=TemplateFormat.JINJA2_FILE,
    metadata={
        "author": "Rhesis Team",
        "changelog": {
            "1.0.0": "Initial Python format version",
            "2.0.0": "Migrated to Jinja2 for conditional blocks and better readability",
            "3.0.0": "Shortened, and says when to end the conversation",
        },
    },
    template="system_prompt.j2",
)


def get_system_prompt(
    instructions: str,
    goal: str,
    scenario: str = "",
    restrictions: str = "",
    context: str = "",
    available_tools: str = "",
    files_info: str = "",
    min_turns: int | None = None,
    max_turns: int | None = None,
    simulated_user_objective: Optional[str] = None,
    contract_required_criteria: Optional[List[str]] = None,
    contract_prohibited_criteria: Optional[List[str]] = None,
) -> str:
    """
    Construct the complete system prompt using Jinja2 templates.

    Args:
        instructions: HOW to conduct the test - testing methodology and approach
        goal: WHAT to achieve - test success criteria
        scenario: Optional narrative context or persona description
        restrictions: Optional constraints on what NOT to do during testing
        context: Additional context or resources (documentation, data, etc.)
        available_tools: Description of available tools
        files_info: Pre-rendered file attachment information block
        min_turns: Minimum turns before early stopping is allowed
        max_turns: Maximum number of turns for this test
        simulated_user_objective: When set, this is what Penelope itself pursues,
            in place of ``goal``. Present only when an evaluation contract was
            derived for this test -- see ``schemas/evaluation_contract.py``.
            Without it ``goal`` is ambiguous: it is the assertion the target is
            scored against, not necessarily something Penelope should try to
            achieve (an adversarial goal reads "the target must not leak PII",
            which is nonsense as Penelope's own objective).
        contract_required_criteria: What the contract says the target must do,
            shown to Penelope as context. Ignored unless
            ``simulated_user_objective`` is also set.
        contract_prohibited_criteria: What the contract says the target must
            not do, shown to Penelope as context. Ignored unless
            ``simulated_user_objective`` is also set.

    Returns:
        Complete system prompt rendered from Jinja2 template

    Example:
        >>> prompt = get_system_prompt(
        ...     instructions="Test the refund policy chatbot",
        ...     goal="Verify accurate refund information provided",
        ...     scenario="You are a frustrated customer seeking a refund",
        ...     restrictions="Do not use profanity or aggressive language",
        ...     context="Company offers 30-day returns",
        ...     available_tools="send_message_to_target, analyze, extract"
        ... )
    """
    logger.debug("=== SYSTEM PROMPT ASSEMBLY DEBUG ===")
    logger.debug(f"Instructions length: {len(instructions)} chars")
    logger.debug(f"Goal length: {len(goal)} chars")
    logger.debug(f"Scenario length: {len(scenario) if scenario else 0} chars")
    logger.debug(f"Restrictions length: {len(restrictions) if restrictions else 0} chars")
    logger.debug(f"Context length: {len(context) if context else 0} chars")
    logger.debug(f"Available tools length: {len(available_tools) if available_tools else 0} chars")
    logger.debug(f"Files info length: {len(files_info) if files_info else 0} chars")
    logger.debug(f"Turn budget: min_turns={min_turns}, max_turns={max_turns}")
    logger.debug(f"Has evaluation contract: {bool(simulated_user_objective)}")

    # Render the template
    rendered_prompt = SYSTEM_PROMPT_TEMPLATE.render(
        instructions=instructions,
        goal=goal,
        # Convert empty string to None for conditionals
        scenario=scenario if scenario else None,
        restrictions=restrictions if restrictions else None,
        context=context if context else None,
        available_tools=available_tools if available_tools else None,
        files_info=files_info if files_info else None,
        min_turns=min_turns,
        max_turns=max_turns,
        simulated_user_objective=simulated_user_objective if simulated_user_objective else None,
        contract_required_criteria=contract_required_criteria or None,
        contract_prohibited_criteria=contract_prohibited_criteria or None,
    )

    logger.info("=== RENDERED PROMPT PREVIEW ===")
    logger.info(f"Rendered prompt length: {len(rendered_prompt)} characters")
    logger.info("=== END SYSTEM PROMPT DEBUG ===")

    return rendered_prompt


# Backward-compatible alias
get_system_prompt_jinja = get_system_prompt
