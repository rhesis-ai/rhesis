# Direct requests

Skip the full workflow when intent is a single action:

| Request | Action |
|---|---|
| List test sets / metrics / requirements | `list_*` with `$select` |
| Update / improve metric X | `list_metrics` → `improve_metric` or `update_metric` |
| Update requirement Y | `list_requirements` → `update_requirement` |
| Link metric A to requirement B | resolve both → `add_requirement_to_metric` |
| A metric or judge for endpoint X | `get_endpoint` → target from its `report` → reuse only a metric with that target, else create one; `not_possible` → say what to map, create nothing |
| Unlink | `get_metric_requirements` → `remove_requirement_from_metric` |
| Ground tests in doc | `create_source` → `generate_test_set` with source id |
| Show test set contents | `list_test_set_tests` |
| Compare two runs | `get_insights` `entity=test_result` `group_by=[test_run]` |
| Who changed X / what changed since a date | resolve X → `list_audit_events`; see `audit-log.md` |

Always resolve entities by name — never ask for raw IDs.

Tool reference: `tool-catalog.md`. OData: `odata-patterns.md`.
