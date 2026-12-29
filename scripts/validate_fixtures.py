#!/usr/bin/env python3
"""Validate the Symposion v3 wire contract and its executable fixtures.

The validator uses only the Python standard library. It validates fixture
payloads against the schemas in protocol/openapi.json, checks OpenAPI
references and endpoint coverage, verifies the table and generic
request/response architecture, checks compatibility with unknown error values,
and enforces protocol invariants such as explicit recipients, typed fields,
response locking, visibility filtering, distinct close/reveal/cancel
semantics, atomic reveal, cancellation without disclosure, no cross-request
leakage, reconnect, consecutive requests and table closure behavior.
"""

from __future__ import annotations

import copy
import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
OPENAPI_PATH = ROOT / "protocol" / "openapi.json"
FIXTURE_PATHS = [
    ROOT / "fixtures" / "rps_reference_workflow.json",
    ROOT / "fixtures" / "manual_requests.json",
    ROOT / "fixtures" / "character_sheet_form.json",
    ROOT / "fixtures" / "membership_and_errors.json",
    ROOT / "fixtures" / "table_naming.json",
    ROOT / "fixtures" / "table_listing.json",
]
STALE_LIFECYCLE_FIXTURES = {
    ROOT / "fixtures" / "rps_lifecycle.json",
    ROOT / "fixtures" / "rps_host_authority.json",
}

EXPECTED_OPERATIONS = {
    ("/v3/protocol", "get"),
    ("/v3/tables", "get"),
    ("/v3/tables", "post"),
    ("/v3/tables/{table_id}", "get"),
    ("/v3/tables/{table_id}/rename", "post"),
    ("/v3/tables/{table_id}/invitations", "post"),
    ("/v3/tables/{table_id}/invitations", "get"),
    ("/v3/tables/{table_id}/invitations/{invitation_id}", "delete"),
    ("/v3/invitations/accept", "post"),
    ("/v3/tables/{table_id}/members/{participant_id}", "delete"),
    ("/v3/tables/{table_id}/close", "post"),
    ("/v3/tables/{table_id}/profiles", "get"),
    ("/v3/tables/{table_id}/profiles/{profile_id}", "get"),
    ("/v3/tables/{table_id}/requests", "get"),
    ("/v3/tables/{table_id}/requests", "post"),
    ("/v3/tables/{table_id}/requests/{request_id}", "get"),
    ("/v3/tables/{table_id}/requests/{request_id}/responses", "post"),
    ("/v3/tables/{table_id}/requests/{request_id}/close", "post"),
    ("/v3/tables/{table_id}/requests/{request_id}/reveal", "post"),
    ("/v3/tables/{table_id}/requests/{request_id}/cancel", "post"),
}

ANNOTATION_KEYWORDS = {"description", "title", "discriminator", "x-known-values"}
SCHEMA_KEYWORDS = {
    "$ref",
    "type",
    "const",
    "enum",
    "oneOf",
    "anyOf",
    "allOf",
    "not",
    "if",
    "then",
    "else",
    "properties",
    "required",
    "items",
    "minItems",
    "maxItems",
    "minLength",
    "maxLength",
    "pattern",
    "minimum",
    "maximum",
    "additionalProperties",
} | ANNOTATION_KEYWORDS

FORBIDDEN_DISCRIMINATORS = {
    "game_type",
    "game_id",
    "profile_id",
    "profile",
    "round_id",
    "session_id",
    "player_id",
    "winner",
    "outcome",
    "result",
    "current_game_id",
}
FORBIDDEN_SCHEMA_PREFIXES = ("Rps", "Game", "Player", "Round", "Session")


def load_json(path: Path) -> Any:
    """Load and parse a JSON file, raising a readable error on failure."""
    try:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"cannot load {path}: {exc}") from exc


def resolve_pointer(document: Any, reference: str) -> Any:
    """Resolve a local JSON pointer reference such as #/components/schemas/X."""
    if not reference.startswith("#/"):
        raise KeyError(f"unsupported non-local reference: {reference}")
    node = document
    for raw_part in reference[2:].split("/"):
        part = raw_part.replace("~1", "/").replace("~0", "~")
        if isinstance(node, dict) and part in node:
            node = node[part]
        elif isinstance(node, list) and part.isdigit() and int(part) < len(node):
            node = node[int(part)]
        else:
            raise KeyError(f"unresolved reference: {reference}")
    return node


def json_type_matches(value: Any, expected: str) -> bool:
    """Check a JSON Schema primitive type name against a Python value."""
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "null":
        return value is None
    return False


class SchemaValidator:
    """Minimal JSON Schema 2020-12 validator for the keywords used here."""

    def __init__(self, document: dict[str, Any]) -> None:
        self.document = document

    def validate(self, instance: Any, schema: dict[str, Any], path: str = "$") -> list[str]:
        """Return human-readable validation errors for an instance."""
        errors: list[str] = []

        unknown_keywords = set(schema) - SCHEMA_KEYWORDS
        if unknown_keywords:
            return [f"{path}: unsupported schema keywords {sorted(unknown_keywords)}"]

        if "$ref" in schema:
            try:
                target = resolve_pointer(self.document, schema["$ref"])
            except KeyError as exc:
                return [f"{path}: {exc}"]
            errors.extend(self.validate(instance, target, path))
            siblings = {
                key: value
                for key, value in schema.items()
                if key != "$ref" and key not in ANNOTATION_KEYWORDS
            }
            if siblings:
                errors.extend(self.validate(instance, siblings, path))
            return errors

        if "type" in schema:
            expected_types = schema["type"]
            if isinstance(expected_types, str):
                expected_types = [expected_types]
            if not any(json_type_matches(instance, item) for item in expected_types):
                return [f"{path}: expected type {schema['type']}, got {type(instance).__name__}"]

        if "const" in schema and instance != schema["const"]:
            errors.append(f"{path}: expected const {schema['const']!r}, got {instance!r}")

        if "enum" in schema and instance not in schema["enum"]:
            errors.append(f"{path}: value {instance!r} is not in {schema['enum']!r}")

        if "oneOf" in schema:
            matches = []
            for branch in schema["oneOf"]:
                branch_errors = self.validate(instance, branch, path)
                if not branch_errors:
                    matches.append(branch)
            if len(matches) != 1:
                errors.append(f"{path}: expected exactly one oneOf branch match, got {len(matches)}")

        if "anyOf" in schema:
            if not any(not self.validate(instance, branch, path) for branch in schema["anyOf"]):
                errors.append(f"{path}: no anyOf branch matched")

        if "allOf" in schema:
            for branch in schema["allOf"]:
                errors.extend(self.validate(instance, branch, path))

        if "not" in schema:
            if not self.validate(instance, schema["not"], path):
                errors.append(f"{path}: must not match the forbidden schema")

        if "if" in schema:
            condition_holds = not self.validate(instance, schema["if"], path)
            if condition_holds:
                if "then" in schema:
                    errors.extend(self.validate(instance, schema["then"], path))
            elif "else" in schema:
                errors.extend(self.validate(instance, schema["else"], path))

        if isinstance(instance, (int, float)) and not isinstance(instance, bool):
            if "minimum" in schema and instance < schema["minimum"]:
                errors.append(f"{path}: expected value >= {schema['minimum']}")
            if "maximum" in schema and instance > schema["maximum"]:
                errors.append(f"{path}: expected value <= {schema['maximum']}")

        if isinstance(instance, dict):
            for required_key in schema.get("required", []):
                if required_key not in instance:
                    errors.append(f"{path}: missing required property {required_key!r}")
            properties = schema.get("properties", {})
            for key, value in instance.items():
                if key in properties:
                    errors.extend(self.validate(value, properties[key], f"{path}.{key}"))
                else:
                    additional = schema.get("additionalProperties", True)
                    if additional is False:
                        errors.append(f"{path}: unexpected property {key!r}")
                    elif isinstance(additional, dict):
                        errors.extend(self.validate(value, additional, f"{path}.{key}"))

        if isinstance(instance, list):
            if "minItems" in schema and len(instance) < schema["minItems"]:
                errors.append(f"{path}: expected at least {schema['minItems']} items")
            if "maxItems" in schema and len(instance) > schema["maxItems"]:
                errors.append(f"{path}: expected at most {schema['maxItems']} items")
            item_schema = schema.get("items")
            if item_schema is not None:
                for index, item in enumerate(instance):
                    errors.extend(self.validate(item, item_schema, f"{path}[{index}]"))

        if isinstance(instance, str):
            if "minLength" in schema and len(instance) < schema["minLength"]:
                errors.append(f"{path}: expected string length >= {schema['minLength']}")
            if "maxLength" in schema and len(instance) > schema["maxLength"]:
                errors.append(f"{path}: expected string length <= {schema['maxLength']}")
            if "pattern" in schema and re.search(schema["pattern"], instance) is None:
                errors.append(f"{path}: string does not match pattern {schema['pattern']!r}")

        return errors


