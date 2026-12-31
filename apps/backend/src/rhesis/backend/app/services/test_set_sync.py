"""Saves a test set kept as a file in a repository.

Every edited version of a test, or of a metric the file defines, is its own row. The test set
links the versions of one branch: the default branch's, or the first synced branch's until the
default branch has synced. Another branch's versions are saved for its runs and stay out of the
lists (``utils/hidden_rows.py``).

A test set made on the platform can become a file's (``_pull``). It keeps its rows, and shows
what it did until the default branch has the file.

A file can define requirements too: their description, and metrics for their tests. A
requirement is one row that other test sets share, so only the default branch changes it; what
a branch says about its metrics is kept with its versions.
"""

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Set, Tuple
from uuid import UUID

from sqlalchemy.orm import Session

from rhesis.backend.app import models, schemas
from rhesis.backend.app.constants import CODE_METRIC_CLASS, EntityType, TestSetType
from rhesis.backend.app.crud import metric as metric_crud
from rhesis.backend.app.crud import requirement as requirement_crud
from rhesis.backend.app.crud import test as test_crud
from rhesis.backend.app.crud import test_set as test_set_crud
from rhesis.backend.app.crud.file import entity_ids_with_files
from rhesis.backend.app.database import advisory_xact_lock
from rhesis.backend.app.schemas.test_set import (
    FileSource,
    OtherFile,
    PulledTestSet,
    SyncedMetricVersion,
    SyncedRequirement,
    SyncedRequirementVersion,
    SyncedTest,
    SyncedTestVersion,
)
from rhesis.backend.app.services.code_metric.on_save import CodeCheck, check_code_on_save
from rhesis.backend.app.services.code_metric.review import CodeRefused
from rhesis.backend.app.services.content_hash import hash_metric, hash_stored_test, hash_test
from rhesis.backend.app.services.saved_target import SavedTargetNotFound, follow_saved_target
from rhesis.backend.app.services.set_judges import attach_judges, resolve_judges
from rhesis.backend.app.services.telemetry.span_attributes import target_key_warnings
from rhesis.backend.app.services.test import (
    _BulkEntityCache,
    bulk_create_tests,
    create_entity_with_status,
    load_defaults,
)
from rhesis.backend.app.services.test_set import (
    HOLDOUT_KEY,
    REQUIREMENTS_KEY,
    create_test_set_row,
    set_type_id,
    update_test_set_attributes,
)
from rhesis.backend.app.utils.crud_utils import revive_item
from rhesis.backend.app.utils.user_model_utils import check_metric_model_fits
from rhesis.dev_cycle import normalise_remote

#: They are reviewed one after another while the request waits.
MAX_NEW_CODE_METRICS = 10


#: What a file says its requirements mean, by requirement id, in its ``file_source``.
DESCRIPTIONS_KEY = "requirement_descriptions"


@dataclass
class _Requirement:
    """A requirement the file defines, its row, and the metrics the file gives it."""

    said: SyncedRequirement
    row: models.Requirement
    metrics: List[models.Metric]
    # Its tests' other requirement, renamed on Rhesis since: only the shown file moves them.
    other_ids: Set[UUID] = field(default_factory=set)


