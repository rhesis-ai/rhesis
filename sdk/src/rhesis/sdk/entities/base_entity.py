import csv
import functools
import json
import logging
from typing import Any, Callable, ClassVar, Dict, Optional, TypeVar

import requests
from pydantic import BaseModel, ConfigDict

from rhesis.sdk.clients import APIClient, Endpoints, HTTPStatus, Methods
from rhesis.sdk.errors import RhesisAPIError

T = TypeVar("T")

logger = logging.getLogger(__name__)


def _detail_text(detail: Any) -> Optional[str]:
    """An API error's detail as text. A 422 lists its problems; each one's own message is
    under ``ctx.error`` when a validator raised it, else ``msg``."""
    if isinstance(detail, str):
        return detail
    if not isinstance(detail, list):
        return None
    problems = []
    for problem in detail:
        if not isinstance(problem, dict):
            continue
        context = problem.get("ctx")
        error = context.get("error") if isinstance(context, dict) else None
        text = error or problem.get("msg")
        if text:
            problems.append(str(text))
    return "; ".join(problems) or None


def odata_text(value: str) -> str:
    """``value`` as a text in an OData filter, where a quote inside it is doubled."""
    return "'" + value.replace("'", "''") + "'"


def handle_http_errors(func: Callable[..., T]) -> Callable[..., T]:
    """Decorator to handle HTTP errors in API requests.

    Logs safe diagnostic info (status, URL, method, response body) and raises
    RhesisAPIError. Never logs request headers or request body to avoid
    leaking credentials.
    """

    @functools.wraps(func)
    def wrapper(self_or_cls: Any, *args: Any, **kwargs: Any) -> T:
        try:
            return func(self_or_cls, *args, **kwargs)
        except requests.exceptions.HTTPError as e:
            content = e.response.content
            if isinstance(content, bytes):
                content = content.decode()
            logger.error(f"HTTP error occurred: {e}")
            logger.error(f"Response content: {content}")
            logger.error(f"Request URL: {e.response.request.url}")
            logger.error(f"Request method: {e.response.request.method}")
            message = str(e)
            try:
                detail = _detail_text(json.loads(content).get("detail"))
                if detail:
                    message = f"{message}: {detail}"
            except (json.JSONDecodeError, TypeError, AttributeError):
                pass
            # The backend's 403 names the project but not where the SDK got it from.
            project_id = e.response.request.headers.get("X-Project-Id")
            if e.response.status_code == HTTPStatus.FORBIDDEN and project_id:
                message = (
                    f"{message} (requests are scoped to project {project_id}, "
                    "set by RHESIS_PROJECT_ID or rhesis.sdk.project_id)"
                )
            raise RhesisAPIError(
                message=message,
                status_code=e.response.status_code,
                response_content=content,
            ) from e

    return wrapper


