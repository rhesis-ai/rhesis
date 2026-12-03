"""Running a test: loading it, getting its output, evaluating and storing the result.

- data: loading tests, their files and metrics
- metrics: metric configs and status
- results: storing results
- runners: running a test and evaluating its output (shared with in-place execution)
- output_providers: where the output comes from (live, a stored result, a trace)
"""

from rhesis.backend.jobs.execution.executors.data import (
    get_test,
    get_test_metrics,
)
from rhesis.backend.jobs.execution.executors.metrics import (
    determine_status_from_metrics,
    prepare_metric_configs,
)
from rhesis.backend.jobs.execution.executors.output_providers import (
    LiveOutput,
    OutputProvider,
    TestOutput,
    TestResultOutput,
    TraceOutput,
)
from rhesis.backend.jobs.execution.executors.results import (
    check_existing_result,
    create_test_result_record,
)
from rhesis.backend.jobs.execution.executors.runners import TestRunner

__all__ = [
    "TestRunner",
    "OutputProvider",
    "TestOutput",
    "LiveOutput",
    "TestResultOutput",
    "TraceOutput",
    "get_test",
    "get_test_metrics",
    "prepare_metric_configs",
    "determine_status_from_metrics",
    "check_existing_result",
    "create_test_result_record",
]
