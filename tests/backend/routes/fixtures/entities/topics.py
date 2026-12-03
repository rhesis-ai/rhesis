"""
📚 Topic Fixtures

Fixtures for creating topic entities including hierarchical relationships.
"""

from typing import Any, Dict

import pytest
from faker import Faker
from fastapi import status
from fastapi.testclient import TestClient

from ...endpoints import APIEndpoints

fake = Faker()


@pytest.fixture
def sample_topic(authenticated_client: TestClient) -> Dict[str, Any]:
    """
    📚 Create a sample topic for testing

    Useful for tests that need a valid topic reference.
    """
    topic_data = {
        "name": fake.word().title() + " Test Topic",
        "description": fake.text(max_nb_chars=100),
    }

    response = authenticated_client.post(APIEndpoints.TOPICS.create, json=topic_data)
    assert response.status_code == status.HTTP_200_OK

    return response.json()