def collect_refs(value: Any) -> list[str]:
    """Collect all local $ref strings in a JSON document."""
    refs: list[str] = []
    if isinstance(value, dict):
        for key, item in value.items():
            if key == "$ref" and isinstance(item, str):
                refs.append(item)
            else:
                refs.extend(collect_refs(item))
    elif isinstance(value, list):
        for item in value:
            refs.extend(collect_refs(item))
    return refs


def collect_declared_properties(value: Any) -> set[str]:
    """Collect property names declared anywhere inside a schema fragment."""
    names: set[str] = set()
    if isinstance(value, dict):
        properties = value.get("properties")
        if isinstance(properties, dict):
            names.update(properties)
        for item in value.values():
            names.update(collect_declared_properties(item))
    elif isinstance(value, list):
        for item in value:
            names.update(collect_declared_properties(item))
    return names


def known_values(schema: dict[str, Any]) -> list[str]:
    """Return documented known values for an open extensible identifier schema."""
    values = schema.get("x-known-values")
    if isinstance(values, list):
        return [item for item in values if isinstance(item, str)]
    return []


def validate_openapi(document: dict[str, Any]) -> tuple[list[str], dict[str, int]]:
    """Validate OpenAPI structure, references and required operations."""
    errors: list[str] = []
    stats = {"schemas": 0, "operations": 0}

    if not str(document.get("openapi", "")).startswith("3.1"):
        errors.append("openapi.json: expected OpenAPI 3.1.x document")
    if not isinstance(document.get("info"), dict):
        errors.append("openapi.json: missing info object")
    paths = document.get("paths")
    if not isinstance(paths, dict):
        return errors + ["openapi.json: missing paths object"], stats

    schemas = document.get("components", {}).get("schemas", {})
    if not isinstance(schemas, dict) or not schemas:
        errors.append("openapi.json: missing component schemas")
    stats["schemas"] = len(schemas)

    for reference in collect_refs(document):
        try:
            resolve_pointer(document, reference)
        except KeyError as exc:
            errors.append(f"openapi.json: {exc}")

    found_operations: set[tuple[str, str]] = set()
    operation_ids: set[str] = set()
    http_methods = {"get", "post", "delete", "put", "patch"}
    for path, path_item in paths.items():
        if not path.startswith("/v3/"):
            errors.append(f"openapi.json: path {path!r} must be under /v3/")
        if any(segment in path for segment in ("/games", "/players", "/rps")):
            errors.append(f"openapi.json: path {path!r} must not define game, player or RPS endpoints")
        if path.endswith("/start"):
            errors.append(f"openapi.json: path {path!r} must not define separate start operations")
        if not isinstance(path_item, dict):
            errors.append(f"openapi.json: invalid path item for {path!r}")
            continue
        for method, operation in path_item.items():
            if method not in http_methods:
                continue
            found_operations.add((path, method))
            stats["operations"] += 1
            if not isinstance(operation, dict):
                errors.append(f"openapi.json: invalid {method.upper()} {path}")
                continue
            operation_id = operation.get("operationId")
            if not isinstance(operation_id, str) or not operation_id:
                errors.append(f"openapi.json: {method.upper()} {path} missing operationId")
            elif operation_id in operation_ids:
                errors.append(f"openapi.json: duplicate operationId {operation_id!r}")
            else:
                operation_ids.add(operation_id)
            if not operation.get("summary"):
                errors.append(f"openapi.json: {method.upper()} {path} missing summary")
            if not isinstance(operation.get("responses"), dict) or not operation["responses"]:
                errors.append(f"openapi.json: {method.upper()} {path} missing responses")

    missing = sorted(EXPECTED_OPERATIONS - found_operations)
    for path, method in missing:
        errors.append(f"openapi.json: missing operation {method.upper()} {path}")
    unexpected = sorted(found_operations - EXPECTED_OPERATIONS)
    for path, method in unexpected:
        errors.append(f"openapi.json: unexpected operation {method.upper()} {path}")

    return errors, stats


