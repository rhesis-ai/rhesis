"""Code metrics through the API: what a save checks and reviews, Try it, and Write with AI.

The code runner and the model are stand-ins here; ``tests/code_runner`` runs real code.
"""

import threading
import time
import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest
from sqlalchemy import text

from rhesis.backend.app.auth.capabilities import Permission
from rhesis.backend.app.config.settings import get_application_settings
from rhesis.backend.app.quota.enforcement import QuotaExceededError
from rhesis.backend.app.routers import metric as metric_routes
from rhesis.backend.app.routers.metric import metric_generation_model
from rhesis.backend.app.services.code_metric import on_save, preview, review, runner
from rhesis.backend.app.utils.rate_limit import limiter
from rhesis.sdk.models.request_timeout import resolve_remaining_budget, scoped_request_timeout

CODE = "def evaluate(output):\n    return True\n"
OK_RESULT = {
    "status": "ok",
    "score": 1.0,
    "reason": "Fine",
    "details": {"n": 1},
    "stdout": "hi",
    "error": None,
    "duration_ms": 12.0,
}


@pytest.fixture(autouse=True)
def runner_is_up(monkeypatch):
    """Each test starts with a runner nobody has seen go down."""
    monkeypatch.setattr(runner, "_health", runner._Health())


@pytest.fixture
def reviewer(monkeypatch, code_runner):
    """The model that reviews code; answers ok unless told otherwise."""
    model = MagicMock()
    model.generate.return_value = {"verdict": "ok", "findings": []}
    monkeypatch.setattr(review, "resolve_default_hosted_model", lambda *a, **k: model)
    return model


@pytest.fixture
def code_runner(monkeypatch):
    """The runner's HTTP answers, and the requests it got."""
    monkeypatch.setattr(get_application_settings(), "code_runner_url", "http://runner")
    state = MagicMock(requests=[], results=[OK_RESULT])

    def post(url, body):
        state.requests.append(body)
        return {"results": state.results}

    monkeypatch.setattr(runner, "_post", post)
    return state


def _body(code=CODE, **config):
    return {
        "name": f"Code {uuid.uuid4()}",
        "evaluation_prompt": "",
        "score_type": "numeric",
        "min_score": 0,
        "max_score": 1,
        "threshold": 1,
        "class_name": "CodeMetric",
        "metric_type": "custom-code",
        "backend_type": "rhesis",
        "config": {"code": code, "target": {"on": "turn"}, **config},
    }


def _nested(levels):
    value = []
    for _ in range(levels):
        value = [value]
    return value


def _create(client, *args, **config):
    return client.post("/metrics/", json=_body(*args, **config))


