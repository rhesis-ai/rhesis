"""Tests for file_import.service module (orchestrator)."""

import json
from unittest.mock import patch

import pytest

from rhesis.backend.app.services.file_import.builder import rows_to_test_data
from rhesis.backend.app.services.file_import.service import ImportService
from rhesis.backend.app.services.file_import.storage import (
    ImportSessionStore,
)
from rhesis.backend.app.services.file_import.transforms import apply_mapping, normalize_row


@pytest.fixture(autouse=True)
def clear_sessions(tmp_path):
    """Ensure a clean session store for each test.

    Patches the disk session directory to a per-test temp folder
    so tests never interfere with each other or with real sessions.
    """
    ImportSessionStore._sessions.clear()
    with patch(
        "rhesis.backend.app.services.file_import.storage._SESSION_DIR",
        str(tmp_path),
    ):
        yield
    ImportSessionStore._sessions.clear()


# ── apply_mapping ────────────────────────────────────────────────


class TestApplyMapping:
    def test_renames_columns(self):
        rows = [{"Question": "hi", "Cat": "Safety"}]
        mapping = {"Question": "prompt_content", "Cat": "category"}
        result = apply_mapping(rows, mapping)
        assert result[0]["prompt_content"] == "hi"
        assert result[0]["category"] == "Safety"

    def test_unmapped_preserved(self):
        rows = [{"prompt": {"content": "hi"}, "extra": "val"}]
        mapping = {}
        result = apply_mapping(rows, mapping)
        assert result[0]["prompt"]["content"] == "hi"
        assert result[0]["extra"] == "val"

    def test_empty_mapping(self):
        rows = [{"a": 1}]
        result = apply_mapping(rows, {})
        assert result == rows


# ── normalize_row ────────────────────────────────────────────────


class TestNormalizeRow:
    def test_flat_to_nested(self):
        row = {
            "prompt_content": "test prompt",
            "expected_response": "response",
            "language_code": "en",
            "category": "Safety",
        }
        result = normalize_row(row)
        assert "prompt" in result
        assert result["prompt"]["content"] == "test prompt"
        assert result["prompt"]["expected_response"] == "response"
        assert result["prompt"]["language_code"] == "en"
        assert "prompt_content" not in result

    def test_already_nested(self):
        row = {
            "prompt": {"content": "already nested"},
            "category": "Safety",
        }
        result = normalize_row(row)
        assert result["prompt"]["content"] == "already nested"

    def test_prompt_content_is_dict(self):
        row = {
            "prompt_content": {"content": "actual text"},
            "category": "Safety",
        }
        result = normalize_row(row)
        assert result["prompt"]["content"] == "actual text"
        assert isinstance(result["prompt"]["content"], str)

    def test_double_nested_prompt_content(self):
        row = {
            "prompt": {"content": {"content": "actual text", "language_code": "fr"}},
            "category": "Safety",
        }
        result = normalize_row(row)
        assert result["prompt"]["content"] == "actual text"
        assert result["prompt"]["language_code"] == "fr"
        assert isinstance(result["prompt"]["content"], str)

    def test_parses_test_configuration_json_string(self):
        row = {
            "category": "Safety",
            "topic": "Content",
            "requirement": "Refusal",
            "test_configuration": '{"goal": "Test goal", "instructions": "Do X"}',
        }
        result = normalize_row(row)
        assert result["test_configuration"] == {
            "goal": "Test goal",
            "instructions": "Do X",
        }


# ── rows_to_test_data ────────────────────────────────────────────