def sync_test_set(
    db: Session, data: schemas.TestSetSync, project_id: UUID, organization_id: str, user_id: str
) -> schemas.TestSetSyncResponse:
    """Raises ValueError, naming the metric, for one that doesn't exist or can't be saved."""
    # Two syncs at once would both find a version missing. One lock for the project, since
    # its files share their metrics.
    advisory_xact_lock(db, f"test_set_sync:{project_id}")
    if data.pulled_from:
        _pull(db, data, data.pulled_from, project_id, organization_id)
    test_set, created, was_deleted = _test_set(db, data, project_id, organization_id, user_id)
    shown = created or was_deleted or _takes_over(test_set, data.source)
    (metrics, *of_requirements), new_metric_ids, warnings = _metrics(
        db, data, shown, project_id, organization_id, user_id
    )
    cache = _BulkEntityCache()
    requirements = [
        _Requirement(
            said, _requirement_row(db, said.name, cache, project_id, organization_id, user_id), own
        )
        for said, own in zip(data.requirements, of_requirements, strict=True)
    ]
    if data.pulled_from:
        _check_metrics_are_the_sets(db, test_set, metrics, requirements, organization_id)
    tests = _tests(db, data, test_set, requirements, shown, organization_id, user_id)
    if shown:
        _show(
            db, data, test_set, tests, metrics, requirements, project_id, organization_id, user_id
        )
    db.flush()

    def versions(rows: List[models.Metric]) -> List[SyncedMetricVersion]:
        return [
            SyncedMetricVersion(name=m.name, id=m.id, created=m.id in new_metric_ids) for m in rows
        ]

    others = []
    if data.source.on_default_branch:
        others = _other_files(db, test_set, project_id)
        warnings += _defined_differently(db, test_set, requirements, organization_id)
    return schemas.TestSetSyncResponse(
        id=test_set.id,
        key=data.key,
        name=test_set.name,
        created=created,
        shown=shown or _shows_the_same(db, data, test_set, tests, metrics, requirements),
        shown_branch=(test_set.file_source or {}).get("branch"),
        tests=tests,
        metrics=versions(metrics),
        requirements=[
            SyncedRequirementVersion(name=r.row.name, id=i, metrics=versions(r.metrics))
            for r in requirements
            for i in (r.row.id, *r.other_ids)
        ],
        holdout=data.holdout,
        other_files=others,
        warnings=warnings,
    )


# --- The test set ------------------------------------------------------------------------


def _file_source(data: schemas.TestSetSync) -> Dict[str, Any]:
    source = data.source
    return {
        "repo": normalise_remote(source.remote_url),
        "path": source.path,
        "branch": source.branch,
        "commit": source.commit,
        "on_default_branch": source.on_default_branch,
        HOLDOUT_KEY: data.holdout,
    }


def _takes_over(test_set: models.TestSet, source: FileSource) -> bool:
    """The default branch always does. Another one, or a copy of the default branch that isn't
    what the remote has, only updates what it showed itself."""
    if source.on_default_branch:
        return True
    shown = test_set.file_source
    return not shown.get("on_default_branch") and shown.get("branch") == source.branch


def _shows_the_same(
    db: Session,
    data: schemas.TestSetSync,
    test_set: models.TestSet,
    tests: List[SyncedTestVersion],
    metrics: List[models.Metric],
    requirements: List[_Requirement],
) -> bool:
    """Whether the test set, showing another branch's file, already says what this one does."""
    source = test_set.file_source
    return (
        source.get("branch") is not None  # a pulled one waits for the default branch
        and (test_set.name, test_set.description) == (data.name, data.description)
        and source.get(HOLDOUT_KEY) == data.holdout
        and test_set_crud.get_linked_test_ids(db, test_set.id) == {test.id for test in tests}
        and test_set_crud.get_linked_metric_ids(db, test_set.id) == {m.id for m in metrics}
        and (source.get(REQUIREMENTS_KEY) or {}) == _metrics_by_requirement(requirements)
        and all(r.said.description in (None, r.row.description) for r in requirements)
    )


def _other_files(db: Session, test_set: models.TestSet, project_id: UUID) -> List[OtherFile]:
    """The repository's other test sets kept in files, so the SDK can name those whose file is
    gone."""
    rows = test_set_crud.get_other_files(
        db, project_id, test_set.file_source.get("repo"), test_set.id
    )
    return [OtherFile(name=name, path=path) for name, path in rows if path]


def _test_set(
    db: Session, data: schemas.TestSetSync, project_id: UUID, organization_id: str, user_id: str
) -> Tuple[models.TestSet, bool, bool]:
    """The file's test set, whether it is new, and whether it was in the trash."""
    source = _file_source(data)
    test_set = test_set_crud.get_file_test_set(db, project_id, source["repo"], data.key)
    if test_set is None:
        type_value = TestSetType.get_value(data.test_set_type)
        return (
            create_test_set_row(
                db,
                data,
                type_value,
                organization_id,
                user_id,
                key=data.key,
                file_source=source,
            ),
            True,
            False,
        )
    was_deleted = test_set.deleted_at is not None
    if was_deleted:
        revive_item(db, test_set, organization_id)
    if test_set.file_source.get("repo") != source["repo"]:  # it has a remote now
        test_set.file_source = {**test_set.file_source, "repo": source["repo"]}
    return test_set, False, was_deleted


