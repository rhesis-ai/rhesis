"""Request fields an earlier API had. The ones 0.24.0 released are read as today's fields where
they still have one meaning; the rest get a 422 naming what replaced them, instead of being
dropped in silence. A field sent as null says nothing."""

from typing import Any, ClassVar, Dict, Mapping

from pydantic import BaseModel, model_validator

try:
    from rhesis.sdk.spec.released import prompt_alone, released_test_type, upgrade_fields
except ImportError:  # the migrate image and Polyphemus load schemas without the SDK
    released_test_type = upgrade_fields = None

    def prompt_alone(data):
        return False


#: Test fields with nothing to convert them to, and what replaced each.
REPLACED_TEST_FIELDS: Mapping[str, str] = {
    "turns": "messages: [{role, content, files}], each reply's expectations in expect.replies",
    "prompt_id": "messages",
    "category_id": "topic: the category is the topic path's first level",
    "priority": "tags: tag the test, such as priority:high",
    "status_id": "tags: tag the test, such as needs-review",
}


class RefusesReplaced(BaseModel):
    """Refuses each field of ``replaced_fields`` a request sends, after ``_convert`` has read
    the ones that still have a meaning."""

    replaced_fields: ClassVar[Mapping[str, str]] = {}

    @classmethod
    def _convert(cls, data: Dict[str, Any]) -> Dict[str, Any]:
        return data

    @model_validator(mode="before")
    @classmethod
    def _read_replaced(cls, data: Any) -> Any:
        if not isinstance(data, Mapping):
            return data
        sent = [
            f"{field} was replaced by {by}"
            for field, by in cls.replaced_fields.items()
            if data.get(field) is not None
        ]
        if sent:
            raise ValueError("; ".join(sent) + ". Upgrade rhesis-sdk if it sent this.")
        return cls._convert({k: v for k, v in data.items() if k not in cls.replaced_fields})


class ReadsReleasedTest(RefusesReplaced):
    """A test request that also takes a test as 0.24.0 wrote it: ``prompt``, ``test_type``,
    ``test_configuration`` and ``category`` (``rhesis.sdk.spec.released``)."""

    replaced_fields = REPLACED_TEST_FIELDS

    @classmethod
    def _convert(cls, data: Dict[str, Any]) -> Dict[str, Any]:
        return upgrade_fields(data) if upgrade_fields else data


def is_simulated_type(test_type: Any) -> bool:
    """Whether 0.24.0's ``test_type`` asks for a simulated conversation."""
    kind = released_test_type(test_type) if released_test_type else test_type
    return getattr(kind, "name", None) == "MULTI_TURN"