class TestSave:
    def test_the_review_is_stored(self, authenticated_client, reviewer):
        saved = _create(authenticated_client)
        assert saved.status_code == 200, saved.text
        assert saved.json()["config"]["code"] == CODE
        assert saved.json()["config"]["code_review"]["verdict"] == "ok"

    def test_a_client_can_not_write_the_review(self, authenticated_client, reviewer):
        reviewer.generate.return_value = {
            "verdict": "suspicious",
            "findings": [{"line": 1, "reason": "Odd"}],
        }
        saved = _create(authenticated_client, code_review={"verdict": "ok"}).json()
        assert saved["config"]["code_review"]["verdict"] == "suspicious"

    @pytest.mark.parametrize("code", ["def nope(): pass", "def evaluate(:", ""])
    def test_code_that_can_not_run_is_refused(self, authenticated_client, reviewer, code):
        assert _create(authenticated_client, code).status_code == 422
        reviewer.generate.assert_not_called()

    def test_it_is_labelled_as_code_whatever_the_client_says(self, authenticated_client, reviewer):
        body = {**_body(), "metric_type": "rule"}
        del body["backend_type"]
        saved = authenticated_client.post("/metrics/", json=body).json()
        found = authenticated_client.get(f"/metrics/{saved['id']}").json()
        assert found["metric_type"]["type_value"] == "custom-code"
        assert found["backend_type"]["type_value"] == "rhesis"

    def test_without_a_runner_only_new_code_is_refused(
        self, authenticated_client, reviewer, monkeypatch
    ):
        saved = _create(authenticated_client).json()
        monkeypatch.setattr(get_application_settings(), "code_runner_url", None)
        refused = _create(authenticated_client)
        assert refused.status_code == 422
        assert "no code runner" in refused.json()["detail"]
        renamed = authenticated_client.put(
            f"/metrics/{saved['id']}", json={"description": "New", "config": saved["config"]}
        )
        assert renamed.status_code == 200, renamed.text

    def test_code_that_fails_on_the_example_is_saved_with_a_warning(
        self, authenticated_client, reviewer, code_runner
    ):
        code_runner.results = [
            {"status": "error", "error": {"type": "TypeError", "message": "a list", "line": 2}}
        ]
        saved = _create(authenticated_client).json()
        [warning] = saved["warnings"]
        assert "Line 2: TypeError: a list" in warning
        # The same code isn't run again.
        ran = len(code_runner.requests)
        authenticated_client.put(f"/metrics/{saved['id']}", json={"config": saved["config"]})
        assert len(code_runner.requests) == ran

    def test_a_package_the_sandbox_has_not_is_refused(
        self, authenticated_client, reviewer, code_runner
    ):
        error = {"type": "ModuleNotFoundError", "message": "No module named 'numpy'", "line": 1}
        code_runner.results = [{"status": "error", "error": error}]
        refused = _create(authenticated_client)
        assert refused.status_code == 422
        assert "numpy" in refused.json()["detail"] and "sqlglot" in refused.json()["detail"]

    def test_a_runner_that_does_not_answer_does_not_stop_a_save(
        self, authenticated_client, reviewer, monkeypatch
    ):
        def down(url, body):
            raise runner._Busy

        monkeypatch.setattr(runner, "_post", down)
        monkeypatch.setattr(on_save, "WAIT_SECONDS", 0.1)
        saved = _create(authenticated_client)
        assert (saved.status_code, saved.json()["warnings"]) == (200, [])

    def test_a_judge_turned_into_code_is_checked_like_new_code(
        self, authenticated_client, reviewer, code_runner
    ):
        judge = {
            **_body(),
            "class_name": "NumericJudge",
            "metric_type": "custom-prompt",
            "evaluation_prompt": "Is it good?",
        }
        saved = authenticated_client.post("/metrics/", json=judge)
        assert saved.status_code == 200, saved.text
        reviewer.generate.assert_not_called()

        url = f"/metrics/{saved.json()['id']}"
        reviewer.generate.return_value = {
            "verdict": "malicious",
            "findings": [{"line": 2, "reason": "Opens a socket"}],
        }
        refused = authenticated_client.put(url, json={"class_name": "CodeMetric"})
        assert refused.status_code == 422, refused.text

        reviewer.generate.return_value = {"verdict": "ok", "findings": []}
        turned = authenticated_client.put(url, json={"class_name": "CodeMetric"})
        assert turned.status_code == 200, turned.text
        assert turned.json()["config"]["code_review"]["verdict"] == "ok"
        assert len(code_runner.requests) == 1

    def test_a_judge_turned_into_code_is_labelled_and_scored_as_code(
        self, authenticated_client, reviewer, code_runner
    ):
        saved = self._judge(authenticated_client, CODE, threshold=0.5, max_score=10)
        turned = authenticated_client.put(
            f"/metrics/{saved['id']}", json={"class_name": "CodeMetric"}
        )
        assert turned.status_code == 200, turned.text
        body = turned.json()
        assert body["metric_type"]["type_value"] == "custom-code"
        assert (body["min_score"], body["max_score"], body["threshold"]) == (0, 1, 1)
        assert body["threshold_operator"] == ">="

    def test_code_turned_into_a_judge_keeps_no_code(self, authenticated_client, reviewer):
        saved = _create(authenticated_client).json()
        assert "code_review" in saved["config"]
        turned = authenticated_client.put(
            f"/metrics/{saved['id']}",
            json={"class_name": "NumericJudge", "evaluation_prompt": "Is it good?"},
        )
        assert turned.status_code == 200, turned.text
        body = turned.json()
        assert body["metric_type"]["type_value"] == "custom-prompt"
        assert body["config"] == {"target": {"on": "turn"}}

    @pytest.mark.parametrize("code", [{"a": 1}, 7, "x" * 300_000, "def nope(): pass"])
    def test_a_judge_turned_into_code_is_read_before_it_is_reviewed(
        self, authenticated_client, reviewer, code
    ):
        saved = self._judge(authenticated_client, code)
        refused = authenticated_client.put(
            f"/metrics/{saved['id']}", json={"class_name": "CodeMetric"}
        )
        assert refused.status_code == 422, refused.text
        reviewer.generate.assert_not_called()

    @pytest.mark.parametrize("code", [{"a": 1}, 7])
    def test_non_string_code_is_a_422_even_without_the_sdk(self, code):
        # _refuse_unreadable guards before the SDK import, so a core install 422s, not 500s.
        with pytest.raises(on_save.CodeRefused):
            on_save._refuse_unreadable(code)

    def test_code_that_changed_during_the_check_is_not_written_over(
        self, authenticated_client, reviewer, monkeypatch
    ):
        saved = self._judge(authenticated_client, CODE)

        def check(db, metric, organization_id, user_id, stored):
            # Another update turns the judge into code meanwhile.
            db.execute(
                text("UPDATE metric SET class_name = 'CodeMetric' WHERE id = :id"),
                {"id": saved["id"]},
            )
            return on_save.CodeCheck()

        monkeypatch.setattr(metric_routes, "check_code_on_save", check)
        config = {**saved["config"], "code": "def evaluate(output):\n    return False\n"}
        refused = authenticated_client.put(f"/metrics/{saved['id']}", json={"config": config})
        assert refused.status_code == 409, refused.text

    def _judge(self, client, code, **fields):
        judge = {
            **_body(),
            **fields,
            "class_name": "NumericJudge",
            "metric_type": "custom-prompt",
            "evaluation_prompt": "Is it good?",
            "config": {"code": code, "target": {"on": "turn"}},
        }
        saved = client.post("/metrics/", json=judge)
        assert saved.status_code == 200, saved.text
        return saved.json()

    def test_malicious_code_needs_no_reason_to_be_refused(self, authenticated_client, reviewer):
        reviewer.generate.return_value = {"verdict": "malicious", "findings": []}
        refused = _create(authenticated_client)
        assert refused.status_code == 422
        assert "looks unsafe" in refused.json()["detail"]
        assert reviewer.generate.call_count == 1

    def test_reviews_are_limited_per_user_and_other_saves_are_not(
        self, authenticated_client, reviewer, monkeypatch
    ):
        monkeypatch.setattr(limiter, "enabled", True)
        monkeypatch.setattr(review, "GENERATION_RATE_LIMIT", "1/minute")
        real = review.hit_post_parse_limit
        key = uuid.uuid4().hex  # no counter left from an earlier run
        monkeypatch.setattr(
            review, "hit_post_parse_limit", lambda rate, **kw: real(rate, **{**kw, "key": key})
        )
        saved = _create(authenticated_client)
        assert saved.status_code == 200, saved.text
        assert _create(authenticated_client).status_code == 429
        assert reviewer.generate.call_count == 1
        renamed = authenticated_client.put(
            f"/metrics/{saved.json()['id']}", json={"config": saved.json()["config"]}
        )
        assert renamed.status_code == 200, renamed.text

    def test_malicious_code_is_refused_with_the_reason(self, authenticated_client, reviewer):
        reviewer.generate.return_value = {
            "verdict": "malicious",
            "findings": [{"line": 2, "reason": "Opens a socket"}],
        }
        refused = _create(authenticated_client)
        assert refused.status_code == 422
        assert "Line 2: Opens a socket" in refused.json()["detail"]

    @pytest.mark.parametrize(
        "failure, reason",
        [
            (RuntimeError("down"), "did not answer"),
            (QuotaExceededError.__new__(QuotaExceededError), "used up"),
        ],
    )
    def test_without_a_review_it_is_saved_and_says_so(
        self, authenticated_client, reviewer, failure, reason
    ):
        reviewer.generate.side_effect = failure
        found = _create(authenticated_client).json()["config"]["code_review"]
        assert found["verdict"] == "not_reviewed"
        assert reason in found["reason"]

    def test_the_retries_of_a_review_share_one_time_limit(
        self, authenticated_client, reviewer, monkeypatch
    ):
        clock, left = [1000.0], []
        monkeypatch.setattr(review, "time", SimpleNamespace(monotonic=lambda: clock[0]))

        def generate(*args, **kwargs):
            left.append(resolve_remaining_budget())
            clock[0] += 12
            if len(left) == 1:
                return {"verdict": "suspicious", "findings": []}  # no reason, so asked again
            return {"verdict": "ok", "findings": []}

        reviewer.generate.side_effect = generate
        assert _create(authenticated_client).status_code == 200
        # The second try gets what the first left, not a fresh limit.
        assert left == [review.REVIEW_TIMEOUT_SECONDS, review.REVIEW_TIMEOUT_SECONDS - 12]

    def test_only_changed_code_is_reviewed_again(self, authenticated_client, reviewer):
        saved = _create(authenticated_client).json()
        url = f"/metrics/{saved['id']}"
        assert reviewer.generate.call_count == 1

        same = authenticated_client.put(url, json={"description": "New", "config": saved["config"]})
        assert same.status_code == 200, same.text
        assert same.json()["config"]["code_review"] == saved["config"]["code_review"]
        assert reviewer.generate.call_count == 1

        changed = {**saved["config"], "code": CODE + "# more\n"}
        authenticated_client.put(url, json={"config": changed})
        assert reviewer.generate.call_count == 2

    def test_an_update_checks_the_code_too(self, authenticated_client, reviewer):
        saved = _create(authenticated_client).json()
        refused = authenticated_client.put(
            f"/metrics/{saved['id']}", json={"config": {"code": "def nope(): pass"}}
        )
        assert refused.status_code == 422

    def test_an_answer_that_does_not_fit_is_asked_again_once(self, authenticated_client, reviewer):
        reviewer.generate.side_effect = [
            {"verdict": "suspicious", "findings": []},
            {"verdict": "ok", "findings": []},
        ]
        assert _create(authenticated_client).json()["config"]["code_review"]["verdict"] == "ok"


