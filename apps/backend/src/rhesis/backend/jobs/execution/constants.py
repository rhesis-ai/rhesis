"""Constants for test execution tasks."""

#: Reported on a simulated test the run had no execution model for. Penelope would
#: otherwise build its own default, which is not the model the run chose.
NO_EXECUTION_MODEL_ERROR = (
    "This simulated test was not run because the run had no execution model for it. "
    "Run the test again."
)