def validate_architecture(document: dict[str, Any], validator: SchemaValidator) -> list[str]:
    """Verify table and generic request/response contract boundaries structurally."""
    errors: list[str] = []
    schemas = document.get("components", {}).get("schemas", {})
    if not isinstance(schemas, dict):
        return ["openapi.json: missing component schemas for architecture checks"]

    def require(name: str) -> dict[str, Any] | None:
        schema = schemas.get(name)
        if not isinstance(schema, dict):
            errors.append(f"openapi.json: missing component schema {name!r}")
            return None
        return schema

    for name in schemas:
        if any(name.startswith(prefix) for prefix in FORBIDDEN_SCHEMA_PREFIXES):
            errors.append(f"openapi.json: schema {name!r} looks game, player, session or profile specific")

    table_schemas = [
        "TableMember",
        "TableName",
        "PublicTableId",
        "TableView",
        "TableList",
        "RenameTableRequest",
        "Invitation",
        "InvitationList",
        "AcceptInvitationRequest",
    ]
    request_schemas = [
        "FieldType",
        "FieldKey",
        "ChoiceValue",
        "FieldLabel",
        "RequestTitle",
        "RequestContent",
        "ChoiceOption",
        "SingleChoiceField",
        "FreeTextField",
        "RequestField",
        "RequestStatus",
        "ResponseVisibility",
        "RecipientList",
        "ResponseContent",
        "NullableResponseContent",
        "ResponseEntry",
        "YouView",
        "RequestView",
        "RequestSummary",
        "RequestList",
        "CreateRequestRequest",
        "SubmitResponseRequest",
    ]
    profile_schemas = [
        "ProfileId",
        "ProfileName",
        "ProfileDescription",
        "HostParticipation",
        "ProfileRequestTemplate",
        "ProfileSummary",
        "ProfileView",
        "ProfileList",
    ]
    for name in table_schemas + request_schemas:
        schema = require(name)
        if schema is None:
            continue
        refs = collect_refs(schema)
        if any(any(token in ref for token in ("/Game", "/Rps", "/Profile", "/Player", "/Round", "/Session")) for ref in refs):
            errors.append(f"openapi.json: generic schema {name!r} must not reference game-specific or profile schemas")
        leaked = collect_declared_properties(schema) & FORBIDDEN_DISCRIMINATORS
        if leaked:
            errors.append(
                f"openapi.json: generic schema {name!r} declares forbidden discriminators {sorted(leaked)}"
            )
        if name in table_schemas and any("/Request" in ref for ref in refs):
            errors.append(f"openapi.json: table schema {name!r} must not reference request schemas")

    profile_state_refs = {
        "RequestView",
        "RequestSummary",
        "RequestList",
        "CreateRequestRequest",
        "SubmitResponseRequest",
        "ResponseEntry",
        "ResponseContent",
        "YouView",
    }
    for name in profile_schemas:
        schema = require(name)
        if schema is None:
            continue
        ref_names = {
            ref.rsplit("/", 1)[-1]
            for ref in collect_refs(schema)
            if ref.startswith("#/components/schemas/")
        }
        if ref_names & profile_state_refs:
            errors.append(f"openapi.json: host-side profile schema {name!r} must stay separate from request/response state")
        if any(any(token in ref for token in ("/Game", "/Rps", "/Player", "/Round", "/Session")) for ref in collect_refs(schema)):
            errors.append(f"openapi.json: host-side profile schema {name!r} must not reference game-specific schemas")

    view = require("TableView")
    if view is not None:
        required = set(view.get("required", []))
        expected = {"table_id", "name", "public_id", "status", "host_id", "members"}
        if required != expected:
            errors.append(f"openapi.json: TableView required fields must be {sorted(expected)}, got {sorted(required)}")
        if "current_game_id" in collect_declared_properties(view):
            errors.append("openapi.json: TableView must not expose current_game_id in v3")

    status_schema = require("RequestStatus")
    if status_schema is not None:
        values = set(status_schema.get("enum", []))
        expected = {"open", "closed", "revealed", "cancelled"}
        if values != expected:
            errors.append(f"openapi.json: RequestStatus must define {sorted(expected)}, got {sorted(values)}")

    visibility_schema = require("ResponseVisibility")
    if visibility_schema is not None:
        if visibility_schema.get("enum"):
            errors.append("openapi.json: ResponseVisibility must be open for future modes, not a closed enum")
        if not visibility_schema.get("pattern"):
            errors.append("openapi.json: ResponseVisibility must define an identifier pattern")
        expected = {"hidden_until_reveal", "host_visible"}
        if set(known_values(visibility_schema)) != expected:
            errors.append(f"openapi.json: ResponseVisibility known values must be {sorted(expected)}")

    field_type = require("FieldType")
    if field_type is not None:
        if field_type.get("enum"):
            errors.append("openapi.json: FieldType must be open for future field types, not a closed enum")
        expected = {"single_choice", "free_text"}
        if set(known_values(field_type)) != expected:
            errors.append(f"openapi.json: FieldType known values must be {sorted(expected)}")

    request_field = require("RequestField")
    if request_field is not None:
        one_of_refs = {branch.get("$ref") for branch in request_field.get("oneOf", []) if isinstance(branch, dict)}
        if "#/components/schemas/SingleChoiceField" not in one_of_refs:
            errors.append("openapi.json: RequestField oneOf must include SingleChoiceField")
        if "#/components/schemas/FreeTextField" not in one_of_refs:
            errors.append("openapi.json: RequestField oneOf must include FreeTextField")
        mapping = request_field.get("discriminator", {}).get("mapping", {})
        if request_field.get("discriminator", {}).get("propertyName") != "type":
            errors.append("openapi.json: RequestField discriminator must use propertyName type")
        if mapping.get("single_choice") != "#/components/schemas/SingleChoiceField":
            errors.append("openapi.json: RequestField discriminator must map single_choice")
        if mapping.get("free_text") != "#/components/schemas/FreeTextField":
            errors.append("openapi.json: RequestField discriminator must map free_text")

    single_choice = require("SingleChoiceField")
    if single_choice is not None:
        if set(single_choice.get("required", [])) != {"type", "key", "label", "options"}:
            errors.append("openapi.json: SingleChoiceField must require type, key, label and options")
        if single_choice.get("properties", {}).get("type", {}).get("const") != "single_choice":
            errors.append("openapi.json: SingleChoiceField type must be const single_choice")
        options = single_choice.get("properties", {}).get("options", {})
        if options.get("minItems", 0) < 2:
            errors.append("openapi.json: SingleChoiceField must require at least two options")

    free_text = require("FreeTextField")
    if free_text is not None:
        if set(free_text.get("required", [])) != {"type", "key", "label", "max_length"}:
            errors.append("openapi.json: FreeTextField must require type, key, label and max_length")
        if free_text.get("properties", {}).get("type", {}).get("const") != "free_text":
            errors.append("openapi.json: FreeTextField type must be const free_text")
        max_length = free_text.get("properties", {}).get("max_length", {})
        if max_length.get("type") != "integer" or max_length.get("minimum", 0) < 1:
            errors.append("openapi.json: FreeTextField max_length must be a positive integer")

    request_view = require("RequestView")
    if request_view is not None:
        required = set(request_view.get("required", []))
        expected = {
            "request_id",
            "table_id",
            "title",
            "content",
            "fields",
            "recipients",
            "response_visibility",
            "status",
            "you",
            "responses",
        }
        if required != expected:
            errors.append(f"openapi.json: RequestView required fields must be {sorted(expected)}, got {sorted(required)}")
        refs = set(collect_refs(request_view))
        for expected_ref in (
            "#/components/schemas/RequestField",
            "#/components/schemas/RecipientList",
            "#/components/schemas/ResponseVisibility",
            "#/components/schemas/RequestStatus",
            "#/components/schemas/YouView",
            "#/components/schemas/ResponseEntry",
        ):
            if expected_ref not in refs:
                errors.append(f"openapi.json: RequestView must reference {expected_ref}")

    response_entry = require("ResponseEntry")
    if response_entry is not None:
        if set(response_entry.get("required", [])) != {"participant_id", "responded", "content"}:
            errors.append("openapi.json: ResponseEntry must require participant_id, responded and content")
        if "#/components/schemas/NullableResponseContent" not in set(collect_refs(response_entry)):
            errors.append("openapi.json: ResponseEntry content must reference NullableResponseContent")

    protocol_info = require("ProtocolInfo")
    if protocol_info is not None:
        if protocol_info.get("properties", {}).get("wire_version", {}).get("const") != 3:
            errors.append("openapi.json: ProtocolInfo wire_version must be 3")
        required = set(protocol_info.get("required", []))
        if required != {"wire_version", "contract_version", "field_types", "response_visibilities"}:
            errors.append("openapi.json: ProtocolInfo must require wire_version, contract_version, field_types and response_visibilities")

    host_participation = require("HostParticipation")
    if host_participation is not None:
        if set(host_participation.get("enum", [])) != {"optional", "required", "prohibited"}:
            errors.append("openapi.json: HostParticipation must define optional, required and prohibited")

    profile_template = require("ProfileRequestTemplate")
    if profile_template is not None:
        expected_required = {"title", "content", "fields", "response_visibility"}
        if set(profile_template.get("required", [])) != expected_required:
            errors.append(
                f"openapi.json: ProfileRequestTemplate must require {sorted(expected_required)}"
            )

    profile_view = require("ProfileView")
    if profile_view is not None:
        expected_required = {
            "profile_id",
            "name",
            "description",
            "builtin",
            "request_template",
            "host_participation",
            "minimum_recipients",
        }
        if set(profile_view.get("required", [])) != expected_required:
            errors.append(f"openapi.json: ProfileView must require {sorted(expected_required)}")
        if "#/components/schemas/ProfileRequestTemplate" not in set(collect_refs(profile_view)):
            errors.append("openapi.json: ProfileView must reference ProfileRequestTemplate")
        if "#/components/schemas/HostParticipation" not in set(collect_refs(profile_view)):
            errors.append("openapi.json: ProfileView must reference HostParticipation")

    profile_list = require("ProfileList")
    if profile_list is not None:
        if "#/components/schemas/ProfileSummary" not in set(collect_refs(profile_list)):
            errors.append("openapi.json: ProfileList must reference ProfileSummary")

    expected_error_codes = {
        "invalid_request",
        "unauthenticated",
        "not_a_member",
        "not_host",
        "not_a_recipient",
        "not_found",
        "conflict",
    }
    expected_conflict_reasons = {
        "table_closed",
        "request_state_invalid",
        "response_locked",
        "host_must_close",
    }
    error_code = require("ErrorCode")
    if error_code is not None and set(known_values(error_code)) != expected_error_codes:
        errors.append(
            f"openapi.json: ErrorCode known values must be {sorted(expected_error_codes)}, "
            f"got {sorted(known_values(error_code))}"
        )
    conflict_reason = require("ConflictReason")
    if conflict_reason is not None and set(known_values(conflict_reason)) != expected_conflict_reasons:
        errors.append(
            f"openapi.json: ConflictReason known values must be {sorted(expected_conflict_reasons)}, "
            f"got {sorted(known_values(conflict_reason))}"
        )

    paths = document.get("paths", {})
    table_operation_paths = [
        ("/v3/tables", "get"),
        ("/v3/tables", "post"),
        ("/v3/tables/{table_id}", "get"),
        ("/v3/tables/{table_id}/rename", "post"),
        ("/v3/tables/{table_id}/invitations", "post"),
        ("/v3/tables/{table_id}/invitations", "get"),
        ("/v3/tables/{table_id}/invitations/{invitation_id}", "delete"),
        ("/v3/invitations/accept", "post"),
        ("/v3/tables/{table_id}/members/{participant_id}", "delete"),
        ("/v3/tables/{table_id}/close", "post"),
    ]
    request_schema_names = set(request_schemas)

    def referenced_schema_names(value: Any) -> set[str]:
        names: set[str] = set()
        for ref in collect_refs(value):
            if ref.startswith("#/components/schemas/"):
                names.add(ref.rsplit("/", 1)[-1])
        return names

    for path, method in table_operation_paths:
        operation = paths.get(path, {}).get(method)
        if not isinstance(operation, dict):
            continue
        if referenced_schema_names(operation) & request_schema_names:
            errors.append(f"openapi.json: table operation {method.upper()} {path} must not reference request schemas")

    request_operations = [
        ("/v3/tables/{table_id}/requests", "post", "CreateRequestRequest"),
        ("/v3/tables/{table_id}/requests", "get", "RequestList"),
        ("/v3/tables/{table_id}/requests/{request_id}", "get", "RequestView"),
        ("/v3/tables/{table_id}/requests/{request_id}/responses", "post", "SubmitResponseRequest"),
        ("/v3/tables/{table_id}/requests/{request_id}/close", "post", None),
        ("/v3/tables/{table_id}/requests/{request_id}/reveal", "post", None),
        ("/v3/tables/{table_id}/requests/{request_id}/cancel", "post", None),
    ]
    for path, method, schema_name in request_operations:
        operation = paths.get(path, {}).get(method)
        if not isinstance(operation, dict):
            continue
        refs = referenced_schema_names(operation)
        if any(name.startswith("Profile") for name in refs):
            errors.append(f"openapi.json: request operation {method.upper()} {path} must not reference profile schemas")
        if schema_name is not None and schema_name not in refs:
            errors.append(f"openapi.json: {method.upper()} {path} must use {schema_name}")
        if path.endswith("/requests") and method == "post":
            if "RequestView" not in refs:
                errors.append(f"openapi.json: {method.upper()} {path} must reference RequestView")
        elif not (path.endswith("/requests") and method == "get"):
            if "RequestView" not in refs:
                errors.append(f"openapi.json: request operation {method.upper()} {path} must reference RequestView")

    profile_operations = [
        ("/v3/tables/{table_id}/profiles", "get", "ProfileList"),
        ("/v3/tables/{table_id}/profiles/{profile_id}", "get", "ProfileView"),
    ]
    for path, method, schema_name in profile_operations:
        operation = paths.get(path, {}).get(method)
        if not isinstance(operation, dict):
            continue
        refs = referenced_schema_names(operation)
        if schema_name not in refs:
            errors.append(f"openapi.json: {method.upper()} {path} must use {schema_name}")
        if refs & profile_state_refs:
            errors.append(f"openapi.json: profile operation {method.upper()} {path} must not expose request/response state")

    # Version 3 must not contain any leftover v2 game or RPS schema.
    for name, schema in schemas.items():
        if not isinstance(schema, dict):
            continue
        if any(token in name for token in ("Game", "Rps", "PlayerView")):
            errors.append(f"openapi.json: unexpected game-specific schema {name!r}")
        leaked = collect_declared_properties(schema) & {"game_type", "choice", "submitted", "revealed"}
        if leaked:
            errors.append(f"openapi.json: schema {name!r} declares v2 game-specific fields {sorted(leaked)}")

    return errors


