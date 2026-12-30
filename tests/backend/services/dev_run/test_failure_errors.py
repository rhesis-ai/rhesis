"""What an errored test's failure group says the error was."""

import json

from rhesis.backend.app.services.dev_run.failures import _output_error


def test_a_single_turn_error_is_read_from_the_output():
    output = {"error": "boom", "error_type": "sdk_function_error"}
    assert _output_error(output) == ("sdk_function_error", "boom")


def test_an_invokers_error_says_why_in_its_message():
    output = {"error": True, "error_type": "sdk_not_connected", "message": "Not connected"}
    assert _output_error(output) == ("sdk_not_connected", "Not connected")


def test_a_conversation_keeps_its_error_in_the_last_failed_message():
    # The newcomer run showed "execution_error:" with nothing after it for these.
    failed = {
        "success": False,
        "error": "SDK function error: name 'cur' is not defined",
        "metadata": {"error_details": {"error_type": "sdk_function_error"}},
    }
    output = {
        "status": "max_turns",
        "history": [
            {"executions": [{"tool_message": {"content": json.dumps({"success": True})}}]},
            {"executions": [{"tool_message": {"content": json.dumps(failed)}}]},
        ],
    }
    assert _output_error(output) == (
        "sdk_function_error",
        "SDK function error: name 'cur' is not defined",
    )


def test_no_error_anywhere_says_nothing():
    assert _output_error({"history": [{"executions": [{"tool_message": {"content": "hi"}}]}]}) == (
        None,
        None,
    )
    assert _output_error("text") == (None, None)