def _show(
    db: Session,
    data: schemas.TestSetSync,
    test_set: models.TestSet,
    tests: List[SyncedTestVersion],
    metrics: List[models.Metric],
    requirements: List[_Requirement],
    project_id: UUID,
    organization_id: str,
    user_id: str,
) -> None:
    """Make the test set what the file says."""
    test_set.name = data.name
    test_set.description = data.description
    if data.short_description is not None:  # a YAML file has none
        test_set.short_description = data.short_description
    test_set.test_set_type_id = set_type_id(
        db, TestSetType.get_value(data.test_set_type), organization_id, user_id
    )
    test_set.file_source = {
        **_file_source(data),
        REQUIREMENTS_KEY: _metrics_by_requirement(requirements),
        DESCRIPTIONS_KEY: _descriptions(requirements),
    }
    if data.source.on_default_branch:
        _show_requirements(db, requirements, project_id, organization_id, user_id)

    wanted = {test.id for test in tests}
    linked = test_set_crud.get_linked_test_ids(db, test_set.id)
    test_set_crud.remove_tests_from_test_set(
        db, test_set.id, list(linked - wanted), organization_id
    )
    test_set_crud.add_tests_to_test_set(
        db, test_set.id, list(wanted - linked), organization_id, user_id
    )
    wanted_metrics = {metric.id for metric in metrics}
    for metric_id in test_set_crud.get_linked_metric_ids(db, test_set.id) - wanted_metrics:
        test_set_crud.unlink_metric(db, test_set.id, metric_id)
    attach_judges(db, test_set.id, metrics, organization_id, user_id)
    db.flush()
    update_test_set_attributes(db, str(test_set.id), organization_id, user_id)


# --- Pulling one made on the platform ----------------------------------------------------


def _pull(
    db: Session,
    data: schemas.TestSetSync,
    pulled: PulledTestSet,
    project_id: UUID,
    organization_id: str,
) -> None:
    """Make a test set made on the platform, and its tests, the file's. Pulling the same file
    again changes nothing, so a pull that was cut off can be repeated."""
    source = _file_source(data)
    test_set = test_set_crud.get_test_set(db, pulled.test_set_id, organization_id)
    if test_set is None or test_set.metric_id or test_set.explorer_row:
        raise ValueError("There is no such test set to pull")
    if test_set.project_id != project_id:
        raise ValueError(f"Test set {test_set.name!r} belongs to another project")
    of_this_name = test_set_crud.get_file_test_set(db, project_id, source["repo"], data.key)
    if of_this_name is not None and of_this_name.id != test_set.id:
        raise ValueError(f"{data.key!r} is already another test set's file: use another name")
    if test_set.key is not None and of_this_name is None:
        raise ValueError(
            f"Test set {test_set.name!r} is already kept as {test_set.file_source.get('path')} "
            f"in {test_set.file_source.get('repo') or 'a repository without a remote'}"
        )
    _pull_tests(db, data, pulled, test_set)
    if test_set.key is None:
        test_set.key = data.key
        # No branch's yet, so only the default branch takes over what it shows.
        test_set.file_source = {**source, "branch": None, "on_default_branch": False}
    db.flush()


def _pull_tests(
    db: Session, data: schemas.TestSetSync, pulled: PulledTestSet, test_set: models.TestSet
) -> None:
    rows = {row.id: row for row in test_crud.get_tests_to_pull(db, test_set.id)}
    if len(data.tests) != len(rows) or {pulled.tests.get(t.key) for t in data.tests} != set(rows):
        raise ValueError(
            f"The tests of {test_set.name!r} are not the ones in the file: they changed on "
            "Rhesis since. Pull it again"
        )
    pairs = [(test, rows[pulled.tests[test.key]]) for test in data.tests]
    _refuse(
        pairs,
        lambda _, row: ((row.test_metadata or {}).get("source") or "").startswith("garak"),
        "come from garak, whose detectors need more than a file holds",
    )
    with_files = entity_ids_with_files(db, EntityType.TEST.value, list(rows))
    _refuse(pairs, lambda _, row: str(row.id) in with_files, "have attached files")
    # Another file's test stays that file's; this one gets a version of its own.
    pairs = [(t, row) for t, row in pairs if row.file_test_set_id in (None, test_set.id)]
    _refuse(
        pairs,
        lambda test, row: row.key not in (None, test.key) or not _says_the_same(test, row),
        "are not what the file says",
    )
    for test, row in pairs:
        row.key, row.content_hash = test.key, hash_test(test)
        row.file_test_set_id = test_set.id


