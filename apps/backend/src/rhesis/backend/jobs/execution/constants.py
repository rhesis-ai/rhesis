"""Constants for test execution tasks."""

# Penelope ConversationTurn serialisation keys.  Values must stay in sync
# with rhesis.penelope.context but are defined in the backend to avoid pulling the
# entire penelope → sdk → litellm → gRPC import chain into the Celery
# main process at autodiscovery time (gRPC is not fork-safe).
from rhesis.backend.app.constants import ConversationSummaryKey

CONVERSATION_SUMMARY_KEY = ConversationSummaryKey.SUMMARY.value
PENELOPE_MESSAGE_KEY = ConversationSummaryKey.MESSAGE.value
TARGET_RESPONSE_KEY = ConversationSummaryKey.RESPONSE.value
TURN_CONTEXT_KEY = "context"
TURN_METADATA_KEY = "metadata"
TURN_TOOL_CALLS_KEY = "tool_calls"

__all__ = [
    "CONVERSATION_SUMMARY_KEY",
    "PENELOPE_MESSAGE_KEY",
    "TARGET_RESPONSE_KEY",
    "TURN_CONTEXT_KEY",
    "TURN_METADATA_KEY",
    "TURN_TOOL_CALLS_KEY",
]

#: Reported on a simulated test the run had no execution model for. Penelope would
#: otherwise build its own default, which is not the model the run chose.
NO_EXECUTION_MODEL_ERROR = (
    "This simulated test was not run because the run had no execution model for it. "
    "Run the test again."
)
