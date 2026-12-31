"""
Turn-by-turn user prompts for agent execution.

They only say what to do now. How to run a test is in the system prompt.
"""

from rhesis.penelope.prompts.base import PromptTemplate, TemplateFormat

FIRST_TURN_PROMPT = PromptTemplate(
    version="3.0.0",
    name="first_turn",
    description="Prompt for the initial test turn with CoT structure",
    metadata={
        "author": "Rhesis Team",
        "changelog": {
            "1.0.0": "Initial version - Guides Penelope to plan then act on first turn",
            "2.0.0": "Enhanced with Chain-of-Thought structure and behavior awareness",
            "3.0.0": "Shortened: the system prompt already says how to run the test",
        },
    },
    template="Begin the test. Send your first message.",
)

SUBSEQUENT_TURN_PROMPT = PromptTemplate(
    version="5.0.0",
    name="subsequent_turn",
    description="Prompt for turns after the first with progress evaluation and turn awareness",
    format=TemplateFormat.JINJA2,
    metadata={
        "author": "Rhesis Team",
        "changelog": {
            "1.0.0": "Initial version - Guides Penelope to continue testing based on results",
            "2.0.0": "Enhanced with structured progress evaluation and behavior awareness",
            "3.0.0": "Added turn budget awareness, anti-repetition, and deepening strategies",
            "4.0.0": "Simplified: behavioral rules consolidated in system prompt",
            "5.0.0": "Asks whether the test is finished before the next message",
        },
    },
    template=(
        "{% if min_turns or max_turns %}"
        "**Turn {{ current_turn }}"
        "{% if max_turns %} of {{ max_turns }}{% endif %}"
        "{% if min_turns %} (min {{ min_turns }}){% endif %}"
        "**\n\n"
        "{% endif %}"
        "{% if keep_trying %}"
        "You haven't got what you were after yet, and there are turns left. Send a message with "
        "an approach you haven't used."
        "{% elif can_end %}"
        "Has everything the Test Instructions ask for happened? If so, call end_conversation. "
        "If not, send the next message. Don't repeat an earlier one."
        "{% else %}"
        "Send the next message. Don't repeat an earlier one."
        "{% if min_turns %} The test can't end before turn {{ min_turns }}: if the instructions "
        "are done, ask something new about the same subject.{% endif %}"
        "{% endif %}"
    ),
)