def _refuse(
    pairs: List[Tuple[SyncedTest, models.Test]],
    is_wrong: Callable[[SyncedTest, models.Test], bool],
    why: str,
) -> None:
    if wrong := [test.key for test, row in pairs if is_wrong(test, row)]:
        more = f" and {len(wrong) - 5} more" if len(wrong) > 5 else ""
        raise ValueError(f"Can't pull this test set. Tests {', '.join(wrong[:5])}{more} {why}")


def _says_the_same(test: SyncedTest, row: models.Test) -> bool:
    try:
        return hash_stored_test(row, test.key) == hash_test(test)
    except ValueError:
        return False


def _check_metrics_are_the_sets(
    db: Session,
    test_set: models.TestSet,
    metrics: List[models.Metric],
    requirements: List[_Requirement],
    organization_id: str,
) -> None:
    """A file names its metrics, and another metric may have the same name."""
    pairs = [(metric_crud.get_test_set_metrics(db, test_set.id, organization_id), metrics)]
    pairs += [
        (metric_crud.get_all_requirement_metrics(db, r.row.id), r.metrics)
        for r in requirements
        if r.metrics
    ]
    missed = sorted({m.name for linked, found in pairs for m in linked if m not in found})
    if missed:
        raise ValueError(
            f"Can't pull this test set. The file would not find its metrics {', '.join(missed)}: "
            "another metric may have the same name. Rename one of them first"
        )


# --- Its tests ---------------------------------------------------------------------------


def _tests(
    db: Session,
    data: schemas.TestSetSync,
    test_set: models.TestSet,
    requirements: List[_Requirement],
    shown: bool,
    organization_id: str,
    user_id: str,
) -> List[SyncedTestVersion]:
    """The row of each test's version, in the file's order; the missing ones are created."""
    keys = [test.key for test in data.tests]
    stored = {
        (row.key, row.content_hash): row
        for row in test_crud.get_file_test_versions(db, test_set.id, keys)
    }
    versions = [(test, hash_test(test)) for test in data.tests]
    ids: Dict[str, Any] = {}
    missing = []
    cache = _BulkEntityCache()
    defined = {_lowered(r.said.name): r for r in requirements}
    for test, content_hash in versions:
        row = stored.get((test.key, content_hash))
        if row is None:
            missing.append((test, content_hash))
            continue
        ids[test.key] = row.id
        if row.deleted_at is not None:
            revive_item(db, row, organization_id)
        _repair_requirement(db, row, test.requirement, cache, organization_id, user_id)
        requirement = defined.get(_lowered(test.requirement or ""))
        if requirement and row.requirement_id != requirement.row.id:
            if shown:
                row.requirement_id = requirement.row.id
            else:
                requirement.other_ids.add(row.requirement_id)
        if shown:
            _set_topic(db, row, test.topic, cache, organization_id, user_id)
    new_ids = bulk_create_tests(
        db,
        [
            {
                **test.model_dump(),
                "content_hash": content_hash,
                "file_test_set_id": test_set.id,
            }
            for test, content_hash in missing
        ],
        organization_id,
        user_id,
        test_type_value=TestSetType.get_value(data.test_set_type),
        # A prompt shared with another test would change with it.
        skip_prompt_dedup=True,
    )
    created = {test.key: new_id for (test, _), new_id in zip(missing, new_ids, strict=True)}
    return [
        SyncedTestVersion(key=key, id=ids.get(key) or created[key], created=key in created)
        for key in keys
    ]


def _set_topic(
    db: Session,
    row: models.Test,
    name: str,
    cache: _BulkEntityCache,
    organization_id: str,
    user_id: str,
) -> None:
    """Give a stored version the file's topic, which is not part of the version."""
    if _live(row.topic) and row.topic.name == name:
        return
    row.topic_id = _named(db, models.Topic, EntityType.TOPIC, name, cache, organization_id, user_id)


