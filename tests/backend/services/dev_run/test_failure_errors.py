"""What an errored test's failure group says the error was."""

from rhesis.backend.app.services.dev_run.failures import _output_error
from rhesis.backend.app.services.test_output import endpoint_error, turn_of
from rhesis.sdk.spec import StopReason, TestOutput, TurnSource
from tests.backend.fixtures.outputs import conversation, failed, reply

SDK_FAILURE = {
    "error": "SDK function error: name 'cur' is not defined",
    "error_type": "sdk_function_error",
}


def test_a_scripted_turn_error_is_read_from_the_output():
    error, message = _output_error(reply(SDK_FAILURE).dumped())

    assert error == "sdk_function_error"
    assert "name 'cur' is not defined" in message


def test_a_conversation_keeps_the_error_of_its_failed_turn():
    # The newcomer run showed "execution_error:" with nothing after it for these.
    answered, _ = turn_of(0, TurnSource.SIMULATED, "Hi", {"output": "Hello"})
    broken, _ = turn_of(1, TurnSource.SIMULATED, "And then?", SDK_FAILURE)
    output = TestOutput(
        turns=[answered, broken],
        stop_reason=StopReason.ERROR,
        error=endpoint_error(broken, SDK_FAILURE),
    )

    error, message = _output_error(output.dumped())

    assert error == "sdk_function_error"
    assert "name 'cur' is not defined" in message


def test_a_run_error_has_a_message_and_no_endpoint_type():
    assert _output_error(failed("No execution model").dumped()) == (None, "No execution model")


def test_no_error_anywhere_says_nothing():
    assert _output_error(conversation([("Hi", "Hello")]).dumped()) == (None, None)
    assert _output_error("text") == (None, None)