class TestTry:
    def _try(self, client, project, **body):
        return client.post(
            "/metrics/code/try", json={"project_id": str(project.id), "code": CODE, **body}
        )

    def test_with_no_traces_it_runs_on_the_example(
        self, authenticated_client, db_project, code_runner
    ):
        answer = self._try(authenticated_client, db_project)
        assert answer.status_code == 200, answer.text
        [row] = answer.json()["rows"]
        assert answer.json()["example"] is True
        assert (row["is_successful"], row["stdout"]) == (True, "hi")
        assert row["trace_id"] is None

    def test_an_error_in_the_code_is_an_answer(self, authenticated_client, db_project, code_runner):
        code_runner.results = [
            {"status": "error", "error": {"type": "KeyError", "message": "x", "line": 2}}
        ]
        [row] = self._try(authenticated_client, db_project).json()["rows"]
        assert row["error"]["line"] == 2
        assert row["is_successful"] is None

    def test_a_number_is_an_error_that_says_what_to_return(
        self, authenticated_client, db_project, code_runner
    ):
        code_runner.results = [{**OK_RESULT, "score": 0.8}]
        [row] = self._try(authenticated_client, db_project).json()["rows"]
        assert "True or False" in row["error"]["message"]
        assert row["is_successful"] is None

    def test_code_that_can_not_run_never_reaches_the_runner(
        self, authenticated_client, db_project, code_runner
    ):
        answer = self._try(authenticated_client, db_project, code="def nope(): pass")
        assert answer.status_code == 422
        assert code_runner.requests == []

    def test_without_a_runner_it_is_a_503(self, authenticated_client, db_project, monkeypatch):
        monkeypatch.setattr(get_application_settings(), "code_runner_url", None)
        answer = self._try(authenticated_client, db_project)
        assert answer.status_code == 503
        assert "not configured" in answer.json()["detail"]

    @pytest.mark.parametrize("route", ["try", "generate"])
    def test_it_takes_a_right_to_write_metrics(
        self, authenticated_client, db_project, code_runner, monkeypatch, route
    ):
        def authorize(_principal, permission, **_kwargs):
            return permission not in (Permission.Metric.CREATE, Permission.Metric.UPDATE)

        monkeypatch.setattr(metric_routes, "authorize", authorize)
        body = {"project_id": str(db_project.id), "code": CODE, "description": "Is it JSON?"}
        answer = authenticated_client.post(f"/metrics/code/{route}", json=body)
        assert answer.status_code == 403
        assert code_runner.requests == []

    @pytest.mark.parametrize(
        "route", ["code/try", "code/generate", "targets/preview", "targets/describe"]
    )
    def test_it_takes_a_right_to_read_the_traces_of_the_project_it_names(
        self, authenticated_client, db_project, code_runner, monkeypatch, route
    ):
        def authorize(_principal, permission, *, project_id, **_kwargs):
            return not (permission == Permission.Telemetry.READ and project_id == db_project.id)

        monkeypatch.setattr(metric_routes, "authorize", authorize)
        body = {
            "project_id": str(db_project.id),
            "code": CODE,
            "description": "Is it JSON?",
            "target": "turn",
        }
        if route.startswith("targets"):
            del body["code"]
        if route == "targets/preview":
            del body["description"]
        if route == "targets/describe":
            del body["target"]
        answer = authenticated_client.post(f"/metrics/{route}", json=body)
        assert answer.status_code == 403, answer.text
        assert "telemetry:read" in answer.text
        assert code_runner.requests == []

    def test_what_ran_before_time_was_out_is_shown(
        self, authenticated_client, db_project, code_runner, monkeypatch
    ):
        trace = preview.example_trace()
        unit = preview.Target.coerce("run").select(trace)[0]
        monkeypatch.setattr(preview, "units_to_try", lambda *a: ([(trace, unit)] * 5, False))
        monkeypatch.setattr(preview, "TRY_SECONDS", 0.2)
        monkeypatch.setattr(runner, "_post", lambda *a: time.sleep(0.3) or {"results": [OK_RESULT]})
        answer = self._try(authenticated_client, db_project)
        assert answer.status_code == 200, answer.text
        assert len(answer.json()["rows"]) == 1

    def test_a_trace_too_large_is_an_error_on_its_own_row(
        self, authenticated_client, db_project, code_runner, monkeypatch
    ):
        monkeypatch.setattr(runner, "MAX_BODY_BYTES", 10)
        answer = self._try(authenticated_client, db_project)
        assert answer.status_code == 200, answer.text
        [row] = answer.json()["rows"]
        assert "too large" in row["error"]["message"]

    def test_another_project_is_refused(self, authenticated_client, code_runner):
        answer = authenticated_client.post(
            "/metrics/code/try", json={"project_id": str(uuid.uuid4()), "code": CODE}
        )
        assert answer.status_code in (403, 404)
        assert code_runner.requests == []