def validate_compatibility(document: dict[str, Any], validator: SchemaValidator) -> list[str]:
    """Check open extensible error values and required conflict reason semantics."""
    errors: list[str] = []
    schemas = document.get("components", {}).get("schemas", {})
    envelope = schemas.get("ErrorEnvelope")
    if not isinstance(envelope, dict):
        return ["openapi.json: missing ErrorEnvelope schema"]

    for name in ("ErrorCode", "ConflictReason"):
        schema = schemas.get(name)
        if not isinstance(schema, dict):
            errors.append(f"openapi.json: missing {name} schema")
            continue
        if "enum" in schema:
            errors.append(f"openapi.json: {name} must be open for future compatible values, not a closed enum")
        if not schema.get("pattern"):
            errors.append(f"openapi.json: {name} must define an identifier pattern for future values")
        values = known_values(schema)
        if not values:
            errors.append(f"openapi.json: {name} must document known values in x-known-values")

    accepted_cases = {
        "unknown error code and reason with additive fields": {
            "error": {
                "code": "future_error_code",
                "message": "Future compatible error.",
                "details": {"reason": "future_reason", "additive": "ignored"},
                "additive": "ignored",
            },
            "additive": "ignored",
        },
        "unknown conflict reason with known code": {
            "error": {
                "code": "conflict",
                "message": "Future compatible conflict.",
                "details": {"reason": "future_reason"},
            }
        },
        "known conflict with known reason": {
            "error": {
                "code": "conflict",
                "message": "Conflict.",
                "details": {"reason": "table_closed"},
            }
        },
    }
    for label, payload in accepted_cases.items():
        case_errors = validator.validate(payload, envelope, "$compat")
        if case_errors:
            errors.append(f"openapi.json: error schema must accept {label}: {case_errors[0]}")

    rejected_cases = {
        "conflict without details": {
            "error": {"code": "conflict", "message": "Missing details."}
        },
        "conflict without required details.reason": {
            "error": {"code": "conflict", "message": "Missing reason.", "details": {}}
        },
        "non-identifier error code": {
            "error": {"code": "Future-Code", "message": "Invalid identifier."}
        },
    }
    for label, payload in rejected_cases.items():
        if not validator.validate(payload, envelope, "$compat"):
            errors.append(f"openapi.json: error schema must reject {label}")

    return errors


def error_code_and_reason(body: Any) -> tuple[str | None, str | None]:
    """Extract error code and conflict reason from an error envelope body."""
    if not isinstance(body, dict):
        return None, None
    error = body.get("error")
    if not isinstance(error, dict):
        return None, None
    code = error.get("code") if isinstance(error.get("code"), str) else None
    details = error.get("details")
    reason = None
    if isinstance(details, dict) and isinstance(details.get("reason"), str):
        reason = details["reason"]
    return code, reason


class Coverage:
    """Collect coverage indicators across all fixtures."""

    def __init__(self) -> None:
        self.error_codes: set[str] = set()
        self.conflict_reasons: set[str] = set()
        self.schemas: set[str] = set()
        self.reference_profile_seen = False
        self.manual_fields_seen = False
        self.min_two_recipients_seen = False
        self.opponent_hidden_seen = False
        self.host_observer_hidden_seen = False
        self.all_responded_hidden_seen = False
        self.unauthorized_reveal_seen = False
        self.nonrecipient_read_rejected_seen = False
        self.nonrecipient_response_rejected_seen = False
        self.host_recipient_response_seen = False
        self.host_nonrecipient_response_rejected_seen = False
        self.host_nonrecipient_reveal_seen = False
        self.idempotent_retry_seen = False
        self.response_locked_seen = False
        self.close_separate_from_reveal_seen = False
        self.late_retry_rejected_seen = False
        self.cancellation_without_disclosure_seen = False
        self.table_closure_cancels_request_seen = False
        self.consecutive_request_seen = False
        self.cross_request_isolation_seen = False
        self.reconnect_seen = False
        self.host_visible_seen = False
        self.structured_fields_seen = False
        self.host_visible_retrieval_seen = False
        self.nonhost_host_visible_hidden_seen = False
        self.table_renamed_seen = False
        self.table_listing_seen = False
        self.table_listing_empty_seen = False
        self.request_list_seen = False
        self.request_list_empty_seen = False
        self.profile_list_seen = False
        self.profile_detail_seen = False
        self.builtin_profile_seen = False
        self.participant_profile_retrieval_rejected_seen = False
        self.profile_not_found_seen = False
        self.profile_composition_seen = False