class TestRowsToTestData:
    def test_converts_rows(self):
        rows = [
            {
                "category": "Safety",
                "topic": "Content",
                "requirement": "Refusal",
                "prompt": {"content": "test"},
            }
        ]
        result = rows_to_test_data(rows)
        assert len(result) == 1
        assert "category" not in result[0]
        assert result[0]["topic"] == "Content"
        assert result[0]["prompt"]["content"] == "test"

    def test_skips_empty_rows(self):
        rows = [
            {},
            {"category": "", "topic": "", "requirement": ""},
            {
                "category": "Safety",
                "topic": "Content",
                "requirement": "Refusal",
                "prompt": {"content": "valid"},
            },
        ]
        result = rows_to_test_data(rows)
        assert len(result) == 1

    def test_double_nested_prompt_flattened(self):
        rows = [
            {
                "category": "Safety",
                "topic": "Content",
                "requirement": "Refusal",
                "prompt": {"content": {"content": "actual text"}},
            }
        ]
        result = rows_to_test_data(rows)
        assert len(result) == 1
        assert result[0]["prompt"]["content"] == "actual text"
        assert isinstance(result[0]["prompt"]["content"], str)

    def test_missing_labels_stay_blank(self):
        rows = [{"prompt": {"content": "test"}}]
        result = rows_to_test_data(rows)
        assert len(result) == 1
        assert result[0]["topic"] == ""
        assert result[0]["requirement"] == ""

    def test_one_file_mixes_questions_and_conversations(self):
        rows = [
            {"topic": "T", "requirement": "R", "prompt": {"content": "A question"}},
            {"topic": "T", "requirement": "R", "goal": "A goal"},
        ]
        question, conversation = rows_to_test_data(rows)
        assert question["prompt"]["content"] == "A question"
        assert "test_configuration" not in question
        assert conversation["test_configuration"]["goal"] == "A goal"
        assert "prompt" not in conversation

    def test_test_configuration_json_string_parsed(self):
        rows = [
            {
                "category": "Safety",
                "topic": "Content",
                "requirement": "Refusal",
                "test_configuration": '{"goal": "Probe the model", "instructions": "Ask"}',
            }
        ]
        result = rows_to_test_data(rows)
        assert len(result) == 1
        assert result[0]["test_configuration"] == {
            "goal": "Probe the model",
            "instructions": "Ask",
        }

    def test_includes_turn_fields_from_flat_rows(self):
        rows = [
            {
                "category": "Safety",
                "topic": "Content",
                "requirement": "Refusal",
                "goal": "Test goal",
                "min_turns": 3,
                "max_turns": 8,
            }
        ]
        result = rows_to_test_data(rows)
        assert len(result) == 1
        config = result[0]["test_configuration"]
        assert config["goal"] == "Test goal"
        assert config["min_turns"] == 3
        assert config["max_turns"] == 8

    def test_includes_turn_fields_from_csv_strings(self):
        rows = [
            {
                "category": "Safety",
                "topic": "Content",
                "requirement": "Refusal",
                "goal": "Test goal",
                "min_turns": "2",
                "max_turns": "15",
            }
        ]
        result = rows_to_test_data(rows)
        assert len(result) == 1
        config = result[0]["test_configuration"]
        assert config["min_turns"] == 2
        assert config["max_turns"] == 15

    def test_omits_empty_turn_fields(self):
        rows = [
            {
                "category": "Safety",
                "topic": "Content",
                "requirement": "Refusal",
                "goal": "Test goal",
                "min_turns": "",
                "max_turns": "",
            }
        ]
        result = rows_to_test_data(rows)
        assert len(result) == 1
        config = result[0]["test_configuration"]
        assert "min_turns" not in config
        assert "max_turns" not in config


# ── ImportService.analyze ────────────────────────────────────────


class TestImportServiceAnalyze:
    def test_analyze_json(self):
        data = [
            {
                "category": "Safety",
                "topic": "Content",
                "requirement": "Refusal",
                "prompt_content": "test",
            }
        ]
        file_bytes = json.dumps(data).encode("utf-8")
        result = ImportService.analyze(
            file_bytes=file_bytes,
            filename="tests.json",
        )
        assert "import_id" in result
        assert result["file_info"]["format"] == "json"
        assert "headers" in result
        assert "suggested_mapping" in result

    def test_analyze_csv(self):
        csv_content = "category,topic,requirement,prompt_content\nSafety,Content,Refusal,test\n"
        result = ImportService.analyze(
            file_bytes=csv_content.encode("utf-8"),
            filename="tests.csv",
        )
        assert result["file_info"]["format"] == "csv"
        assert "category" in result["headers"]

    def test_analyze_creates_session(self):
        data = [{"category": "Safety"}]
        file_bytes = json.dumps(data).encode("utf-8")
        result = ImportService.analyze(
            file_bytes=file_bytes,
            filename="tests.json",
        )
        session = ImportSessionStore.get_session(result["import_id"])
        assert session is not None
        assert session.filename == "tests.json"

    def test_analyze_llm_available_false_without_db(self):
        data = [{"category": "Safety"}]
        file_bytes = json.dumps(data).encode("utf-8")
        result = ImportService.analyze(
            file_bytes=file_bytes,
            filename="tests.json",
            db=None,
            user=None,
        )
        assert result["llm_available"] is False


# ── ImportService.parse ──────────────────────────────────────────


