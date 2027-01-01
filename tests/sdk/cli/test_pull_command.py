"""`rhesis pull`: a test set made on Rhesis becomes a file."""

import json

import pytest

from rhesis.sdk.cli import main
from rhesis.sdk.entities.test_set import TestSet
from tests.sdk.cli.conftest import Reply

SET_ID = "11111111-1111-4111-8111-111111111111"


def a_row(number, content=None, **more):
    return {
        "id": f"test-{number}",
        "prompt": {"content": content or f"Question {number}?", "expected_response": "30 days"},
        "test_type": {"type_value": "Single-Turn"},
        "topic": {"name": "Refunds"},
        "test_configuration": None,
        "test_metadata": None,
        **more,
    }


@pytest.fixture
def stored(api, api_key):
    """The platform's test set; change ``tests`` or ``sets`` to change it."""

    class Stored:
        sets = [{"id": SET_ID, "name": "Refund checks", "description": "Money back"}]
        tests = [a_row(1), a_row(2)]
        calls = staticmethod(api.calls)
        route = staticmethod(api.route)

    def page(request):
        skip, limit = int(request.query["skip"]), int(request.query["limit"])
        return Reply(body=Stored.tests[skip : skip + limit])

    def sync(request):
        tests = [
            {"key": key, "id": test_id, "created": False}
            for key, test_id in request.json["pulled_from"]["tests"].items()
        ]
        body = {"id": SET_ID, "key": request.json["key"], "tests": tests, "metrics": []}
        return Reply(body={**body, "shown": False, "shown_branch": None})

    api.route("GET", "/test_sets/", lambda _: Reply(body=Stored.sets))
    api.route("GET", f"/test_sets/{SET_ID}", lambda _: Reply(body=Stored.sets[0]))
    api.route("GET", f"/test_sets/{SET_ID}/tests", page)
    api.route("GET", f"/test_sets/{SET_ID}/metrics", Reply(body=[{"id": "m-1", "name": "Tone"}]))
    api.route("POST", "/test_sets/sync", sync)
    return Stored


@pytest.fixture
def folder(repo):
    return repo / ".rhesis" / "test-sets"


def sync_body(stored):
    return stored.calls("POST", "/test_sets/sync")[0].json


def test_pull_writes_the_file_and_names_the_rows_it_came_from(stored, folder, capsys):
    assert main(["pull", "Refund checks"]) == 0

    written = TestSet.from_yaml(folder / "refund-checks.yaml")
    assert (written.name, written.description) == ("Refund checks", "Money back")
    assert written.metrics == ["Tone"]
    assert [t.prompt.content for t in written.tests] == ["Question 1?", "Question 2?"]
    assert sync_body(stored)["pulled_from"] == {
        "test_set_id": SET_ID,
        "tests": {"question-1": "test-1", "question-2": "test-2"},
    }
    assert sync_body(stored)["source"]["path"] == ".rhesis/test-sets/refund-checks.yaml"
    assert (
        stored.calls("GET", "/test_sets/")[0].query["$filter"] == "tolower(name) eq 'refund checks'"
    )
    out = capsys.readouterr().out
    assert "Wrote .rhesis/test-sets/refund-checks.yaml: 2 tests" in out
    assert "stays as it was until the default branch has the file" in out


def test_pull_by_id_under_another_name(stored, folder, capsys):
    assert main(["pull", SET_ID, "--as", "refunds", "--json"]) == 0
    assert (folder / "refunds.yaml").exists()
    assert json.loads(capsys.readouterr().out)["key"] == "refunds"


def test_every_page_is_read(stored, folder):
    stored.tests = [a_row(n) for n in range(200)]
    assert main(["pull", SET_ID]) == 0
    assert len(sync_body(stored)["pulled_from"]["tests"]) == 200


def test_a_refused_pull_leaves_no_file(stored, folder, capsys):
    refusal = {"detail": "Can't pull this test set. Tests question-1 have attached files"}
    stored.route("POST", "/test_sets/sync", Reply(400, refusal))
    assert main(["pull", SET_ID]) == 1
    assert "have attached files" in capsys.readouterr().err
    assert list(folder.iterdir()) == []


def test_what_a_file_cannot_hold_is_refused(stored, folder, capsys):
    config = {"goal": "Get a refund", "expected_tool_calls_per_turn": [[{"name": "refund"}]]}
    stored.tests = [a_row(1, prompt=None, test_configuration=config)]
    assert main(["pull", SET_ID]) == 1
    assert "can't be kept as a file" in capsys.readouterr().err
    assert list(folder.iterdir()) == []
    assert stored.calls("POST", "/test_sets/sync") == []


def test_a_file_that_is_there_is_kept(stored, folder, capsys):
    folder.mkdir(parents=True)
    mine = folder / "refund-checks.yml"
    mine.write_text("mine")
    assert main(["pull", SET_ID]) == 1
    assert "is there already" in capsys.readouterr().err
    assert mine.read_text() == "mine" and list(folder.iterdir()) == [mine]


@pytest.mark.parametrize("name", ["../refunds", "Refunds"])
def test_a_bad_file_name_is_refused(stored, folder, name, capsys):
    assert main(["pull", SET_ID, "--as", name]) == 1
    assert "Pass --as <name>" in capsys.readouterr().err
    assert not folder.exists()


def test_a_name_without_latin_letters_needs_another(stored, capsys):
    stored.sets = [{"id": SET_ID, "name": "返金"}]
    assert main(["pull", SET_ID]) == 1
    assert "gives no file name" in capsys.readouterr().err


def test_an_unknown_or_shared_name_is_explained(stored, capsys):
    stored.sets = []
    assert main(["pull", "Nope"]) == 1
    assert "No test set is named 'Nope'" in capsys.readouterr().err
    stored.sets = [{"id": "a", "name": "Twice"}, {"id": "b", "name": "Twice"}]
    assert main(["pull", "Twice"]) == 1
    assert "2 test sets are named 'Twice': a, b" in capsys.readouterr().err
