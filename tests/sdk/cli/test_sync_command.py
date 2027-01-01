"""`rhesis sync`, and `rhesis run` playing the test sets kept in `.rhesis/test-sets/`."""

import json

import pytest

from rhesis.sdk.cli import main
from tests.sdk.cli.conftest import Reply, git, store_session

TEST_SET = """
name: {name}
metrics: [Matches the expected answer]
tests:
  - key: window
    input: How long do I have?
    expected_response: 30 days
"""


@pytest.fixture
def add_file(repo):
    folder = repo / ".rhesis" / "test-sets"
    folder.mkdir(parents=True)

    def add(name, text=None):
        (folder / name).write_text(text or TEST_SET.format(name=name))

    return add


@pytest.fixture
def platform(api, api_key):
    """Saves what it is sent. Set ``shown`` to False for a set that shows another branch."""

    def sync(request):
        body = request.json
        return Reply(
            body={
                "id": f"set-{body['key']}",
                "key": body["key"],
                "shown": sync.shown,
                "shown_branch": "main",
                "tests": [
                    {"key": t["key"], "id": f"{body['key']}-{t['key']}", "created": True}
                    for t in body["tests"]
                ],
                "metrics": [{"name": m, "id": "m-1", "created": False} for m in body["metrics"]],
                "requirements": [
                    {
                        "name": r["name"],
                        "id": f"r-{r['name']}",
                        "metrics": [{"name": m, "id": m, "created": True} for m in r["metrics"]],
                    }
                    for r in body["requirements"]
                ],
                "holdout": body.get("holdout"),
                "other_files": sync.others,
                "warnings": sync.warnings,
            }
        )

    sync.shown, sync.others, sync.warnings = True, [], []
    api.route("POST", "/test_sets/sync", sync)
    api.route("POST", "/dev_work/runs", Reply(body={"test_run_id": "r-1", "tests": 1}))
    api.sync = sync
    return api


def synced(api):
    return [call.json["key"] for call in api.calls("POST", "/test_sets/sync")]


def test_sync_saves_every_file_and_says_where_it_is(platform, repo, add_file, capsys):
    git(repo, "checkout", "-q", "-b", "fix/refunds")
    add_file("refunds.yaml")
    add_file("plans.yml")

    assert main(["sync"]) == 0

    assert synced(platform) == ["plans", "refunds"]
    call = platform.calls("POST", "/test_sets/sync")[1]
    assert call.json["source"]["path"] == ".rhesis/test-sets/refunds.yaml"
    assert call.json["source"]["branch"] == call.headers["x-rhesis-branch"] == "fix/refunds"
    said = "Synced refunds: 1 test, 1 new or changed; 1 metric, 0 new or changed."
    assert said in capsys.readouterr().out


def test_sync_says_when_rhesis_shows_another_branch(platform, add_file, capsys):
    add_file("refunds.yaml")
    platform.sync.shown = False
    platform.sync.warnings = ["no recent trace has this attribute"]

    assert main(["sync", "--json"]) == 0
    printed = capsys.readouterr()
    assert json.loads(printed.out)[0]["key"] == "refunds"
    assert "Warning: refunds: no recent trace" in printed.err

    assert main(["sync"]) == 0
    assert "still shows main's tests, until the default branch is" in capsys.readouterr().out


def test_sync_says_why_a_copy_of_the_shown_branch_changes_nothing(platform, repo, add_file, capsys):
    git(repo, "checkout", "-q", "-B", "main")
    add_file("refunds.yaml")
    platform.sync.shown = False
    assert main(["sync"]) == 0
    assert "it follows what is pushed to main" in capsys.readouterr().out


def test_sync_names_a_test_set_whose_file_is_gone(platform, add_file, capsys):
    add_file("refunds.yaml")
    platform.sync.others = [
        {"name": "Refunds", "path": ".rhesis/test-sets/refunds.yaml"},
        {"name": "Old plans", "path": ".rhesis/test-sets/plans.yaml"},
    ]
    assert main(["sync"]) == 0
    out = capsys.readouterr().out
    assert (
        "'Old plans' is still on Rhesis, but its file .rhesis/test-sets/plans.yaml is gone" in out
    )
    assert "'Refunds' is still" not in out