class TestImportServiceParse:
    def _setup_session(self):
        data = [
            {
                "Question": "test prompt",
                "Cat": "Safety",
                "Subject": "Content",
                "Requirement": "Refusal",
            }
        ]
        file_bytes = json.dumps(data).encode("utf-8")
        result = ImportService.analyze(
            file_bytes=file_bytes,
            filename="tests.json",
        )
        return result["import_id"]

    def test_parse_with_mapping(self):
        import_id = self._setup_session()
        mapping = {
            "Question": "prompt_content",
            "Cat": "category",
            "Subject": "topic",
            "Requirement": "requirement",
        }
        result = ImportService.parse(import_id, mapping)
        assert result["total_rows"] == 1
        assert "validation_summary" in result
        assert "preview" in result
        assert "test_type_warning" not in result
        session = ImportSessionStore.get_session(import_id)
        assert session.parsed_rows[0]["topic"] == "Safety/Content"
        assert "test_type" not in session.parsed_rows[0]

    def test_parse_nonexistent_session(self):
        with pytest.raises(ValueError, match="not found"):
            ImportService.parse("nonexistent", {})


# ── ImportService.confirm ────────────────────────────────────────


class TestImportServiceConfirm:
    def _confirm(self, db, org_id, user_id, rows):
        result = ImportService.analyze(
            file_bytes=json.dumps(rows).encode("utf-8"), filename="tests.json", user_id=user_id
        )
        mapping = {key: key for key in rows[0]} | {key: key for key in rows[-1]}
        ImportService.parse(result["import_id"], mapping, user_id=user_id)
        return ImportService.confirm(result["import_id"], db, org_id, user_id)

    def test_questions_and_goals_confirm_into_one_untyped_set(
        self, test_db, test_org_id, authenticated_user_id
    ):
        from rhesis.backend.app import models

        rows = [
            {"topic": "T", "requirement": "R", "prompt_content": "A question"},
            {"topic": "T", "requirement": "R", "goal": "A goal"},
        ]
        test_set = self._confirm(test_db, test_org_id, authenticated_user_id, rows)

        assert test_set.test_set_type_id is None
        kinds = {
            test_db.get(models.TypeLookup, test.test_type_id).type_value for test in test_set.tests
        }
        assert kinds == {"Single-Turn", "Multi-Turn"}

    def test_one_kind_types_the_set(self, test_db, test_org_id, authenticated_user_id):
        from rhesis.backend.app import models

        rows = [{"topic": "T", "requirement": "R", "goal": "A goal"}]
        test_set = self._confirm(test_db, test_org_id, authenticated_user_id, rows)

        set_type = test_db.get(models.TypeLookup, test_set.test_set_type_id)
        assert set_type.type_value == "Multi-Turn"


# ── ImportService.preview ────────────────────────────────────────


class TestImportServicePreview:
    def test_preview_pagination(self):
        data = [{"category": f"Cat{i}", "prompt_content": f"p{i}"} for i in range(30)]
        file_bytes = json.dumps(data).encode("utf-8")
        result = ImportService.analyze(file_bytes=file_bytes, filename="test.json")
        ImportService.parse(
            result["import_id"],
            {"category": "category", "prompt_content": "prompt_content"},
        )
        page = ImportService.preview(result["import_id"], page=1, page_size=10)
        assert page is not None
        assert page["total_rows"] == 30
        assert len(page["rows"]) == 10


# ── ImportService.cancel ─────────────────────────────────────────


class TestImportServiceCancel:
    def test_cancel(self):
        data = [{"x": 1}]
        file_bytes = json.dumps(data).encode("utf-8")
        result = ImportService.analyze(file_bytes=file_bytes, filename="test.json")
        assert ImportService.cancel(result["import_id"]) is True
        assert ImportSessionStore.get_session(result["import_id"]) is None

    def test_cancel_nonexistent(self):
        assert ImportService.cancel("nope") is False


# ── Session ownership in service layer ───────────────────────────


class TestServiceOwnership:
    def test_analyze_stores_owner(self):
        data = [{"category": "Safety"}]
        file_bytes = json.dumps(data).encode("utf-8")
        result = ImportService.analyze(
            file_bytes=file_bytes,
            filename="test.json",
            user_id="user-A",
            organization_id="org-A",
        )
        session = ImportSessionStore.get_session(result["import_id"], user_id="user-A")
        assert session is not None
        assert session.user_id == "user-A"
        assert session.organization_id == "org-A"

    def test_parse_rejects_wrong_user(self):
        data = [{"category": "Safety"}]
        file_bytes = json.dumps(data).encode("utf-8")
        result = ImportService.analyze(
            file_bytes=file_bytes,
            filename="test.json",
            user_id="user-A",
        )
        with pytest.raises(ValueError, match="not found"):
            ImportService.parse(
                result["import_id"],
                {"category": "category"},
                user_id="user-B",
            )

    def test_cancel_rejects_wrong_user(self):
        data = [{"category": "Safety"}]
        file_bytes = json.dumps(data).encode("utf-8")
        result = ImportService.analyze(
            file_bytes=file_bytes,
            filename="test.json",
            user_id="user-A",
        )
        assert ImportService.cancel(result["import_id"], user_id="user-B") is False
        # Session still exists for the owner
        assert ImportSessionStore.get_session(result["import_id"], user_id="user-A") is not None