class BaseEntity(BaseModel):
    """Base class for API entity interactions.

    This class provides basic CRUD operations for interacting with REST API endpoints.
    It handles authentication and common HTTP operations.

    Attributes:
        client (Client): The Rhesis API client instance
        headers (Dict[str, str]): HTTP headers for API requests.
    """

    model_config = ConfigDict(validate_assignment=True)

    endpoint: ClassVar[Endpoints]
    _push_required_fields: ClassVar[tuple[str, ...]] = ()
    _write_only_fields: ClassVar[tuple[str, ...]] = ()
    # Server-owned fields a response carries and a push never sends.
    _read_only_fields: ClassVar[tuple[str, ...]] = ()

    def __str__(self) -> str:
        """Return a string representation of the entity."""
        return self.model_dump_json(indent=2)

    @classmethod
    def _delete(cls, id: str) -> bool:
        """Delete the entity from the database."""
        client = APIClient()
        try:
            client.send_request(
                endpoint=cls.endpoint,
                method=Methods.DELETE,
                url_params=id,
            )
            return True
        except requests.exceptions.HTTPError as e:
            if e.response.status_code == HTTPStatus.NOT_FOUND:
                return False
            else:
                raise e

    @classmethod
    def _update(cls, id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        """Push the entity to the database."""
        client = APIClient()
        response = client.send_request(
            endpoint=cls.endpoint,
            method=Methods.PUT,
            url_params=id,
            data=data,
        )
        return response

    @classmethod
    def _create(cls, data: Dict[str, Any]) -> Dict[str, Any]:
        client = APIClient()
        response = client.send_request(
            endpoint=cls.endpoint,
            method=Methods.POST,
            data=data,
        )
        return response

    @classmethod
    def _pull(cls, id: str) -> Dict[str, Any]:
        """Pull entity data from the database and validate against schema."""
        client = APIClient()
        response = client.send_request(
            endpoint=cls.endpoint,
            method=Methods.GET,
            url_params=id,
        )
        # Validate response using Pydantic - automatically filters fields not in schema
        validated_instance = cls.model_validate(response)
        return validated_instance.model_dump(mode="json")

    def _validate_push_requirements(self) -> None:
        """Validate that required fields for push are set.

        Raises:
            ValueError: If any required field is None or empty.
        """
        if not self._push_required_fields:
            return

        missing = [
            field for field in self._push_required_fields if getattr(self, field, None) is None
        ]
        if missing:
            raise ValueError(f"Required fields for push: {', '.join(missing)}")

    def _push_payload(self) -> Dict[str, Any]:
        """The body a push sends, before write-only and read-only fields are dropped."""
        return self.model_dump(mode="json", exclude_none=True)

    @handle_http_errors
    def push(self) -> Optional[Dict[str, Any]]:
        """Save the entity to the database."""
        self._validate_push_requirements()
        data = self._push_payload()

        # Exclude write-only fields that are None to avoid clearing backend values
        for field in self._write_only_fields:
            if field in data and data[field] is None:
                del data[field]

        for field in self._read_only_fields:
            data.pop(field, None)

        # id is server-owned: it addresses the resource in the URL, never in the body.
        entity_id = data.pop("id", None)
        data.pop("nano_id", None)

        if entity_id is not None:
            response = self._update(entity_id, data)
        else:
            response = self._create(data)
            self.id = response["id"]

        return response

    def pull(self) -> "BaseEntity":
        """Pull the entity from the database and update this instance.

        Returns:
            BaseEntity: Returns self for method chaining.
        """
        data = self.model_dump(mode="json")
        if "id" not in data or data["id"] is None:
            raise ValueError("Entity has no ID")

        pulled_data = self._pull(data["id"])
        # Update self with validated data (already filtered by _pull)
        # Skip write-only fields to preserve local values not returned by API
        for field, value in pulled_data.items():
            if field in self._write_only_fields:
                continue
            setattr(self, field, value)

        return self

    def delete(self) -> bool:
        """Delete the entity from the database."""
        data = self.model_dump(mode="json")
        if "id" not in data or data["id"] is None:
            raise ValueError("Entity has no ID")

        return self._delete(data["id"])

    def to_dict(self) -> Dict[str, Any]:
        """Convert the entity to a dictionary."""
        return self.model_dump(mode="json")

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "BaseEntity":
        """Create an entity from a dictionary."""
        return cls(**data)

    def to_csv(self, filename: str) -> None:
        """Write the entity to a CSV file (header + data row).

        Args:
            filename: Path to write the CSV file.
        """
        data = self.model_dump(mode="json")
        with open(filename, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=data.keys())
            writer.writeheader()
            writer.writerow(data)

    @classmethod
    def from_csv(cls, filename: str) -> "BaseEntity":
        """Create an entity from a CSV file.

        Args:
            filename: Path to the CSV file to read.

        Returns:
            An instance of the entity populated with data from the first row.
        """
        with open(filename, "r", newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            row = next(reader)
        return cls(**row)