class TestGenerate:
    def _generate(self, client, project, model, **body):
        client.app.dependency_overrides[metric_generation_model] = lambda: model
        try:
            return client.post(
                "/metrics/code/generate",
                json={"project_id": str(project.id), "description": "Is it JSON?", **body},
            )
        finally:
            client.app.dependency_overrides.pop(metric_generation_model)

    def test_code_that_can_not_run_is_asked_for_again(self, authenticated_client, db_project):
        model = MagicMock()
        model.generate.side_effect = [
            {"code": "def nope(): pass", "explanation": ""},
            {"code": CODE, "explanation": "Checks it"},
        ]
        answer = self._generate(authenticated_client, db_project, model)
        assert answer.status_code == 200, answer.text
        assert answer.json() == {"code": CODE, "explanation": "Checks it"}
        assert "evaluate" in model.generate.call_args.args[0]

    def test_a_second_bad_answer_is_a_422(self, authenticated_client, db_project):
        model = MagicMock()
        model.generate.return_value = {"code": "def nope(): pass", "explanation": ""}
        assert self._generate(authenticated_client, db_project, model).status_code == 422
        assert model.generate.call_count == 2

    def test_a_change_sends_the_code_there_is(self, authenticated_client, db_project):
        model = MagicMock()
        model.generate.return_value = {"code": CODE, "explanation": ""}
        self._generate(
            authenticated_client, db_project, model, current_code="def evaluate(input): ..."
        )
        assert "def evaluate(input): ..." in model.generate.call_args.args[0]