def validate_response_content(fields: list[dict[str, Any]], content: Any) -> list[str]:
    """Validate a submitted response object against the tracked request fields."""
    errors: list[str] = []
    if not isinstance(content, dict):
        return ["response content must be an object"]
    expected_keys = {field.get("key") for field in fields}
    actual_keys = set(content)
    if actual_keys != expected_keys:
        errors.append(
            f"response content keys {sorted(actual_keys)} do not match declared fields {sorted(str(k) for k in expected_keys)}"
        )
        return errors
    for field in fields:
        key = field.get("key")
        value = content.get(key)
        field_type = field.get("type")
        if field_type == "single_choice":
            options = {option.get("value") for option in field.get("options", [])}
            if not isinstance(value, str) or value not in options:
                errors.append(f"field {key!r} value {value!r} is not a declared single-choice option")
        elif field_type == "free_text":
            max_length = field.get("max_length")
            if not isinstance(value, str) or len(value) < 1 or (isinstance(max_length, int) and len(value) > max_length):
                errors.append(f"field {key!r} value is not a valid free-text string")
        else:
            errors.append(f"field {key!r} has unsupported field type {field_type!r}")
    return errors


def validate_scenario(
    path: Path,
    document: dict[str, Any],
    openapi: dict[str, Any],
    validator: SchemaValidator,
    coverage: Coverage,
) -> tuple[list[str], int]:
    """Validate one scenario fixture and its protocol invariants."""
    errors: list[str] = []
    label = path.name

    def fail(message: str) -> None:
        errors.append(f"{label}: {message}")

    if document.get("fixture_version") != 1:
        fail("fixture_version must be 1")
    if document.get("kind") != "scenario":
        fail("kind must be scenario")

    actors = document.get("actors")
    if not isinstance(actors, dict) or not actors:
        return errors + [f"{label}: actors object is required"], 0
    actor_ids: dict[str, str] = {}
    for actor_name, actor_data in actors.items():
        if not isinstance(actor_data, dict):
            fail(f"actor {actor_name!r} must be an object")
            continue
        participant_id = actor_data.get("participant_id")
        token = actor_data.get("token")
        if not isinstance(participant_id, str) or not participant_id:
            fail(f"actor {actor_name!r} missing participant_id")
            continue
        if not isinstance(token, str) or not token:
            fail(f"actor {actor_name!r} missing token")
            continue
        actor_ids[actor_name] = participant_id

    steps = document.get("steps")
    if not isinstance(steps, list) or not steps:
        return errors + [f"{label}: steps array is required"], 0

    components = openapi.get("components", {}).get("schemas", {})
    request_signatures: dict[tuple[str | None, str, str], list[Any]] = {}
    table_public_ids: dict[str, str] = {}
    table_members: dict[str, list[tuple[str, str]]] = {}
    table_hosts: dict[str, str] = {}
    closed_tables: set[str] = set()
    table_request_ids: dict[str, list[str]] = {}
    requests: dict[str, dict[str, Any]] = {}
    profiles: dict[str, dict[str, Any]] = {}

    def table_host(table_id: str) -> str | None:
        host = table_hosts.get(table_id)
        if host is not None:
            return host
        for pid, role in table_members.get(table_id, []):
            if role == "host":
                return pid
        return None

    def update_table_membership(value: Any) -> None:
        """Track current table membership and host identity from table views and lists."""
        if isinstance(value, dict):
            if (
                isinstance(value.get("table_id"), str)
                and isinstance(value.get("host_id"), str)
                and isinstance(value.get("public_id"), str)
                and isinstance(value.get("members"), list)
            ):
                table_id = value["table_id"]
                table_hosts[table_id] = value["host_id"]
                members: list[tuple[str, str]] = []
                for member in value["members"]:
                    if (
                        isinstance(member, dict)
                        and isinstance(member.get("participant_id"), str)
                        and isinstance(member.get("role"), str)
                    ):
                        members.append((member["participant_id"], member["role"]))
                table_members[table_id] = members
                if value.get("status") == "closed":
                    closed_tables.add(table_id)
            for item in value.values():
                update_table_membership(item)
        elif isinstance(value, list):
            for item in value:
                update_table_membership(item)

    def collect_table_public_ids(value: Any) -> None:
        """Track public_id stability for every table view observed in the fixture."""
        if isinstance(value, dict):
            table_id = value.get("table_id")
            public_id = value.get("public_id")
            if isinstance(table_id, str) and isinstance(public_id, str):
                previous_public_id = table_public_ids.setdefault(table_id, public_id)
                if previous_public_id != public_id:
                    fail(
                        f"table {table_id!r} public_id changed from "
                        f"{previous_public_id!r} to {public_id!r}"
                    )
            for item in value.values():
                collect_table_public_ids(item)
        elif isinstance(value, list):
            for item in value:
                collect_table_public_ids(item)

    def check_request_view(
        step_name: str,
        body: Any,
        actor_id: str | None,
        method: str,
        req_path: str,
    ) -> None:
        """Check recipient-specific RequestView semantics and visibility filtering."""
        if not isinstance(body, dict):
            return
        request_id = body.get("request_id")
        record = requests.get(request_id) if isinstance(request_id, str) else None
        if record is None:
            fail(f"{step_name}: RequestView for unknown tracked request {request_id!r}")
            return
        if actor_id is None:
            fail(f"{step_name}: RequestView response requires an actor")
            return
        forbidden = set(body) & FORBIDDEN_DISCRIMINATORS
        if forbidden:
            fail(f"{step_name}: RequestView must not contain forbidden discriminator fields {sorted(forbidden)}")
        if body.get("table_id") != record["table_id"]:
            fail(f"{step_name}: RequestView table_id does not match tracked request")
        if body.get("recipients") != record["recipients"]:
            fail(
                f"{step_name}: RequestView recipients {body.get('recipients')!r} "
                f"do not match created recipients {record['recipients']!r}"
            )
        if body.get("fields") != record["fields"]:
            fail(f"{step_name}: RequestView fields do not match the created request fields")
        if body.get("response_visibility") != record["visibility"]:
            fail(f"{step_name}: RequestView response_visibility does not match the created request")
        if body.get("status") != record["status"]:
            fail(
                f"{step_name}: RequestView status {body.get('status')!r} does not match "
                f"tracked request status {record['status']!r}"
            )
        if "result" in body or "winner" in body or "outcome" in body:
            fail(f"{step_name}: RequestView must not contain a computed winner or outcome")

        recipients = record["recipients"]
        submitted = record["submitted"]
        visibility = record["visibility"]
        status = record["status"]
        viewer_is_host = actor_id == record.get("host_id")
        you = body.get("you")
        if not isinstance(you, dict):
            fail(f"{step_name}: RequestView missing you object")
            return
        if you.get("participant_id") != actor_id:
            fail(f"{step_name}: you.participant_id does not match actor")
        expected_is_recipient = actor_id in recipients
        expected_responded = actor_id in submitted
        if you.get("is_recipient") != expected_is_recipient:
            fail(f"{step_name}: you.is_recipient must be {expected_is_recipient}")
        if you.get("responded") != expected_responded:
            fail(f"{step_name}: you.responded must be {expected_responded}")

        responses = body.get("responses")
        if not isinstance(responses, list) or len(responses) != len(recipients):
            fail(f"{step_name}: responses must align with recipients")
            return

        for index, pid in enumerate(recipients):
            entry = responses[index]
            if not isinstance(entry, dict):
                fail(f"{step_name}: response entry {index} must be an object")
                continue
            if entry.get("participant_id") != pid:
                fail(f"{step_name}: response entry {index} participant_id must be {pid!r}")
            responded = pid in submitted
            if entry.get("responded") is not responded:
                fail(f"{step_name}: response entry {pid!r} responded must be {responded}")
            if not responded:
                expected_content = None
            elif visibility == "hidden_until_reveal":
                if status == "revealed":
                    expected_content = submitted[pid]
                else:
                    expected_content = submitted[pid] if pid == actor_id else None
            elif visibility == "host_visible":
                if status == "revealed":
                    expected_content = submitted[pid]
                else:
                    expected_content = submitted[pid] if (viewer_is_host or pid == actor_id) else None
            else:
                fail(f"{step_name}: unsupported visibility {visibility!r}")
                continue
            actual_content = entry.get("content")
            if actual_content != expected_content:
                fail(
                    f"{step_name}: response content visibility mismatch for {pid!r}: "
                    f"expected {expected_content!r}, got {actual_content!r}"
                )

            if visibility == "hidden_until_reveal" and status in {"open", "closed"}:
                if pid != actor_id and responded and actual_content is not None:
                    fail(f"{step_name}: hidden response for {pid!r} leaked to {actor_id}")
                if pid != actor_id and responded and actual_content is None:
                    coverage.opponent_hidden_seen = True
                    if viewer_is_host and not expected_is_recipient:
                        coverage.host_observer_hidden_seen = True
            if visibility == "host_visible" and status != "revealed":
                if viewer_is_host and pid != actor_id and responded and actual_content is not None:
                    coverage.host_visible_seen = True
                    coverage.host_visible_retrieval_seen = True
                if not viewer_is_host and pid != actor_id and responded and actual_content is None:
                    coverage.nonhost_host_visible_hidden_seen = True

        if visibility == "hidden_until_reveal" and status == "open":
            if len(recipients) >= 2 and all(pid in submitted for pid in recipients):
                if any(entry.get("content") is None for entry in responses if entry.get("participant_id") != actor_id):
                    coverage.all_responded_hidden_seen = True

        if (
            visibility == "hidden_until_reveal"
            and actor_id not in recipients
            and viewer_is_host
            and status in {"open", "closed"}
            and any(pid in submitted for pid in recipients)
            and all(entry.get("content") is None for entry in responses)
        ):
            coverage.host_observer_hidden_seen = True

        if body.get("response_visibility") == "host_visible":
            coverage.host_visible_seen = True

        if record["table_id"] in table_request_ids and len(table_request_ids[record["table_id"]]) >= 2:
            if any(entry.get("content") is not None for entry in responses if isinstance(entry, dict)):
                coverage.cross_request_isolation_seen = True

        if method == "GET":
            signature = (actor_id, method, req_path)
            previous = request_signatures.setdefault(signature, [])
            for previous_body in previous:
                if previous_body == body:
                    coverage.reconnect_seen = True
            previous.append(copy.deepcopy(body))

    for index, step in enumerate(steps):
        step_name = f"step {index + 1}"
        if not isinstance(step, dict):
            fail(f"{step_name} must be an object")
            continue
        name = step.get("name")
        if not isinstance(name, str) or not name:
            fail(f"{step_name} missing name")
        else:
            step_name = f"{step_name} ({name})"

        actor = step.get("actor")
        if actor is not None and actor not in actor_ids:
            fail(f"{step_name}: unknown actor {actor!r}")
        actor_id = actor_ids.get(actor) if isinstance(actor, str) else None

        request = step.get("request")
        expect = step.get("expect")
        if not isinstance(request, dict) or not isinstance(expect, dict):
            fail(f"{step_name}: request and expect objects are required")
            continue
        method = request.get("method")
        req_path = request.get("path")
        if not isinstance(method, str) or method.upper() not in {"GET", "POST", "DELETE"}:
            fail(f"{step_name}: unsupported method {method!r}")
            continue
        method = method.upper()
        if not isinstance(req_path, str) or not req_path.startswith("/v3/"):
            fail(f"{step_name}: path must start with /v3/")
            continue
        path_parts = req_path.strip("/").split("/")

        if "body_schema" in request:
            schema_name = request["body_schema"]
            if schema_name not in components:
                fail(f"{step_name}: unknown request schema {schema_name!r}")
            else:
                coverage.schemas.add(schema_name)
                errors.extend(
                    f"{label}: {step_name}: request: {item}"
                    for item in validator.validate(
                        request.get("body"), components[schema_name], "$request"
                    )
                )
        elif "body" in request and not isinstance(request["body"], dict):
            fail(f"{step_name}: request body must be a JSON object")

        status = expect.get("status")
        if not isinstance(status, int) or not 100 <= status <= 599:
            fail(f"{step_name}: expect.status must be an HTTP status integer")
            continue

        response_body = expect.get("body")
        if "schema" in expect:
            schema_name = expect["schema"]
            if schema_name not in components:
                fail(f"{step_name}: unknown response schema {schema_name!r}")
                continue
            coverage.schemas.add(schema_name)
            if "body" not in expect:
                fail(f"{step_name}: expect.body is required with expect.schema")
                continue
            errors.extend(
                f"{label}: {step_name}: response: {item}"
                for item in validator.validate(
                    response_body, components[schema_name], "$response"
                )
            )
            if status >= 400:
                if schema_name != "ErrorEnvelope":
                    fail(f"{step_name}: error response must use ErrorEnvelope")
                code, reason = error_code_and_reason(response_body)
                if code:
                    coverage.error_codes.add(code)
                if reason:
                    coverage.conflict_reasons.add(reason)
        elif "body" in expect:
            fail(f"{step_name}: expect.body requires expect.schema")

        collect_table_public_ids(response_body)
        update_table_membership(response_body)

        if (
            method == "DELETE"
            and len(path_parts) == 5
            and path_parts[1] == "tables"
            and path_parts[3] == "members"
            and status == 204
        ):
            table_id = path_parts[2]
            target_id = path_parts[4]
            if table_id in table_members:
                table_members[table_id] = [
                    member for member in table_members[table_id] if member[0] != target_id
                ]

        # Table rename and listing coverage.
        if method == "POST" and req_path.endswith("/rename") and status == 200:
            coverage.table_renamed_seen = True
            request_body = request.get("body")
            if isinstance(request_body, dict) and isinstance(response_body, dict):
                if response_body.get("name") != request_body.get("name"):
                    fail(f"{step_name}: rename response name must match the requested name")

        if method == "GET" and req_path == "/v3/tables" and status == 200:
            coverage.table_listing_seen = True
            if isinstance(response_body, dict) and response_body.get("tables") == []:
                coverage.table_listing_empty_seen = True

        # Request creation.
        if (
            method == "POST"
            and len(path_parts) == 4
            and path_parts[1] == "tables"
            and path_parts[3] == "requests"
            and status == 201
        ):
            table_id = path_parts[2]
            request_body = request.get("body")
            if not isinstance(response_body, dict):
                fail(f"{step_name}: successful request creation must return RequestView")
                continue
            request_id = response_body.get("request_id")
            if not isinstance(request_id, str) or not request_id:
                fail(f"{step_name}: created request must have request_id")
                continue
            if request_id in requests:
                fail(f"{step_name}: duplicate request_id {request_id!r}")
                continue
            if not isinstance(request_body, dict):
                fail(f"{step_name}: successful request creation requires request body")
                continue
            recipients = request_body.get("recipients")
            fields = request_body.get("fields")
            visibility = request_body.get("response_visibility")
            if not isinstance(recipients, list) or not recipients:
                fail(f"{step_name}: recipients must be a non-empty array")
                continue
            if len(set(recipients)) != len(recipients):
                fail(f"{step_name}: recipients must be unique")
                continue
            if not isinstance(fields, list) or not fields:
                fail(f"{step_name}: fields must be a non-empty array")
                continue
            keys = [field.get("key") for field in fields if isinstance(field, dict)]
            if len(set(keys)) != len(fields):
                fail(f"{step_name}: field keys must be unique")
            if visibility not in {"hidden_until_reveal", "host_visible"}:
                fail(f"{step_name}: unsupported response visibility {visibility!r}")
            members = table_members.get(table_id)
            if members is None:
                fail(f"{step_name}: request creation requires tracked table membership for {table_id!r}")
            else:
                member_ids = [pid for pid, _ in members]
                if any(pid not in member_ids for pid in recipients):
                    fail(f"{step_name}: recipients must be current table members")
                expected_order = [pid for pid in member_ids if pid in recipients]
                if response_body.get("recipients") != expected_order:
                    fail(
                        f"{step_name}: recipients must be returned in table membership order; "
                        f"expected {expected_order}, got {response_body.get('recipients')}"
                    )
            host_id = table_host(table_id)
            record = {
                "table_id": table_id,
                "title": request_body.get("title"),
                "recipients": list(recipients),
                "fields": copy.deepcopy(fields),
                "visibility": visibility,
                "status": "open",
                "submitted": {},
                "host_id": host_id,
                "closed_before_reveal": False,
            }
            if response_body.get("status") != "open":
                fail(f"{step_name}: successful request creation must return open status")
            requests[request_id] = record
            if table_id in table_request_ids:
                coverage.consecutive_request_seen = True
            else:
                table_request_ids[table_id] = []
            table_request_ids[table_id].append(request_id)

            field_types = {field.get("type") for field in fields if isinstance(field, dict)}
            if field_types >= {"single_choice", "free_text"}:
                coverage.manual_fields_seen = True
            if len(fields) >= 3 and field_types >= {"single_choice", "free_text"}:
                coverage.structured_fields_seen = True
            if len(recipients) >= 2:
                coverage.min_two_recipients_seen = True

            forbidden_body_keys = set(request_body) & FORBIDDEN_DISCRIMINATORS
            if forbidden_body_keys:
                fail(
                    f"{step_name}: generic request body must not declare profile/game discriminators {sorted(forbidden_body_keys)}"
                )

            for profile_id, profile in profiles.items():
                template = profile.get("request_template")
                if not isinstance(template, dict):
                    continue
                if (
                    request_body.get("title") == template.get("title")
                    and request_body.get("content") == template.get("content")
                    and request_body.get("fields") == template.get("fields")
                    and request_body.get("response_visibility") == template.get("response_visibility")
                ):
                    coverage.profile_composition_seen = True
                    if profile_id == "rock_paper_scissors":
                        coverage.reference_profile_seen = True

            for field in fields:
                if not isinstance(field, dict) or field.get("type") != "single_choice":
                    continue
                option_values = {
                    option.get("value")
                    for option in field.get("options", [])
                    if isinstance(option, dict)
                }
                if option_values == {"rock", "paper", "scissors"} and visibility == "hidden_until_reveal" and len(recipients) >= 2:
                    coverage.reference_profile_seen = True

        # Response submission and request control operations.
        if len(path_parts) == 6 and path_parts[1] == "tables" and path_parts[3] == "requests":
            table_id = path_parts[2]
            request_id = path_parts[4]
            action = path_parts[5]
            record = requests.get(request_id)

            if action == "responses" and status == 200:
                if record is None:
                    fail(f"{step_name}: response submission for unknown tracked request {request_id!r}")
                else:
                    if actor_id not in record["recipients"]:
                        fail(f"{step_name}: non-recipient submitted a successful response")
                    if record["status"] != "open":
                        fail(
                            f"{step_name}: response submission succeeded while request status is {record['status']!r}"
                        )
                    payload = request.get("body")
                    content = payload.get("content") if isinstance(payload, dict) else None
                    content_errors = validate_response_content(record["fields"], content)
                    if content_errors:
                        fail(f"{step_name}: accepted response violates field constraints: {content_errors[0]}")
                    assert actor_id is not None
                    if actor_id in record["submitted"]:
                        if record["submitted"][actor_id] == content:
                            coverage.idempotent_retry_seen = True
                        else:
                            fail(f"{step_name}: different response content was accepted for an already responded recipient")
                    else:
                        record["submitted"][actor_id] = copy.deepcopy(content)
                        if actor_id == record.get("host_id"):
                            coverage.host_recipient_response_seen = True

            elif action == "responses" and status == 403:
                code, _ = error_code_and_reason(response_body)
                if code == "not_a_recipient":
                    coverage.nonrecipient_response_rejected_seen = True
                    if record is not None and actor_id == record.get("host_id") and actor_id not in record["recipients"]:
                        coverage.host_nonrecipient_response_rejected_seen = True

            elif action == "responses" and status == 409:
                code, reason = error_code_and_reason(response_body)
                if code == "conflict" and reason == "response_locked":
                    coverage.response_locked_seen = True
                if code == "conflict" and reason == "request_state_invalid" and record is not None:
                    if record["status"] in {"closed", "revealed", "cancelled"}:
                        coverage.late_retry_rejected_seen = True

            elif action in {"close", "reveal", "cancel"} and status == 200:
                if record is None:
                    fail(f"{step_name}: control operation for unknown tracked request {request_id!r}")
                else:
                    if actor_id is None or actor_id != record.get("host_id"):
                        fail(f"{step_name}: non-host performed successful request control operation")
                    previous_status = record["status"]
                    if action == "close":
                        if previous_status not in {"open", "closed"}:
                            fail(f"{step_name}: close succeeded for request status {previous_status!r}")
                        if previous_status == "open":
                            record["closed_before_reveal"] = True
                        record["status"] = "closed"
                    elif action == "reveal":
                        if previous_status not in {"open", "closed", "revealed"}:
                            fail(f"{step_name}: reveal succeeded for request status {previous_status!r}")
                        if previous_status in {"open", "closed"} and record["closed_before_reveal"]:
                            coverage.close_separate_from_reveal_seen = True
                        record["status"] = "revealed"
                        if actor_id not in record["recipients"]:
                            coverage.host_nonrecipient_reveal_seen = True
                    elif action == "cancel":
                        if previous_status not in {"open", "closed", "cancelled"}:
                            fail(f"{step_name}: cancel succeeded for request status {previous_status!r}")
                        if previous_status in {"open", "closed"}:
                            if record["visibility"] == "hidden_until_reveal" and record["submitted"]:
                                coverage.cancellation_without_disclosure_seen = True
                        record["status"] = "cancelled"
                    if isinstance(response_body, dict) and response_body.get("status") != record["status"]:
                        fail(
                            f"{step_name}: {action} response status {response_body.get('status')!r} "
                            f"does not match expected {record['status']!r}"
                        )

            elif action == "reveal" and status == 403:
                code, _ = error_code_and_reason(response_body)
                if code == "not_host":
                    coverage.unauthorized_reveal_seen = True

        # GET single request.
        if (
            method == "GET"
            and len(path_parts) == 5
            and path_parts[1] == "tables"
            and path_parts[3] == "requests"
            and status == 200
        ):
            pass  # semantic check below via schema RequestView

        if (
            method == "GET"
            and len(path_parts) == 5
            and path_parts[1] == "tables"
            and path_parts[3] == "requests"
            and status == 403
        ):
            code, _ = error_code_and_reason(response_body)
            if code == "not_a_recipient":
                coverage.nonrecipient_read_rejected_seen = True

        # GET request list.
        if (
            method == "GET"
            and len(path_parts) == 4
            and path_parts[1] == "tables"
            and path_parts[3] == "requests"
            and status == 200
        ):
            coverage.request_list_seen = True
            table_id = path_parts[2]
            if isinstance(response_body, dict) and response_body.get("requests") == []:
                coverage.request_list_empty_seen = True
            if isinstance(response_body, dict) and isinstance(response_body.get("requests"), list):
                host_id = table_host(table_id)
                expected_ids = [
                    rid
                    for rid in table_request_ids.get(table_id, [])
                    if actor_id == host_id or actor_id in requests[rid]["recipients"]
                ]
                actual_ids = [
                    summary.get("request_id")
                    for summary in response_body["requests"]
                    if isinstance(summary, dict)
                ]
                if actual_ids != expected_ids:
                    fail(
                        f"{step_name}: request list ids {actual_ids!r} do not match "
                        f"readable requests {expected_ids!r}"
                    )
                for summary in response_body["requests"]:
                    if not isinstance(summary, dict):
                        continue
                    rid = summary.get("request_id")
                    rec = requests.get(rid)
                    if rec is None:
                        continue
                    if summary.get("status") != rec["status"]:
                        fail(f"{step_name}: request summary status mismatch for {rid!r}")
                    if summary.get("response_visibility") != rec["visibility"]:
                        fail(f"{step_name}: request summary visibility mismatch for {rid!r}")
                    if summary.get("title") != rec["title"]:
                        fail(f"{step_name}: request summary title mismatch for {rid!r}")
                    if summary.get("recipient_ids") != rec["recipients"]:
                        fail(f"{step_name}: request summary recipient_ids mismatch for {rid!r}")

        # Host-side profile retrieval boundary.
        if (
            method == "GET"
            and len(path_parts) in {4, 5}
            and path_parts[1] == "tables"
            and path_parts[3] == "profiles"
        ):
            table_id = path_parts[2]
            host_id = table_host(table_id)
            if status == 200:
                if actor_id != host_id:
                    fail(f"{step_name}: non-host retrieved a host-side profile")
                if len(path_parts) == 4:
                    coverage.profile_list_seen = True
                else:
                    coverage.profile_detail_seen = True
                    profile_id = path_parts[4]
                    if isinstance(response_body, dict) and response_body.get("profile_id") == profile_id:
                        profiles[profile_id] = copy.deepcopy(response_body)
                        template = response_body.get("request_template", {})
                        fields = template.get("fields", []) if isinstance(template, dict) else []
                        option_values: set[str] = set()
                        for field in fields:
                            if isinstance(field, dict) and field.get("type") == "single_choice":
                                for option in field.get("options", []):
                                    if isinstance(option, dict) and isinstance(option.get("value"), str):
                                        option_values.add(option["value"])
                        if (
                            profile_id == "rock_paper_scissors"
                            and response_body.get("builtin") is True
                            and response_body.get("host_participation") in {"optional", "required", "prohibited"}
                            and isinstance(response_body.get("minimum_recipients"), int)
                            and response_body.get("minimum_recipients") >= 2
                            and option_values == {"rock", "paper", "scissors"}
                            and isinstance(template, dict)
                            and template.get("response_visibility") == "hidden_until_reveal"
                        ):
                            coverage.builtin_profile_seen = True
                    else:
                        fail(f"{step_name}: profile detail response profile_id must match path")
            elif status == 403:
                code, _ = error_code_and_reason(response_body)
                if code == "not_host":
                    coverage.participant_profile_retrieval_rejected_seen = True
            elif status == 404 and len(path_parts) == 5:
                coverage.profile_not_found_seen = True

        # Table close cancels open/closed requests without disclosure.
        if (
            method == "POST"
            and len(path_parts) == 4
            and path_parts[1] == "tables"
            and path_parts[3] == "close"
            and status == 200
        ):
            table_id = path_parts[2]
            for rid in table_request_ids.get(table_id, []):
                rec = requests[rid]
                if rec["status"] in {"open", "closed"}:
                    rec["status"] = "cancelled"
                    coverage.table_closure_cancels_request_seen = True

        # Semantic RequestView check for any successful RequestView response.
        if expect.get("schema") == "RequestView" and status == 200 or (
            expect.get("schema") == "RequestView" and status == 201
        ):
            check_request_view(step_name, response_body, actor_id, method, req_path)

    return errors, len(steps)


