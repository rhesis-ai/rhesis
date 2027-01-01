from typing import Any, Generic, Optional, Type, TypeVar

from requests.exceptions import HTTPError

from rhesis.sdk.clients import APIClient, Endpoints, HTTPStatus, Methods
from rhesis.sdk.entities.base_entity import BaseEntity, handle_http_errors, odata_text

T = TypeVar("T", bound=BaseEntity)

#: The most records the API returns at once.
_PAGE_SIZE = 100


class BaseCollection(Generic[T]):
    """Base class for API collection interactions.

    This class provides basic CRUD operations for interacting with REST API endpoints.
    It handles authentication and common HTTP operations.
    """

    endpoint: Endpoints
    entity_class: Type[T]

    @classmethod
    def _from_api(cls, record: Any) -> T:
        """One record of a response, keeping only the fields the entity has."""
        return cls.entity_class.model_validate(record)

    @classmethod
    @handle_http_errors
    def all(cls, filter: Optional[str] = None, limit: Optional[int] = None) -> list[Any]:
        """Retrieve all records from the API for the given endpoint, reading every page.

        Args:
            filter: Optional OData filter string to filter results
                   (e.g., "tolower(name) eq 'test'" or "status eq 'active'")
            limit: The most records to return, such as the 50 newest test runs

        Returns:
            List of records matching the filter, or all records if no filter is provided
        """
        return [cls._from_api(record) for record in cls._records(filter, limit)]

    @classmethod
    def _records(cls, filter: Optional[str] = None, limit: Optional[int] = None) -> list[dict]:
        """Every page of records, as the API returns them."""
        client = APIClient()
        params: dict[str, Any] = {"$filter": filter} if filter else {}
        # By id: a record created while reading shifts the pages.
        records: dict[str, Any] = {}
        skip, previous = 0, None
        while limit is None or len(records) < limit:
            page = client.send_request(
                endpoint=cls.endpoint,
                method=Methods.GET,
                params={**params, "skip": skip, "limit": _PAGE_SIZE},
            )
            ids = [str(record["id"]) for record in page]
            records.update(zip(ids, page, strict=True))
            # The same page again: a route that returns everything at once.
            if len(page) < _PAGE_SIZE or ids == previous:
                break
            skip, previous = skip + _PAGE_SIZE, ids

        return list(records.values())[:limit]

    @classmethod
    @handle_http_errors
    def first(cls) -> Optional[T]:
        """Retrieve the first record from the API.

        Returns:
            The first record, or None if no records found.

        Raises:
            RhesisAPIError: If the API request fails.
        """
        client = APIClient()

        response = client.send_request(
            endpoint=cls.endpoint,
            method=Methods.GET,
            params={"limit": 1},
        )

        if response and len(response) > 0:
            return cls._from_api(response[0])
        return None

    @classmethod
    def pull(cls, id: Optional[str] = None, name: Optional[str] = None) -> T:
        """Pull entity data from the platform by ID or name.

        Either 'id' or 'name' must be provided.

        Args:
            id: The ID of the entity to pull
            name: The name of the entity to pull (case-insensitive)

        Returns:
            T: An instance of the entity class

        Raises:
            ValueError: If neither id nor name is provided, or if name matches multiple entities
        """
        if not id and not name:
            raise ValueError("Either id or name must be provided")

        client = APIClient()

        if id:
            response = client.send_request(
                endpoint=cls.endpoint,
                method=Methods.GET,
                url_params=id,
            )
        else:
            # name is guaranteed to be not None here due to the check above
            assert name is not None
            response = client.send_request(
                endpoint=cls.endpoint,
                method=Methods.GET,
                params={"$filter": f"tolower(name) eq {odata_text(name.lower())}"},
            )
            if isinstance(response, list):
                if len(response) == 0:
                    raise ValueError(f"No entity found with name '{name}'")
                if len(response) > 1:
                    # Extract IDs from the matching entities to help the user
                    matching_ids = [item.get("id") for item in response if "id" in item]
                    ids_message = (
                        f" Matching entity IDs: {', '.join(map(str, matching_ids))}"
                        if matching_ids
                        else ""
                    )
                    raise ValueError(
                        f"More than one entity found with name '{name}'. "
                        f"Entity names must be unique. "
                        f"Please use the entity id instead.{ids_message}"
                    )
                response = response[0]

        return cls._from_api(response)

    @classmethod
    def exists(cls, id: str) -> bool:
        """Check if an entity exists."""
        client = APIClient()
        try:
            response = client.send_request(
                endpoint=cls.endpoint,
                method=Methods.GET,
                url_params=id,
            )
            return response is not None
        except HTTPError as e:
            # Get the HTTP status code
            if e.response.status_code == HTTPStatus.NOT_FOUND:
                return False
            else:
                raise e
