"""Tests for file_import.service module (orchestrator)."""

import json
from unittest.mock import patch

import pytest

from rhesis.backend.app.services.file_import.service import ImportService
from rhesis.backend.app.services.file_import.storage import (
    ImportSessionStore,
)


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
            "Question": "input",
            "Subject": "topic",
            "Requirement": "requirement",
        }
        result = ImportService.parse(import_id, mapping)
        assert result["total_rows"] == 1
        assert "validation_summary" in result
        assert "preview" in result
        session = ImportSessionStore.get_session(import_id)
        assert session.parsed_rows[0]["topic"] == "Content"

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

    def test_questions_and_goals_confirm_into_one_set(
        self, test_db, test_org_id, authenticated_user_id
    ):
        rows = [
            {"topic": "T", "requirement": "R", "input": "A question"},
            {"topic": "T", "requirement": "R", "goal": "A goal"},
        ]
        test_set = self._confirm(test_db, test_org_id, authenticated_user_id, rows)

        assert sorted(test.simulate for test in test_set.tests) == [False, True]

    def test_written_messages_confirm_as_one_test(
        self, test_db, test_org_id, authenticated_user_id
    ):
        messages = [
            {"role": "user", "content": "Hi"},
            {"role": "assistant", "content": "Hello"},
            {"role": "user", "content": "Refund ORD-1"},
        ]
        rows = [{"topic": "T", "requirement": "R", "messages": json.dumps(messages)}]
        test_set = self._confirm(test_db, test_org_id, authenticated_user_id, rows)

        (test,) = test_set.tests
        assert [(m["role"], m["content"]) for m in test.messages] == [
            ("user", "Hi"),
            ("assistant", "Hello"),
            ("user", "Refund ORD-1"),
        ]

    def test_a_goal_next_to_an_input_confirms_without_a_simulation_or_requirement(
        self, test_db, test_org_id, authenticated_user_id
    ):
        rows = [{"topic": "T", "input": "My lamp broke", "goal": "Refunded"}]
        test_set = self._confirm(test_db, test_org_id, authenticated_user_id, rows)

        (test,) = test_set.tests
        assert (test.simulate, test.goal, test.requirement_id) == (False, None, None)
        assert [m["content"] for m in test.messages] == ["My lamp broke"]

    def test_an_unread_column_is_warned_in_the_preview(self):
        rows = [{"topic": "T", "input": "Hi", "owner": "qa"}]
        result = ImportService.analyze(
            file_bytes=json.dumps(rows).encode("utf-8"), filename="tests.json"
        )
        ImportService.parse(result["import_id"], {"topic": "topic", "input": "input"})

        session = ImportSessionStore.get_session(result["import_id"])
        assert session.row_errors == [[]]
        assert [w["field"] for w in session.row_warnings[0]] == ["owner"]


# ── ImportService.preview ────────────────────────────────────────


class TestImportServicePreview:
    def test_preview_pagination(self):
        data = [{"category": f"Cat{i}", "prompt_content": f"p{i}"} for i in range(30)]
        file_bytes = json.dumps(data).encode("utf-8")
        result = ImportService.analyze(file_bytes=file_bytes, filename="test.json")
        ImportService.parse(
            result["import_id"],
            {"category": "category", "prompt_content": "input"},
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
                    "prompt_content": "input",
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
            "Question": "input",
            "Subject": "topic",
            "Requirement": "requirement",
        }
        ImportService.parse(import_id, mapping)

        # Wipe in-memory cache
        ImportSessionStore._sessions.clear()

        session = ImportSessionStore.get_session(import_id)
        assert session is not None
        assert len(session.parsed_rows) == 1
        assert session.parsed_rows[0]["topic"] == "Content"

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
            "Question": "input",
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
            {"category": "category", "prompt_content": "input"},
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
