"""
Category Fixtures

Fixtures for creating category entities including hierarchical relationships.
"""

from typing import Any, Dict

import pytest
from faker import Faker
from fastapi import status
from fastapi.testclient import TestClient

from ...endpoints import APIEndpoints

fake = Faker()


@pytest.fixture
def sample_category(authenticated_client: TestClient) -> Dict[str, Any]:
    """
    Create a sample category for testing

    Useful for tests that need a valid category reference.
    """
    category_data = {
        "name": fake.word().title() + " Test Category",
        "description": fake.text(max_nb_chars=100),
    }

    response = authenticated_client.post(APIEndpoints.CATEGORIES.create, json=category_data)
    assert response.status_code == status.HTTP_200_OK

    return response.json()