def test_features_say_whether_there_is_a_runner(authenticated_client, monkeypatch):
    for url in (None, "http://runner"):
        monkeypatch.setattr(get_application_settings(), "code_runner_url", url)
        assert authenticated_client.get("/features").json()["code_runner_enabled"] is bool(url)


class TestRunnerClient:
    """What the client does with a runner's HTTP answers."""

    @pytest.fixture
    def answers(self, monkeypatch):
        monkeypatch.setattr(get_application_settings(), "code_runner_url", "http://runner")
        monkeypatch.setattr(runner, "_RETRY_PAUSE_SECONDS", (0.0, 0.0))
        queue = []

        def handle(request):
            answer = queue.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

        monkeypatch.setattr(runner.httpx, "HTTPTransport", lambda **k: httpx.MockTransport(handle))
        return queue

    def test_a_busy_or_restarting_runner_is_asked_again(self, answers):
        answers += [
            httpx.Response(503),
            httpx.ConnectError("no"),
            httpx.Response(200, json={"results": [OK_RESULT]}),
        ]
        assert runner.run_code(CODE, {})["score"] == 1.0

    def test_a_runner_down_for_a_whole_wait_fails_the_next_calls_at_once(
        self, answers, monkeypatch
    ):
        monkeypatch.setattr(runner, "DOWN_AFTER_SECONDS", 0.0)
        monkeypatch.setattr(runner, "WAIT_FOR_RUNNER_SECONDS", 0.0)
        answers += [httpx.ConnectError("no")]
        with pytest.raises(runner.CodeRunnerError, match="responding"):
            runner.run_code(CODE, {})
        # Nothing is queued: a call that reached the runner would fail on an empty queue.
        with pytest.raises(runner.CodeRunnerError, match="responding"):
            runner.run_code(CODE, {})

    def test_after_a_while_one_probe_finds_the_runner_back(self, answers, monkeypatch):
        monkeypatch.setattr(runner, "DOWN_AFTER_SECONDS", 0.0)
        monkeypatch.setattr(runner, "WAIT_FOR_RUNNER_SECONDS", 0.0)
        monkeypatch.setattr(runner, "DOWN_SECONDS", 0.0)
        answers += [httpx.ConnectError("no"), httpx.Response(200, json={"results": [OK_RESULT]})]
        with pytest.raises(runner.CodeRunnerError):
            runner.run_code(CODE, {})
        assert runner.run_code(CODE, {})["score"] == 1.0
        answers.append(httpx.Response(200, json={"results": [OK_RESULT]}))
        assert runner.run_code(CODE, {})["score"] == 1.0  # up again, not probing

    def test_only_one_call_probes_at_a_time(self, monkeypatch):
        health = runner._Health()
        monkeypatch.setattr(runner, "DOWN_SECONDS", 0.0)
        health.down(probe=False)
        assert health.claim() is True
        with pytest.raises(runner.CodeRunnerError):
            health.claim()
        health.down(probe=True)
        assert health.claim() is True

    def test_a_short_wait_that_runs_out_is_busy_not_down(self, answers, monkeypatch):
        monkeypatch.setattr(runner, "WAIT_FOR_RUNNER_SECONDS", 0.0)
        answers += [httpx.Response(503), httpx.Response(200, json={"results": [OK_RESULT]})]
        with pytest.raises(runner.CodeRunnerError, match="busy"):
            runner.run_code(CODE, {})
        assert runner.run_code(CODE, {})["score"] == 1.0

    def test_a_runner_busy_for_a_whole_wait_is_not_down(self, answers, monkeypatch):
        """One organization keeping it busy must not fail everyone else's calls."""
        monkeypatch.setattr(runner, "DOWN_AFTER_SECONDS", 0.0)
        monkeypatch.setattr(runner, "WAIT_FOR_RUNNER_SECONDS", 0.0)
        answers += [httpx.Response(503), httpx.Response(200, json={"results": [OK_RESULT]})]
        with pytest.raises(runner.CodeRunnerError, match="busy"):
            runner.run_code(CODE, {})
        assert runner.run_code(CODE, {})["score"] == 1.0

    def test_the_runner_is_told_whose_code_it_is(self, monkeypatch):
        monkeypatch.setattr(get_application_settings(), "code_runner_url", "http://runner")
        seen = []

        def handle(request):
            seen.append(request.headers[runner.OWNER_HEADER])
            return httpx.Response(200, json={"results": [OK_RESULT]})

        monkeypatch.setattr(runner.httpx, "HTTPTransport", lambda **k: httpx.MockTransport(handle))
        monkeypatch.setattr(runner, "current_usage_org", lambda: "org-1")
        runner.run_code(CODE, {})
        assert seen == ["org-1"]

    def test_a_stuck_runner_is_down(self, answers):
        answers += [httpx.ReadTimeout("slow")]
        with pytest.raises(runner.CodeRunnerError):
            runner.run_code(CODE, {})
        with pytest.raises(runner.CodeRunnerError, match="responding"):
            runner.run_code(CODE, {})

    def test_it_gives_up_when_time_is_out(self, answers, monkeypatch):
        monkeypatch.setattr(runner, "WAIT_FOR_RUNNER_SECONDS", 0.0)
        answers += [httpx.Response(503)]
        with pytest.raises(runner.CodeRunnerError, match="busy"):
            runner.run_code(CODE, {})

    @pytest.mark.parametrize(
        "answer",
        [
            httpx.Response(200, text="nope"),
            httpx.Response(200, json={"results": []}),
            httpx.Response(200, json=[1]),
            httpx.Response(400),
            httpx.Response(200, content=b"x" * (runner.MAX_RESPONSE_BYTES + 1)),
        ],
    )
    def test_an_answer_that_makes_no_sense_is_an_error(self, answers, answer):
        answers.append(answer)
        with pytest.raises(runner.CodeRunnerError):
            runner.run_code(CODE, {})

    @pytest.mark.parametrize(
        "details", [{"n": float("nan")}, {"n": float("inf")}, {"n": _nested(300)}]
    )
    def test_details_that_can_not_be_stored_are_left_out(self, details):
        result = runner._checked({"results": [{**OK_RESULT, "details": details}]})
        assert (result["score"], result["details"]) == (1.0, None)

    @pytest.mark.parametrize("took", ["fast", float("nan"), None])
    def test_a_duration_that_is_no_number_is_left_out(self, took):
        result = runner._checked({"results": [{**OK_RESULT, "duration_ms": took}]})
        assert result["duration_ms"] is None

    def test_waiting_for_the_organizations_own_code_is_not_the_runners_fault(
        self, answers, monkeypatch
    ):
        full = threading.BoundedSemaphore(1)
        full.acquire()
        monkeypatch.setattr(runner, "_org_slots", {None: full})
        monkeypatch.setattr(runner, "current_usage_org", lambda: None)
        monkeypatch.setattr(runner, "WAIT_FOR_SLOT_SECONDS", 0.01)
        with pytest.raises(runner.CodeRunnerError, match="running at once"):
            runner.run_code(CODE, {})

    def test_nothing_starts_once_time_is_out(self, answers):
        with (
            scoped_request_timeout(lambda: 1.0, remaining_budget=lambda: 0.0),
            pytest.raises(runner.CodeRunnerError, match="no time left"),
        ):
            runner.run_code(CODE, {})

    def test_a_unit_too_large_is_not_sent(self, answers):
        with pytest.raises(runner.CodeRunnerError, match="too large"):
            runner.run_code(CODE, {"input": "x" * runner.MAX_BODY_BYTES})
