"""
Tool descriptions for Penelope's tools.

They are part of the prompt of every turn, so each line is paid for once per message.
"""

# Target Interaction Tool Description Template
# Note: This is a template that will be formatted with target-specific documentation
TARGET_INTERACTION_TOOL_DESCRIPTION_TEMPLATE = """Send a message to the target and receive \
its reply. Each call is one turn, and all your messages belong to one conversation.

{target_documentation}

- When files are attached to this test, set include_files=true to send them. They are NOT sent
  automatically. Include them on your FIRST message unless the test instructions say otherwise.
- If the reply is an error, read it before you decide what to do next."""

END_CONVERSATION_TOOL_DESCRIPTION = (
    "End the conversation because the test is finished (see When to stop)."
)

ANALYZE_TOOL_DESCRIPTION = """Analyze a reply you already received, for example its tone or \
consistency. Use it only when a reply needs careful reading. For a single fact use \
extract_information."""

EXTRACT_TOOL_DESCRIPTION = """Pull specific facts out of a reply you already received, for \
example dates, amounts or names. Don't use it when the fact is easy to see."""
