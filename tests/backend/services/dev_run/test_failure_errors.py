"""What an errored test's failure group says the error was."""

from rhesis.backend.app.services.dev_run.failures import _output_error
from rhesis.backend.app.services.test_output import endpoint_error, exchange_of
from rhesis.sdk.spec import MessageSource, StopReason, TestOutput
from tests.backend.fixtures.outputs import conversation, failed, reply

SDK_FAILURE = {
    "error": "SDK function error: name 'cur' is not defined",
    "error_type": "sdk_function_error",
}


def test_a_written_message_error_is_read_from_the_output():
    error, message = _output_error(reply(SDK_FAILURE).dumped())

    assert error == "sdk_function_error"
    assert "name 'cur' is not defined" in message


def test_a_conversation_keeps_the_error_of_its_failed_turn():
    # The newcomer run showed "execution_error:" with nothing after it for these.
    answered, _ = exchange_of(0, MessageSource.SIMULATED, "Hi", {"output": "Hello"})
    broken, _ = exchange_of(1, MessageSource.SIMULATED, "And then?", SDK_FAILURE)
    output = TestOutput(
        messages=[*answered, *broken],
        stop_reason=StopReason.ERROR,
        error=endpoint_error(broken[1], SDK_FAILURE),
    )

    error, message = _output_error(output.dumped())

    assert error == "sdk_function_error"
    assert "name 'cur' is not defined" in message


def test_a_run_error_has_a_message_and_no_endpoint_type():
    assert _output_error(failed("No execution model").dumped()) == (None, "No execution model")


def test_no_error_anywhere_says_nothing():
    assert _output_error(conversation([("Hi", "Hello")]).dumped()) == (None, None)
    assert _output_error("text") == (None, None)
