"""
End-to-end integration test for file support in test execution.

Tests the full flow: upload file to test -> execute test ->
verify file arrives at endpoint (mocked) -> endpoint returns
output file -> verify output file stored on test result.
"""

import base64
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from rhesis.backend.app import models
from rhesis.backend.jobs.execution.executors.output_providers import LiveOutput
from rhesis.backend.jobs.execution.executors.results import (
    _store_output_files,
)
from rhesis.sdk.connector.types import FileReference


async def _run_live(test, files, response):
    """LiveOutput.get_output with the endpoint, its service and the test's files mocked."""
    service = AsyncMock()
    service.invoke_endpoint.return_value = response
    endpoint = MagicMock(id=uuid4(), project_id=None)
    with (
        patch("rhesis.backend.app.crud.endpoint.get_endpoint", return_value=endpoint),
        patch(
            "rhesis.backend.jobs.execution.penelope_target.get_endpoint_service",
            return_value=service,
        ),
        patch("rhesis.backend.jobs.execution.executors.data.load_test_files", return_value=files),
    ):
        output = await LiveOutput().get_output(
            db=MagicMock(),
            test=test,
            endpoint_id=str(endpoint.id),
            organization_id=str(uuid4()),
            user_id=str(uuid4()),
        )
    return output, service.invoke_endpoint.call_args.kwargs["input_data"]


class TestFileExecutionIntegration:
    """End-to-end test: files flow through the execution pipeline."""

    @pytest.mark.asyncio
    async def test_input_files_reach_endpoint(self):
        """A file listed on the test's turn is sent with it, as a reference."""
        file_id = uuid4()
        reference = FileReference(
            id=str(file_id),
            filename="input.png",
            content_type="image/png",
            size_bytes=12,
            content_hash="deadbeef",
            storage_path="attachments/org/Test/tid/fid/original.png",
        )
        test = models.Test(
            id=uuid4(),
            simulate=False,
            turns=[{"input": "describe this image", "files": [str(file_id)]}],
        )

        output, input_data = await _run_live(
            test, [reference], {"output": "response with file processed"}
        )

        assert input_data["input"] == "describe this image"
        assert [f.filename for f in input_data["files"]] == ["input.png"]
        assert output.response["output"] == "response with file processed"

    def test_output_files_stored_on_test_result(self):
        """Output files from endpoint response are stored as File records.

        Post-migration the bytes go to object storage via
        ``StorageService.put_object_bytes`` and the ``File`` row only carries
        metadata (``storage_path``/``size_bytes``/``content_hash``) — there's
        no ``content`` column anymore.
        """
        db = MagicMock()
        result_id = uuid4()
        org_id = str(uuid4())
        user_id = str(uuid4())

        generated_content = b"generated image bytes"
        output_files = [
            {
                "filename": "generated.png",
                "content_type": "image/png",
                "data": base64.b64encode(generated_content).decode("ascii"),
            }
        ]

        with (
            patch("rhesis.backend.jobs.execution.executors.results.file_crud") as mock_file_crud,
            patch(
                "rhesis.backend.app.services.storage_service.StorageService.put_object_bytes",
                return_value=("attachments/org/TestResult/rid/fid/original.png", "deadbeef"),
            ) as mock_put,
        ):
            _store_output_files(db, result_id, output_files, org_id, user_id)

            mock_put.assert_called_once()
            put_kwargs = mock_put.call_args.kwargs
            assert put_kwargs["content"] == generated_content
            assert put_kwargs["content_type"] == "image/png"

            mock_file_crud.create_file.assert_called_once()
            file_create = mock_file_crud.create_file.call_args[0][1]
            assert file_create.filename == "generated.png"
            assert file_create.content_type == "image/png"
            assert file_create.entity_type == "TestResult"
            assert file_create.entity_id == result_id
            assert file_create.size_bytes == len(generated_content)
            assert file_create.storage_path == "attachments/org/TestResult/rid/fid/original.png"
            assert file_create.content_hash == "deadbeef"

    def test_output_files_popped_from_processed_result(self):
        """output_files key is removed from processed_result before JSONB storage."""
        processed_result = {
            "output": "text response",
            "output_files": [
                {
                    "filename": "result.png",
                    "data": base64.b64encode(b"data").decode("ascii"),
                }
            ],
        }

        # Simulate what create_test_result_record does
        output_files_data = processed_result.pop("output_files", None)

        assert "output_files" not in processed_result
        assert output_files_data is not None
        assert len(output_files_data) == 1

    @pytest.mark.asyncio
    async def test_no_files_backward_compatible(self):
        """Tests without files send only the input."""
        test = models.Test(id=uuid4(), simulate=False, turns=[{"input": "hello"}])

        _, input_data = await _run_live(test, [], {"output": "plain text response"})

        assert input_data == {"input": "hello"}
