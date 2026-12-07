"""OpenAPI to JSON Schema utilities for MCP tool definitions.

Resolves ``$ref`` pointers and builds flat input schemas from OpenAPI
operation objects (path/query params + request body fields).
"""

from typing import Any, Dict, List

#: The generic argument that ties a call to a dev session (sent as X-Rhesis-Session).
SESSION_ARGUMENT = "session_id"
SESSION_ARGUMENT_SCHEMA = {
    "type": "string",
    "format": "uuid",
    "description": (
        "The session this call belongs to. Pass it on every call during a session; "
        "it sets the project and groups what you create."
    ),
}
#: Tools a session does not apply to: they work across projects, or start the session.
SESSIONLESS_TOOLS = frozenset(
    {"list_projects", "get_project", "create_project", "get_job_status", "start_session"}
)


def resolve_ref(ref: str, openapi_schema: dict) -> dict:
    """Resolve a ``$ref`` like ``#/components/schemas/Foo``."""
    parts = ref.lstrip("#/").split("/")
    result = openapi_schema
    for part in parts:
        result = result.get(part, {})
    return result


def resolve_schema_references(schema: dict, openapi_schema: dict) -> dict:
    """Recursively resolve all ``$ref`` pointers in a JSON Schema.

    Returns a new dict with refs replaced by their resolved content.
    """
    if not isinstance(schema, dict):
        return schema

    if "$ref" in schema:
        resolved = resolve_ref(schema["$ref"], openapi_schema)
        return resolve_schema_references(resolved, openapi_schema)

    result = {}
    for key, value in schema.items():
        if isinstance(value, dict):
            result[key] = resolve_schema_references(value, openapi_schema)
        elif isinstance(value, list):
            result[key] = [
                resolve_schema_references(item, openapi_schema) if isinstance(item, dict) else item
                for item in value
            ]
        else:
            result[key] = value
    return result


def build_input_schema(
    operation: dict,
    openapi_schema: dict,
    yaml_param_overrides: Dict[str, dict],
    *,
    session_argument: bool = False,
) -> dict:
    """Build a combined JSON Schema for an MCP tool from OpenAPI.

    Merges path params, query params, and request body fields into
    a single flat ``{"type": "object", "properties": ...}`` schema. With
    *session_argument*, adds the optional ``session_id`` unless the route already
    takes one (the session tools, where it is the path parameter).
    """
    properties: Dict[str, Any] = {}
    required: List[str] = []

    # Path and query parameters (identified by param["in"])
    for param in operation.get("parameters", []):
        param_in = param.get("in", "")
        if param_in not in ("path", "query"):
            continue

        name = param["name"]
        # OData params are declared with aliases like "$filter"/"$select".
        # "$" is not allowed in tool-schema property names by the Anthropic
        # API (^[a-zA-Z0-9_.-]{1,64}$), so expose a sanitized key. The
        # dispatcher maps it back to the real param name when forwarding.
        prop_name = name.lstrip("$")
        param_schema = resolve_schema_references(
            param.get("schema", {"type": "string"}), openapi_schema
        )
        prop: Dict[str, Any] = dict(param_schema)

        # Use OpenAPI description, allow YAML override (keyed by sanitized name)
        description = param.get("description", "")
        if prop_name in yaml_param_overrides:
            description = yaml_param_overrides[prop_name].get("description", description)
        if description:
            prop["description"] = description

        properties[prop_name] = prop

        if param.get("required", param_in == "path"):
            required.append(prop_name)

    # Request body fields (flattened into top-level properties)
    request_body = operation.get("requestBody", {})
    content = request_body.get("content", {}).get("application/json", {})
    body_schema = content.get("schema", {})

    if body_schema:
        body_schema = resolve_schema_references(body_schema, openapi_schema)
        body_props = body_schema.get("properties", {})
        body_required = set(body_schema.get("required", []))

        for field_name, field_schema in body_props.items():
            # Skip fields that collide with path/query params
            if field_name in properties:
                continue

            prop = dict(field_schema)

            # Apply YAML parameter description override
            if field_name in yaml_param_overrides:
                override_desc = yaml_param_overrides[field_name].get("description")
                if override_desc:
                    prop["description"] = override_desc

            properties[field_name] = prop

            if field_name in body_required:
                required.append(field_name)

    # YAML-only parameters not matched by OpenAPI path/query/body fields.
    # Useful for generic body types like Dict[str, Any] where OpenAPI
    # produces no explicit properties.
    for param_name, param_override in yaml_param_overrides.items():
        if param_name not in properties:
            prop = {"type": "string"}
            desc = param_override.get("description")
            if desc:
                prop["description"] = desc
            properties[param_name] = prop

    if session_argument and SESSION_ARGUMENT not in properties:
        properties[SESSION_ARGUMENT] = dict(SESSION_ARGUMENT_SCHEMA)

    input_schema: Dict[str, Any] = {
        "type": "object",
        "properties": properties,
    }
    if required:
        input_schema["required"] = required
    return input_schema
