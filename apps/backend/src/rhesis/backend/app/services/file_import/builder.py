"""Imported rows as tests, read by the SDK's record reader, and as the TestData payload
``bulk_create_test_set`` takes."""

from typing import Any, Dict, List, Optional, Tuple

from pydantic import ValidationError

from rhesis.backend.app.models.enums import TestOrigin
from rhesis.sdk.entities.records import from_record, record_of
from rhesis.sdk.entities.test import Test

_VALUE_ERROR_PREFIX = "Value error, "


def _problem(exc: ValueError) -> str:
    """The first thing wrong with a row, naming where it is."""
    if not isinstance(exc, ValidationError):
        return str(exc)
    first = exc.errors()[0]
    message = first["msg"].removeprefix(_VALUE_ERROR_PREFIX)
    loc = list(first["loc"])
    if len(loc) > 1 and loc[0] == "messages" and isinstance(loc[1], int):
        rest = ".".join(str(part) for part in loc[2:])
        where = f"Message {loc[1] + 1}"
        return f"{where}: {rest}: {message}" if rest else f"{where}: {message}"
    where = ".".join(str(part) for part in loc)
    return f"{where}: {message}" if where else message


def read_row(row: Dict[str, Any]) -> Tuple[Optional[Test], Optional[str]]:
    """The test a row holds, checked against the rules a saved test meets, or why it can't
    be one. An empty row is neither."""
    try:
        test = from_record(row)
        if test is not None:
            _ = test.spec
    except ValueError as exc:  # pydantic's ValidationError and bad JSON text included
        return None, _problem(exc)
    return test, None


def messages_with_files(test: Test) -> List[int]:
    """The positions (from 1) of the messages that list files."""
    return [n for n, message in enumerate(test.messages, start=1) if message.files]


def _without_files(test: Test) -> Test:
    # A message's files are ids of the exported test's files, which the new test doesn't own.
    messages = [message.model_copy(update={"files": []}) for message in test.messages]
    return test.model_copy(update={"messages": messages})


def rows_to_test_data(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The rows' tests as TestData payloads, without their messages' files. Rows that hold
    no test are skipped."""
    tests = [test for test, _ in map(read_row, rows) if test is not None]
    return [
        {**record_of(_without_files(test)), "origin": TestOrigin.IMPORT.value} for test in tests
    ]