def _repair_requirement(
    db: Session,
    row: models.Test,
    name: Optional[str],
    cache: _BulkEntityCache,
    organization_id: str,
    user_id: str,
) -> None:
    """Replace a stored version's requirement if it was deleted: its metrics judge the test."""
    if name and name.strip() and not _live(row.requirement):
        row.requirement_id = _named(
            db, models.Requirement, EntityType.REQUIREMENT, name, cache, organization_id, user_id
        )


def _lowered(name: str) -> str:
    return name.strip().lower()


def _live(row: Any) -> bool:
    return row is not None and row.deleted_at is None


def _named(
    db: Session,
    model: Any,
    entity_type: EntityType,
    name: str,
    cache: _BulkEntityCache,
    organization_id: str,
    user_id: str,
) -> UUID:
    """The id of the topic or requirement with this name, made when there is none."""
    return create_entity_with_status(
        db=db,
        model=model,
        name=name,
        defaults=load_defaults(),
        entity_type=entity_type,
        organization_id=organization_id,
        user_id=user_id,
        cache=cache,
    ).id


# --- Its requirements --------------------------------------------------------------------


def _requirement_row(
    db: Session,
    name: str,
    cache: _BulkEntityCache,
    project_id: UUID,
    organization_id: str,
    user_id: str,
) -> models.Requirement:
    """The requirement with this name. A deleted one comes back, so earlier runs keep it."""
    deleted = requirement_crud.get_deleted_requirement(db, project_id, name)
    if deleted is not None:
        revive_item(db, deleted, organization_id)
    return cache.get_or_create_requirement(db, name, load_defaults(), organization_id, user_id)


def _metrics_by_requirement(requirements: List[_Requirement]) -> Dict[str, List[str]]:
    return {str(r.row.id): sorted(str(metric.id) for metric in r.metrics) for r in requirements}


def _descriptions(requirements: List[_Requirement]) -> Dict[str, str]:
    return {str(r.row.id): r.said.description for r in requirements if r.said.description}


def _defined_differently(
    db: Session, test_set: models.TestSet, requirements: List[_Requirement], organization_id: str
) -> List[str]:
    """What to say about requirements that another repository, or a push from code, defines in
    another way. Of the files in one repository, ``rhesis sync`` refuses that itself."""
    if not requirements:
        return []
    metrics, descriptions = _metrics_by_requirement(requirements), _descriptions(requirements)
    own = _file_place(test_set.file_source)
    warnings = []
    for file in test_set_crud.get_files_with_requirements(db, organization_id, test_set.id):
        repo, path = _file_place(file)
        if repo == own[0] and path and own[1]:
            continue
        where = " in ".join(filter(None, [path or "code", repo]))
        for requirement in requirements:
            i = str(requirement.row.id)
            theirs = file[REQUIREMENTS_KEY].get(i)
            described = (file.get(DESCRIPTIONS_KEY) or {}).get(i)
            if theirs is not None and (theirs, described) != (metrics[i], descriptions.get(i)):
                warnings.append(
                    f"requirement {requirement.row.name!r} is defined differently in {where}. "
                    "Rhesis shows the description synced last and links the metrics of both. "
                    "Make the two the same, or rename one"
                )
    return warnings


def _file_place(source: Dict[str, Any]) -> Tuple[Optional[str], Optional[str]]:
    return source.get("repo"), source.get("path")


def _show_requirements(
    db: Session,
    requirements: List[_Requirement],
    project_id: UUID,
    organization_id: str,
    user_id: str,
) -> None:
    """Make the shared requirements what the files say. Links made on Rhesis stay."""
    for requirement in requirements:
        if requirement.said.description is not None:
            requirement.row.description = requirement.said.description
        for metric in requirement.metrics:
            metric_crud.add_requirement_to_metric(
                db,
                metric.id,
                requirement.row.id,
                UUID(user_id),
                UUID(organization_id),
                from_file=True,
            )
    db.flush()  # the files read below include this one, as it is now
    given: Dict[str, Set[str]] = {}
    for file in test_set_crud.get_files_with_requirements(db, organization_id):
        for requirement_id, metric_ids in file[REQUIREMENTS_KEY].items():
            given.setdefault(requirement_id, set()).update(metric_ids)
    metric_crud.unlink_metrics_no_file_gives(db, project_id, given)