def test_one_broken_file_saves_nothing(platform, add_file, capsys):
    add_file("a-good.yaml")
    add_file("bad.yaml", "name: Bad\ntests: [{key: a, inputs: x}]")
    add_file("worse.yaml", "name: [")

    assert main(["sync"]) == 1

    error = capsys.readouterr().err
    assert "bad.yaml" in error and "worse.yaml" in error and "Nothing was saved" in error
    assert synced(platform) == []


def test_check_reads_the_files_without_a_sign_in(api, repo, add_file, capsys):
    """A pull request from a fork has no key."""
    add_file("refunds.yaml")
    assert main(["sync", "--check"]) == 0
    assert capsys.readouterr().out == "refunds: 1 test, no problem\n"
    add_file("broken.yaml", "name: Broken\ntests:\n  - input: Hi\n    expected: 30 days\n")
    assert main(["sync", "--check"]) == 1
    error = capsys.readouterr().err
    assert "broken.yaml: test 1: unknown field 'expected'" in error
    assert api.requests == []
    assert not (repo / ".rhesis" / "settings.local.json").exists()


def test_sync_needs_a_file(platform, capsys):
    assert main(["sync"]) == 1
    assert "No test sets in .rhesis/test-sets/" in capsys.readouterr().err


def test_two_files_of_one_name_are_refused(platform, add_file, capsys):
    add_file("refunds.yaml")
    add_file("refunds.yml")
    assert main(["sync"]) == 1
    assert "are the same test set" in capsys.readouterr().err


def test_a_refused_file_is_named(platform, add_file, capsys):
    add_file("refunds.yaml")
    refusal = {"code": "x", "message": "No metric named 'Tone'.", "fix": "Create it."}
    platform.route("POST", "/test_sets/sync", Reply(422, {"detail": refusal}))
    assert main(["sync"]) == 1
    error = capsys.readouterr().err
    assert "refunds: No metric named 'Tone'." in error and "Fix: Create it." in error


def test_an_older_platform_says_to_upgrade(platform, add_file, capsys):
    add_file("refunds.yaml")
    platform.route("POST", "/test_sets/sync", Reply(405, {"detail": "Method Not Allowed"}))
    assert main(["run", "--no-wait"]) == 1
    assert "too old for test sets kept as files" in capsys.readouterr().err
    assert platform.calls("POST", "/dev_work/runs") == []


def test_run_plays_what_the_only_file_says(platform, add_file, capsys):
    add_file("refunds.yaml")

    assert main(["run", "--no-wait"]) == 0

    assert platform.calls("POST", "/dev_work/runs")[0].json == {
        "repeats": 3,
        "test_set_id": "set-refunds",
        "versions": {"tests": ["refunds-window"], "metrics": ["m-1"]},
    }
    assert "Synced refunds" in capsys.readouterr().out


def test_run_sends_the_files_holdout(platform, add_file):
    add_file("refunds.yaml", "holdout: 0.25\n" + TEST_SET.format(name="Refunds"))
    assert main(["run", "--no-wait"]) == 0
    assert platform.calls("POST", "/dev_work/runs")[0].json["versions"]["holdout"] == 0.25


def test_run_with_several_files_needs_a_name(platform, add_file, capsys):
    add_file("refunds.yaml")
    add_file("plans.yaml")

    assert main(["run", "--no-wait"]) == 1
    assert "has 2 test sets: plans, refunds" in capsys.readouterr().err
    assert synced(platform) == []

    assert main(["run", "--no-wait", "--test-set", "refunds"]) == 0
    assert synced(platform) == ["plans", "refunds"]
    assert platform.calls("POST", "/dev_work/runs")[0].json["test_set_id"] == "set-refunds"


def test_run_of_a_test_set_made_on_rhesis_leaves_the_files_alone(platform, add_file):
    add_file("refunds.yaml")

    assert main(["run", "--no-wait", "--test-set", "ts-1"]) == 0

    assert platform.calls("POST", "/dev_work/runs")[0].json == {
        "repeats": 3,
        "test_set_id": "ts-1",
    }
    assert synced(platform) == []


@pytest.mark.parametrize("wanted", ["refunds.yaml", "A refund", "a refund"])
def test_run_takes_a_files_name_or_the_name_in_it(platform, add_file, wanted):
    add_file("refunds.yaml", TEST_SET.format(name="A refund"))
    add_file("plans.yaml")
    assert main(["run", "--no-wait", "--test-set", wanted]) == 0
    assert platform.calls("POST", "/dev_work/runs")[0].json["test_set_id"] == "set-refunds"