def main() -> int:
    """Run all validations and report a concise summary."""
    errors: list[str] = []
    for stale in STALE_LIFECYCLE_FIXTURES:
        if stale.exists():
            errors.append(f"fixtures: stale v2 fixture must be removed: {stale.name}")
    fixtures: list[tuple[Path, dict[str, Any]]] = []
    try:
        openapi = load_json(OPENAPI_PATH)
        for fixture_path in FIXTURE_PATHS:
            fixtures.append((fixture_path, load_json(fixture_path)))
    except RuntimeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    openapi_errors, stats = validate_openapi(openapi)
    errors.extend(openapi_errors)
    validator = SchemaValidator(openapi)
    errors.extend(validate_architecture(openapi, validator))
    errors.extend(validate_compatibility(openapi, validator))
    coverage = Coverage()

    total_steps = 0
    for fixture_path, document in fixtures:
        scenario_errors, scenario_steps = validate_scenario(
            fixture_path, document, openapi, validator, coverage
        )
        errors.extend(scenario_errors)
        total_steps += scenario_steps

    components = openapi.get("components", {}).get("schemas", {})
    expected_codes = set(known_values(components.get("ErrorCode", {})))
    expected_reasons = set(known_values(components.get("ConflictReason", {})))
    for code in sorted(expected_codes - coverage.error_codes):
        errors.append(f"fixtures: missing error code coverage for {code!r}")
    for reason in sorted(expected_reasons - coverage.conflict_reasons):
        errors.append(f"fixtures: missing conflict reason coverage for {reason!r}")

    required_coverage = {
        "reference_profile_seen": "rock-paper-scissors reference profile over generic requests check",
        "manual_fields_seen": "manual single-choice and free-text fields check",
        "min_two_recipients_seen": "at least two explicit recipients check",
        "opponent_hidden_seen": "hidden response check for another recipient",
        "host_observer_hidden_seen": "hidden response check for a non-recipient host",
        "all_responded_hidden_seen": "all responses submitted hidden without reveal check",
        "unauthorized_reveal_seen": "unauthorized reveal rejection check",
        "nonrecipient_read_rejected_seen": "non-recipient request read rejection check",
        "nonrecipient_response_rejected_seen": "non-recipient response rejection check",
        "host_recipient_response_seen": "host-as-recipient response submission check",
        "host_nonrecipient_response_rejected_seen": "host-as-non-recipient response rejection check",
        "host_nonrecipient_reveal_seen": "host-as-non-recipient reveal check",
        "idempotent_retry_seen": "idempotent response retry check",
        "response_locked_seen": "locked response conflict check",
        "close_separate_from_reveal_seen": "collection closure separate from reveal check",
        "late_retry_rejected_seen": "late retry after closure, reveal or cancellation rejection check",
        "cancellation_without_disclosure_seen": "cancellation without disclosure check",
        "table_closure_cancels_request_seen": "table closure cancelling open request check",
        "consecutive_request_seen": "consecutive request at one table check",
        "cross_request_isolation_seen": "no cross-request leakage check",
        "reconnect_seen": "reconnect state-fetch check",
        "host_visible_seen": "host_visible response visibility mode check",
        "structured_fields_seen": "structured named typed fields check",
        "host_visible_retrieval_seen": "host retrieval of host_visible responses check",
        "nonhost_host_visible_hidden_seen": "non-host recipient privacy in host_visible mode check",
        "table_renamed_seen": "successful table rename check",
        "table_listing_seen": "authenticated table listing check",
        "table_listing_empty_seen": "empty table listing check",
        "request_list_seen": "request listing check",
        "request_list_empty_seen": "empty request listing for non-recipient member check",
        "profile_list_seen": "host-side profile listing check",
        "profile_detail_seen": "host-side profile detail retrieval check",
        "builtin_profile_seen": "built-in RPS declarative profile check",
        "participant_profile_retrieval_rejected_seen": "participant profile retrieval rejection check",
        "profile_not_found_seen": "unknown profile rejection check",
        "profile_composition_seen": "generic request composition from retrieved profile template check",
    }
    for attribute, description in required_coverage.items():
        if not getattr(coverage, attribute):
            errors.append(f"fixtures: missing {description}")

    if errors:
        for item in errors:
            print(f"ERROR: {item}", file=sys.stderr)
        print(f"FAILED: {len(errors)} validation error(s)", file=sys.stderr)
        return 1

    print(
        "OK: "
        f"{stats['operations']} operations, {stats['schemas']} schemas, "
        f"{total_steps} scenario steps"
    )
    print(
        "OK: contract layers are separated, unknown error values are accepted, and coverage includes "
        "generic request/response visibility, explicit recipients, host-side profile retrieval isolation, "
        "host participation cases, idempotent retry, locked responses, stale late retry rejection, distinct "
        "close/reveal/cancel semantics, atomic reveal, cancellation without disclosure, consecutive requests, "
        "no cross-request leakage, structured named fields, table closure, reconnect and error coverage"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