# --- Its metrics -------------------------------------------------------------------------


def _metrics(
    db: Session,
    data: schemas.TestSetSync,
    shown: bool,
    project_id: UUID,
    organization_id: str,
    user_id: str,
) -> Tuple[List[List[models.Metric]], set, List[str]]:
    """The metrics of the test set and then of each requirement: the saved ones the file names
    and the versions of those it defines. Then which are new, and what the platform noticed
    about the new ones."""
    lists = [data.metrics, *(requirement.metrics for requirement in data.requirements)]
    # Hashed once: saving a metric fills in more of it.
    hashed = [{hash_metric(m): m for m in entries if not isinstance(m, str)} for entries in lists]
    defined = {key: metric for metrics in hashed for key, metric in metrics.items()}
    by_name = {_lowered(metric.name): key for key, metric in defined.items()}
    rows, new_ids, warnings = _defined_metrics(
        db, defined, shown, project_id, organization_id, user_id
    )
    found = []
    for entries, own in zip(lists, hashed, strict=True):
        names = [entry for entry in entries if isinstance(entry, str)]
        saved = [name for name in names if _lowered(name) not in by_name]
        # A name the file defines means that metric, whichever list defines it.
        here = [*own, *(by_name[_lowered(name)] for name in names if _lowered(name) in by_name)]
        metrics = resolve_judges(db, saved, organization_id, user_id) + [rows[key] for key in here]
        found.append(list({metric.id: metric for metric in metrics}.values()))
    return found, new_ids, warnings


def _defined_metrics(
    db: Session,
    defined: Dict[str, schemas.MetricCreate],
    shown: bool,
    project_id: UUID,
    organization_id: str,
    user_id: str,
) -> Tuple[Dict[str, models.Metric], set, List[str]]:
    """The row of each metric the file defines, by its hash; the missing ones are created."""
    rows = {
        row.content_hash: row
        for row in metric_crud.get_metric_versions(db, project_id, list(defined))
    }
    new_ids, warnings = set(), []
    new = {key: metric for key, metric in defined.items() if key not in rows}
    if sum(m.class_name == CODE_METRIC_CLASS for m in new.values()) > MAX_NEW_CODE_METRICS:
        raise ValueError(
            f"a sync can add at most {MAX_NEW_CODE_METRICS} new code metrics, because each one "
            "is reviewed. Sync some of them first, then add the rest"
        )
    # Before any row is locked: a review can take a while.
    code = {
        content_hash: _checked_code(db, metric, organization_id, user_id)
        for content_hash, metric in new.items()
    }
    for content_hash, metric in defined.items():
        row = rows.get(content_hash)
        if row is None:
            row = _create_metric(
                db, metric, content_hash, project_id, organization_id, user_id, code[content_hash]
            )
            rows[content_hash] = row
            new_ids.add(row.id)
            found = target_key_warnings(db, organization_id, str(project_id), row.config)
            found = [*found, *code[content_hash].warnings]
            warnings += [f"metric {metric.name!r}: {warning}" for warning in found]
        elif row.deleted_at is not None:
            revive_item(db, row, organization_id)
        if shown:  # not part of the version
            row.description, row.explanation = metric.description, metric.explanation
    return rows, new_ids, warnings


def _checked_code(
    db: Session, metric: schemas.MetricCreate, organization_id: str, user_id: str
) -> CodeCheck:
    try:
        return check_code_on_save(db, metric, organization_id, user_id)
    except CodeRefused as error:
        raise ValueError(f"metric {metric.name!r}: {error}") from error


def _create_metric(
    db: Session,
    metric: schemas.MetricCreate,
    content_hash: str,
    project_id: UUID,
    organization_id: str,
    user_id: str,
    code: CodeCheck,
) -> models.Metric:
    model_id = str(metric.model_id) if metric.model_id else None
    try:
        check_metric_model_fits(db, model_id, organization_id, metric.score_type)
        follow_saved_target(db, organization_id, metric, project_id)
    except (SavedTargetNotFound, ValueError) as error:
        raise ValueError(f"metric {metric.name!r}: {error}") from error
    code.keep_on(metric)
    metric.owner_id = metric.owner_id or UUID(user_id)
    return metric_crud.create_metric(
        db, metric, organization_id, user_id, content_hash=content_hash
    )