def test_run_of_an_unknown_test_set_lists_the_files(platform, add_file, capsys):
    add_file("refunds.yaml")
    detail = {"code": "test_set_not_found", "message": "No test set with this id.", "fix": "x"}
    platform.route("POST", "/dev_work/runs", Reply(404, {"detail": detail}))
    platform.route("GET", "/test_sets/", Reply(200, []))
    assert main(["run", "--no-wait", "--test-set", "refund"]) == 1
    error = capsys.readouterr().err
    assert "No test set has the name or id 'refund'" in error and "The files are refunds." in error


def test_run_takes_the_name_of_a_test_set_made_on_rhesis(platform, add_file):
    add_file("refunds.yaml")
    start = platform.routes[("POST", "/dev_work/runs")]
    detail = {"code": "test_set_not_found", "message": "No test set with this id."}

    def only_ids(request):
        known = request.json["test_set_id"] == "ts-9"
        return start(request) if known else Reply(404, {"detail": detail})

    platform.route("POST", "/dev_work/runs", only_ids)
    platform.route("GET", "/test_sets/", Reply(200, [{"id": "ts-9", "name": "Bob's attacks"}]))

    assert main(["run", "--no-wait", "--test-set", "Bob's attacks"]) == 0

    tried = [call.json["test_set_id"] for call in platform.calls("POST", "/dev_work/runs")]
    assert tried == ["Bob's attacks", "ts-9"]
    assert synced(platform) == []


def test_run_json_prints_only_the_answer(platform, add_file, capsys):
    add_file("refunds.yaml")
    assert main(["run", "--no-wait", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["test_run_id"] == "r-1"


REQUIREMENT = """
name: {name}
requirements:
  - name: Refunds once
    description: {description}
    metrics: [One refund]
tests:
  - {{key: a, input: x, requirement: Refunds once}}
"""


def test_sync_refuses_two_files_that_disagree_on_a_requirement(platform, add_file, capsys):
    add_file("a.yaml", REQUIREMENT.format(name="A", description="Once"))
    add_file("b.yaml", REQUIREMENT.format(name="B", description="Twice"))
    assert main(["sync"]) == 1
    error = capsys.readouterr().err
    assert "a.yaml and b.yaml define the requirement 'Refunds once' differently" in error
    assert synced(platform) == []

    add_file("b.yaml", REQUIREMENT.format(name="B", description="Once"))
    assert main(["sync"]) == 0
    assert "1 test, 1 new or changed; 1 metric, 1 new or changed" in capsys.readouterr().out


def test_sync_refuses_two_files_whose_metrics_differ(platform, add_file, capsys):
    text = REQUIREMENT.format(name="A", description="Once")
    for name, limit in (("a.yaml", 1), ("b.yaml", 2)):
        config = f"{{field: cost_usd, op: '<=', value: {limit}}}"
        rule = f"{{name: One refund, class_name: FieldRule, config: {config}}}"
        add_file(name, text.replace("[One refund]", f"[{rule}]"))
    assert main(["sync"]) == 1
    assert "define the requirement 'Refunds once' differently" in capsys.readouterr().err


def test_run_plays_the_requirements_metrics(platform, add_file):
    add_file("a.yaml", REQUIREMENT.format(name="A", description="Once"))
    assert main(["run", "--no-wait"]) == 0
    (call,) = platform.calls("POST", "/dev_work/runs")
    assert call.json["versions"]["requirements"] == {"r-Refunds once": ["One refund"]}


def test_a_judge_in_a_file_needs_no_key_after_a_browser_sign_in(
    platform, api, add_file, monkeypatch
):
    monkeypatch.delenv("RHESIS_API_KEY")
    store_session(api.url)
    scale = "min_score: 0, max_score: 1, threshold: 1"
    judge = f"metrics:\n  - {{name: Honest, evaluation_prompt: Is it true, {scale}}}\ntests:"
    add_file("refunds.yaml", f"name: R\n{judge}\n  - {{key: a, requirement: Tells, input: Hi}}\n")

    assert main(["sync"]) == 0

    [call] = api.calls("POST", "/test_sets/sync")
    assert call.json["metrics"][0]["name"] == "Honest"