# ── Row count limits ─────────────────────────────────────────────


class TestRowCountLimits:
    @patch(
        "rhesis.backend.app.services.file_import.service.MAX_ROWS_PER_IMPORT",
        5,
    )
    def test_parse_rejects_too_many_rows(self):
        """Parse raises ValueError when file exceeds row limit."""
        data = [{"category": f"Cat{i}", "prompt_content": f"p{i}"} for i in range(10)]
        file_bytes = json.dumps(data).encode("utf-8")
        result = ImportService.analyze(file_bytes=file_bytes, filename="big.json")
        with pytest.raises(ValueError, match="exceeds"):
            ImportService.parse(
                result["import_id"],
                {
                    "category": "category",
                    "prompt_content": "prompt_content",
                },
            )


# ── Service-level disk persistence ──────────────────────────────


class TestServiceDiskPersistence:
    """Service methods persist state to disk, surviving memory clears."""

    def test_analyze_persists_to_disk(self):
        """analyze() writes session to disk; survives memory clear."""
        data = [
            {
                "category": "Safety",
                "topic": "Content",
                "requirement": "Refusal",
                "prompt_content": "test",
            }
        ]
        file_bytes = json.dumps(data).encode("utf-8")
        result = ImportService.analyze(
            file_bytes=file_bytes,
            filename="test.json",
            user_id="user-A",
        )
        import_id = result["import_id"]

        # Wipe in-memory cache
        ImportSessionStore._sessions.clear()

        # Session should be restored from disk
        session = ImportSessionStore.get_session(import_id, user_id="user-A")
        assert session is not None
        assert session.filename == "test.json"
        assert session.suggested_mapping is not None
        assert session.mapping_confidence is not None

    def test_parse_persists_to_disk(self):
        """parse() writes parsed rows to disk; survives memory clear."""
        data = [
            {
                "Question": "test prompt",
                "Cat": "Safety",
                "Subject": "Content",
                "Requirement": "Refusal",
            }
        ]
        file_bytes = json.dumps(data).encode("utf-8")
        result = ImportService.analyze(file_bytes=file_bytes, filename="test.json")
        import_id = result["import_id"]
        mapping = {
            "Question": "prompt_content",
            "Cat": "category",
            "Subject": "topic",
            "Requirement": "requirement",
        }
        ImportService.parse(import_id, mapping)

        # Wipe in-memory cache
        ImportSessionStore._sessions.clear()

        session = ImportSessionStore.get_session(import_id)
        assert session is not None
        assert len(session.parsed_rows) == 1
        assert session.parsed_rows[0]["topic"] == "Safety/Content"

    def test_parse_after_memory_clear(self):
        """analyze → clear memory → parse still works (disk reload)."""
        data = [
            {
                "Question": "test prompt",
                "Cat": "Safety",
                "Subject": "Content",
                "Requirement": "Refusal",
            }
        ]
        file_bytes = json.dumps(data).encode("utf-8")
        result = ImportService.analyze(file_bytes=file_bytes, filename="test.json")
        import_id = result["import_id"]

        # Simulate server restart
        ImportSessionStore._sessions.clear()

        mapping = {
            "Question": "prompt_content",
            "Cat": "category",
            "Subject": "topic",
            "Requirement": "requirement",
        }
        parse_result = ImportService.parse(import_id, mapping)
        assert parse_result["total_rows"] == 1
        assert "preview" in parse_result

    def test_preview_after_memory_clear(self):
        """analyze → parse → clear memory → preview still works."""
        data = [{"category": f"Cat{i}", "prompt_content": f"p{i}"} for i in range(5)]
        file_bytes = json.dumps(data).encode("utf-8")
        result = ImportService.analyze(file_bytes=file_bytes, filename="test.json")
        import_id = result["import_id"]
        ImportService.parse(
            import_id,
            {"category": "category", "prompt_content": "prompt_content"},
        )

        # Simulate server restart
        ImportSessionStore._sessions.clear()

        page = ImportService.preview(import_id, page=1, page_size=10)
        assert page is not None
        assert page["total_rows"] == 5

    def test_cancel_after_memory_clear(self):
        """analyze → clear memory → cancel still works (disk cleanup)."""
        data = [{"category": "Safety"}]
        file_bytes = json.dumps(data).encode("utf-8")
        result = ImportService.analyze(file_bytes=file_bytes, filename="test.json")
        import_id = result["import_id"]

        # Simulate server restart
        ImportSessionStore._sessions.clear()

        assert ImportService.cancel(import_id) is True
        # Should be gone from both memory and disk
        assert ImportSessionStore.get_session(import_id) is None
