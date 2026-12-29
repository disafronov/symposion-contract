#!/usr/bin/env python3
"""Validate the Symposion v2 wire contract and its executable fixtures.

The validator uses only the Python standard library. It validates fixture
payloads against the schemas in protocol/openapi.json, checks OpenAPI
references and endpoint coverage, verifies structural separation of table,
generic game-session and rock-paper-scissors schemas, checks compatibility with
unknown error values, and enforces protocol invariants such as automatic
enrollment of all ordinary table members, organizer participation cases,
membership lifecycle during active games, hidden-choice visibility before
explicit reveal, organizer-only atomic reveal, organizer table authority while
observing, table naming, rename validation, table listing, public identifier
stability, three or more players, reconnect, repeat play and error coverage.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
OPENAPI_PATH = ROOT / "protocol" / "openapi.json"
LIFECYCLE_PATH = ROOT / "fixtures" / "rps_lifecycle.json"
MEMBERSHIP_PATH = ROOT / "fixtures" / "membership_and_errors.json"
AUTHORITY_PATH = ROOT / "fixtures" / "rps_organizer_authority.json"
NAMING_PATH = ROOT / "fixtures" / "table_naming.json"
LISTING_PATH = ROOT / "fixtures" / "table_listing.json"

EXPECTED_OPERATIONS = {
    ("/v2/protocol", "get"),
    ("/v2/tables", "get"),
    ("/v2/tables", "post"),
    ("/v2/tables/{table_id}", "get"),
    ("/v2/tables/{table_id}/rename", "post"),
    ("/v2/tables/{table_id}/invitations", "post"),
    ("/v2/tables/{table_id}/invitations", "get"),
    ("/v2/tables/{table_id}/invitations/{invitation_id}", "delete"),
    ("/v2/invitations/accept", "post"),
    ("/v2/tables/{table_id}/members/{participant_id}", "delete"),
    ("/v2/tables/{table_id}/close", "post"),
    ("/v2/tables/{table_id}/games", "get"),
    ("/v2/tables/{table_id}/games", "post"),
    ("/v2/tables/{table_id}/games/{game_id}", "get"),
    ("/v2/tables/{table_id}/games/{game_id}/actions", "post"),
    ("/v2/tables/{table_id}/games/{game_id}/reveal", "post"),
    ("/v2/tables/{table_id}/games/{game_id}/cancel", "post"),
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
    "additionalProperties",
} | ANNOTATION_KEYWORDS
# Game-type-specific fields that must not be mandatory in generic session/player schemas.
RPS_SPECIFIC_FIELDS = {"choice", "submitted", "revealed"}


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

        if isinstance(instance, dict):
            for required_key in schema.get("required", []):
                if required_key not in instance:
                    errors.append(f"{path}: missing required property {required_key!r}")
            properties = schema.get("properties", {})
            for key, value in instance.items():
                if key in properties:
                    errors.extend(
                        self.validate(value, properties[key], f"{path}.{key}")
                    )
                else:
                    additional = schema.get("additionalProperties", True)
                    if additional is False:
                        errors.append(f"{path}: unexpected property {key!r}")
                    elif isinstance(additional, dict):
                        errors.extend(
                            self.validate(value, additional, f"{path}.{key}")
                        )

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
        if not path.startswith("/v2/"):
            errors.append(f"openapi.json: path {path!r} must be under /v2/")
        if "/players" in path or path.endswith("/start"):
            errors.append(f"openapi.json: path {path!r} must not define manual join or separate start operations")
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
    """Verify table, generic session and RPS-specific contract boundaries structurally."""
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
    generic_session_schemas = [
        "GameType",
        "OrganizerParticipation",
        "GameTypeInfo",
        "GameStatus",
        "GameRole",
        "YouView",
        "PlayerView",
        "GameSessionView",
        "GenericGameView",
        "GameSummary",
        "GameList",
        "StartGameRequest",
    ]
    game_specific_schemas = [
        "RpsChoice",
        "NullableRpsChoice",
        "RpsPlayerView",
        "RpsGameView",
        "RpsActionRequest",
    ]

    generic_names = table_schemas + generic_session_schemas
    for name in generic_names:
        schema = require(name)
        if schema is None:
            continue
        refs = collect_refs(schema)
        if any("/Rps" in ref for ref in refs):
            errors.append(f"openapi.json: generic schema {name!r} must not reference game-specific schema")
        if name in table_schemas and any("/Game" in ref or "/Rps" in ref for ref in refs):
            errors.append(f"openapi.json: table schema {name!r} must not reference game-session or game-specific schemas")
        leaked = collect_declared_properties(schema) & RPS_SPECIFIC_FIELDS
        if leaked:
            errors.append(
                f"openapi.json: generic schema {name!r} declares game-specific fields {sorted(leaked)}"
            )

    status_schema = require("GameStatus")
    if status_schema is not None:
        status_values = set(status_schema.get("enum", []))
        expected_statuses = {"active", "completed", "cancelled"}
        if "revealed" in status_values:
            errors.append("openapi.json: generic GameStatus must not contain RPS-specific revealed status")
        if "open" in status_values:
            errors.append("openapi.json: generic GameStatus must not define an open pre-start status")
        if status_values != expected_statuses:
            errors.append(
                f"openapi.json: generic GameStatus must define {sorted(expected_statuses)}, got {sorted(status_values)}"
            )

    participation_schema = require("OrganizerParticipation")
    if participation_schema is not None:
        participation_values = set(participation_schema.get("enum", []))
        expected_participation = {"optional", "required", "prohibited"}
        if participation_values != expected_participation:
            errors.append(
                "openapi.json: OrganizerParticipation must define "
                f"{sorted(expected_participation)}, got {sorted(participation_values)}"
            )

    game_type_info = require("GameTypeInfo")
    if game_type_info is not None:
        if set(game_type_info.get("required", [])) != {"game_type", "organizer_participation"}:
            errors.append("openapi.json: GameTypeInfo must require game_type and organizer_participation")
        info_refs = set(collect_refs(game_type_info))
        if "#/components/schemas/GameType" not in info_refs:
            errors.append("openapi.json: GameTypeInfo must reference GameType")
        if "#/components/schemas/OrganizerParticipation" not in info_refs:
            errors.append("openapi.json: GameTypeInfo must reference OrganizerParticipation")

    protocol_info = require("ProtocolInfo")
    if protocol_info is not None:
        game_types_property = protocol_info.get("properties", {}).get("game_types", {})
        if game_types_property.get("items", {}).get("$ref") != "#/components/schemas/GameTypeInfo":
            errors.append("openapi.json: ProtocolInfo game_types must list GameTypeInfo entries")
        if protocol_info.get("properties", {}).get("wire_version", {}).get("const") != 2:
            errors.append("openapi.json: ProtocolInfo wire_version must be 2")

    start_request = require("StartGameRequest")
    if start_request is not None:
        if set(start_request.get("required", [])) != {"game_type", "organizer_participates"}:
            errors.append("openapi.json: StartGameRequest must require game_type and organizer_participates")
        properties = start_request.get("properties", {})
        if properties.get("organizer_participates", {}).get("type") != "boolean":
            errors.append("openapi.json: StartGameRequest organizer_participates must be a boolean")
        if properties.get("game_type", {}).get("$ref") != "#/components/schemas/GameType":
            errors.append("openapi.json: StartGameRequest must reference GameType")

    player_schema = require("PlayerView")
    if player_schema is not None:
        if set(player_schema.get("properties", {})) != {"participant_id"}:
            errors.append("openapi.json: generic PlayerView must only define participant_id")
        if player_schema.get("required") != ["participant_id"]:
            errors.append("openapi.json: generic PlayerView must require only participant_id")

    # Table operations must not depend on game-specific response schemas.
    paths = document.get("paths", {})
    table_operation_paths = [
        ("/v2/tables", "get"),
        ("/v2/tables", "post"),
        ("/v2/tables/{table_id}", "get"),
        ("/v2/tables/{table_id}/rename", "post"),
        ("/v2/tables/{table_id}/invitations", "post"),
        ("/v2/tables/{table_id}/invitations", "get"),
        ("/v2/tables/{table_id}/invitations/{invitation_id}", "delete"),
        ("/v2/invitations/accept", "post"),
        ("/v2/tables/{table_id}/members/{participant_id}", "delete"),
        ("/v2/tables/{table_id}/close", "post"),
    ]
    for path, method in table_operation_paths:
        operation = paths.get(path, {}).get(method)
        if not isinstance(operation, dict):
            continue
        refs = collect_refs(operation)
        if any("/Game" in ref or "/Rps" in ref for ref in refs):
            errors.append(f"openapi.json: table operation {method.upper()} {path} must not reference game schemas")

    game_view = require("GameView")
    if game_view is not None:
        discriminator = game_view.get("discriminator", {})
        if not isinstance(discriminator, dict):
            discriminator = {}
        mapping = discriminator.get("mapping", {})
        if not isinstance(mapping, dict):
            mapping = {}
        if discriminator.get("propertyName") != "game_type":
            errors.append("openapi.json: GameView discriminator must use propertyName game_type")
        if mapping.get("rock_paper_scissors") != "#/components/schemas/RpsGameView":
            errors.append("openapi.json: GameView discriminator must map rock_paper_scissors to RpsGameView")
        one_of_refs = {
            branch.get("$ref")
            for branch in game_view.get("oneOf", [])
            if isinstance(branch, dict)
        }
        if "#/components/schemas/RpsGameView" not in one_of_refs:
            errors.append("openapi.json: GameView oneOf must include RpsGameView")
        if "#/components/schemas/GenericGameView" not in one_of_refs:
            errors.append("openapi.json: GameView oneOf must include generic fallback view")

    rps_view = require("RpsGameView")
    if rps_view is not None:
        refs = collect_refs(rps_view)
        if "#/components/schemas/GameSessionView" not in refs:
            errors.append("openapi.json: RpsGameView must extend GameSessionView")
        if "#/components/schemas/RpsPlayerView" not in refs:
            errors.append("openapi.json: RpsGameView must reference RpsPlayerView")

    rps_player = require("RpsPlayerView")
    if rps_player is not None:
        refs = collect_refs(rps_player)
        if "#/components/schemas/PlayerView" not in refs:
            errors.append("openapi.json: RpsPlayerView must extend generic PlayerView")
        if not (collect_declared_properties(rps_player) >= {"submitted", "choice"}):
            errors.append("openapi.json: RpsPlayerView must declare submitted and choice")

    rps_action = require("RpsActionRequest")
    if rps_action is not None:
        properties = rps_action.get("properties", {})
        if not isinstance(properties, dict) or properties.get("game_type", {}).get("const") != "rock_paper_scissors":
            errors.append("openapi.json: RpsActionRequest must use game_type const discriminator")
        if set(rps_action.get("required", [])) != {"game_type", "action", "choice"}:
            errors.append("openapi.json: RpsActionRequest must require game_type, action and choice")

    action_request = require("GameActionRequest")
    if action_request is not None:
        mapping = action_request.get("discriminator", {}).get("mapping", {})
        if mapping.get("rock_paper_scissors") != "#/components/schemas/RpsActionRequest":
            errors.append("openapi.json: GameActionRequest discriminator must map rock_paper_scissors")

    reveal_operation = paths.get("/v2/tables/{table_id}/games/{game_id}/reveal", {}).get("post")
    if isinstance(reveal_operation, dict):
        if "rps" not in reveal_operation.get("tags", []):
            errors.append("openapi.json: reveal operation must be tagged as RPS-specific")
        if "#/components/schemas/RpsGameView" not in collect_refs(reveal_operation):
            errors.append("openapi.json: reveal operation must respond with RpsGameView")
    actions_operation = paths.get("/v2/tables/{table_id}/games/{game_id}/actions", {}).get("post")
    if isinstance(actions_operation, dict):
        if "#/components/schemas/GameActionRequest" not in collect_refs(actions_operation):
            errors.append("openapi.json: actions operation must use discriminated GameActionRequest")
    start_operation = paths.get("/v2/tables/{table_id}/games", {}).get("post")
    if isinstance(start_operation, dict):
        if "#/components/schemas/StartGameRequest" not in collect_refs(start_operation):
            errors.append("openapi.json: start operation must use StartGameRequest")
        start_description = start_operation.get("description", "")
        if "organizer_participates" not in start_description:
            errors.append("openapi.json: start operation must describe explicit organizer participation")

    # Adding a future game type must not require RPS fields in generic session/player payloads.
    future_view = {
        "game_id": "game-future",
        "table_id": "tbl-future",
        "game_type": "future_game_type",
        "status": "active",
        "you": {"participant_id": "pt-future", "role": "observer"},
        "players": [{"participant_id": "pt-future"}],
    }
    if game_view is not None:
        future_errors = validator.validate(future_view, game_view, "$future_game")
        for item in future_errors:
            errors.append(f"openapi.json: future game view must validate with generic fields only: {item}")

    for name in game_specific_schemas:
        require(name)
    for name, schema in schemas.items():
        if not isinstance(schema, dict):
            continue
        leaked = collect_declared_properties(schema) & RPS_SPECIFIC_FIELDS
        if leaked and not name.startswith("Rps"):
            errors.append(
                f"openapi.json: non-RPS schema {name!r} declares RPS-specific fields {sorted(leaked)}"
            )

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
        self.opponent_hidden_seen = False
        self.observer_hidden_seen = False
        self.all_submitted_no_reveal_seen = False
        self.three_plus_players_seen = False
        self.unauthorized_reveal_seen = False
        self.organizer_observer_reveal_seen = False
        self.organizer_observer_action_rejected_seen = False
        self.completed_player_seen = False
        self.completed_observer_seen = False
        self.reconnect_seen = False
        self.repeat_play_seen = False
        self.table_renamed_seen = False
        self.table_listing_seen = False
        self.table_listing_empty_seen = False
        self.automatic_enrollment_seen = False
        self.organizer_player_start_seen = False
        self.organizer_observer_start_seen = False
        self.organizer_capability_exposed_seen = False
        self.late_arrival_rejected_seen = False
        self.active_departure_allowed_seen = False
        self.active_departure_rejected_seen = False
        self.pre_launch_membership_change_seen = False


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
    organizer_ids: set[str] = set()
    game_creations: list[tuple[int, str, str]] = []
    revealed_first_step: dict[str, int] = {}
    revealed_views: dict[str, list[tuple[int, dict[str, Any]]]] = {}
    table_public_ids: dict[str, str] = {}
    table_members: dict[str, list[tuple[str, str]]] = {}
    table_started: set[str] = set()
    active_games: dict[str, str] = {}
    game_status: dict[str, str] = {}
    game_players: dict[str, list[str]] = {}

    def update_table_membership(value: Any) -> None:
        """Track current table membership from table views and lists."""
        if isinstance(value, dict):
            if (
                isinstance(value.get("table_id"), str)
                and isinstance(value.get("organizer_id"), str)
                and isinstance(value.get("public_id"), str)
                and isinstance(value.get("members"), list)
            ):
                members: list[tuple[str, str]] = []
                for member in value["members"]:
                    if (
                        isinstance(member, dict)
                        and isinstance(member.get("participant_id"), str)
                        and isinstance(member.get("role"), str)
                    ):
                        members.append((member["participant_id"], member["role"]))
                table_members[value["table_id"]] = members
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

    for index, step in enumerate(steps):
        step_name = f"step {index + 1}"
        if not isinstance(step, dict):
            fail(f"{step_name} must be an object")
            continue
        name = step.get("name")
        if not isinstance(name, str) or not name:
            fail(f"{step_name} missing name")
            step_name = f"step {index + 1}"
        else:
            step_name = f"step {index + 1} ({name})"

        actor = step.get("actor")
        if actor is not None and actor not in actor_ids:
            fail(f"{step_name}: unknown actor {actor!r}")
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
        if not isinstance(req_path, str) or not req_path.startswith("/v2/"):
            fail(f"{step_name}: path must start with /v2/")
            continue
        path_parts = req_path.strip("/").split("/")
        pre_active_game_id: str | None = None
        pre_active_table_id: str | None = None
        if (
            method == "DELETE"
            and len(path_parts) == 5
            and path_parts[1] == "tables"
            and path_parts[3] == "members"
        ):
            pre_active_table_id = path_parts[2]
            candidate_game_id = active_games.get(pre_active_table_id)
            if candidate_game_id is not None and game_status.get(candidate_game_id) == "active":
                pre_active_game_id = candidate_game_id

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

        if "schema" in expect:
            schema_name = expect["schema"]
            if schema_name not in components:
                fail(f"{step_name}: unknown response schema {schema_name!r}")
                continue
            coverage.schemas.add(schema_name)
            if "body" not in expect:
                fail(f"{step_name}: expect.body is required with expect.schema")
                continue
            body = expect["body"]
            errors.extend(
                f"{label}: {step_name}: response: {item}"
                for item in validator.validate(
                    body, components[schema_name], "$response"
                )
            )
            if status >= 400:
                if schema_name != "ErrorEnvelope":
                    fail(f"{step_name}: error response must use ErrorEnvelope")
                code, reason = error_code_and_reason(body)
                if code:
                    coverage.error_codes.add(code)
                if reason:
                    coverage.conflict_reasons.add(reason)
        else:
            if "body" in expect:
                fail(f"{step_name}: expect.body requires expect.schema")

        actor_id = actor_ids.get(actor) if isinstance(actor, str) else None
        response_body = expect.get("body")
        collect_table_public_ids(response_body)
        update_table_membership(response_body)
        if isinstance(response_body, dict) and isinstance(response_body.get("organizer_id"), str):
            organizer_ids.add(response_body["organizer_id"])

        if method == "GET" and req_path == "/v2/protocol" and status == 200:
            if isinstance(response_body, dict) and isinstance(response_body.get("game_types"), list):
                for entry in response_body["game_types"]:
                    if (
                        isinstance(entry, dict)
                        and entry.get("game_type") == "rock_paper_scissors"
                        and entry.get("organizer_participation") in {"optional", "required", "prohibited"}
                    ):
                        coverage.organizer_capability_exposed_seen = True

        if method == "POST" and len(path_parts) == 4 and path_parts[1] == "tables" and path_parts[3] == "games" and status == 201:
            table_id = path_parts[2]
            request_body = request.get("body")
            players = response_body.get("players", []) if isinstance(response_body, dict) else []
            actual_player_ids = [
                player.get("participant_id") for player in players if isinstance(player, dict)
            ] if isinstance(players, list) else []
            if not isinstance(response_body, dict) or response_body.get("status") != "active":
                fail(f"{step_name}: successful game start must return an active game view")
            if not isinstance(request_body, dict) or not isinstance(request_body.get("organizer_participates"), bool):
                fail(f"{step_name}: game start request must explicitly state boolean organizer_participates")
            elif table_id not in table_members:
                fail(f"{step_name}: game start requires tracked table membership for {table_id!r}")
            else:
                members = table_members[table_id]
                organizers = [pid for pid, role in members if role == "organizer"]
                ordinary = [pid for pid, role in members if role == "member"]
                if len(organizers) != 1:
                    fail(f"{step_name}: table {table_id!r} must have exactly one organizer")
                else:
                    organizer_id = organizers[0]
                    organizer_participates = request_body["organizer_participates"]
                    expected_players = (
                        ([organizer_id] if organizer_participates else []) + ordinary
                    )
                    if actual_player_ids != expected_players:
                        fail(
                            f"{step_name}: game start must enroll organizer only when participating "
                            f"and all ordinary members automatically; expected {expected_players}, "
                            f"got {actual_player_ids}"
                        )
                    else:
                        if ordinary:
                            coverage.automatic_enrollment_seen = True
                        if actor_id == organizer_id:
                            expected_role = "player" if organizer_participates else "observer"
                            you = response_body.get("you", {})
                            if you.get("role") != expected_role:
                                fail(f"{step_name}: organizer role must be {expected_role}")
                            elif organizer_participates:
                                coverage.organizer_player_start_seen = True
                            else:
                                coverage.organizer_observer_start_seen = True
            if isinstance(response_body, dict) and isinstance(response_body.get("game_id"), str):
                active_games[table_id] = response_body["game_id"]
                table_started.add(table_id)

        if method == "DELETE" and len(path_parts) == 5 and path_parts[1] == "tables" and path_parts[3] == "members":
            table_id = path_parts[2]
            target_id = path_parts[4]
            if status == 204:
                if table_id in table_members:
                    table_members[table_id] = [
                        member for member in table_members[table_id] if member[0] != target_id
                    ]
                if pre_active_game_id is not None:
                    coverage.active_departure_allowed_seen = True
                    if pre_active_game_id in game_players:
                        game_players[pre_active_game_id] = [
                            pid for pid in game_players[pre_active_game_id] if pid != target_id
                        ]
                elif table_id not in table_started:
                    coverage.pre_launch_membership_change_seen = True
            elif status == 409 and pre_active_game_id is not None:
                code, reason = error_code_and_reason(response_body)
                if code == "conflict" and reason == "active_game_member":
                    coverage.active_departure_rejected_seen = True

        if method == "POST" and req_path == "/v2/invitations/accept":
            if status == 200 and isinstance(response_body, dict) and isinstance(response_body.get("table_id"), str):
                if response_body["table_id"] not in table_started:
                    coverage.pre_launch_membership_change_seen = True
            elif status == 409:
                code, reason = error_code_and_reason(response_body)
                if code == "conflict" and reason == "game_in_progress" and any(
                    game_status.get(gid) == "active" for gid in active_games.values()
                ):
                    coverage.late_arrival_rejected_seen = True

        if method == "POST" and req_path.endswith("/close") and status == 200 and len(path_parts) >= 3:
            active_games.pop(path_parts[2], None)

        if method == "POST" and req_path.endswith("/rename") and status == 200:
            coverage.table_renamed_seen = True
            request_body = request.get("body")
            if isinstance(request_body, dict) and isinstance(response_body, dict):
                if response_body.get("name") != request_body.get("name"):
                    fail(f"{step_name}: rename response name must match the requested name")

        if method == "GET" and req_path == "/v2/tables" and status == 200:
            coverage.table_listing_seen = True
            if isinstance(response_body, dict) and response_body.get("tables") == []:
                coverage.table_listing_empty_seen = True

        if method == "POST" and req_path.endswith("/reveal") and status == 403:
            coverage.unauthorized_reveal_seen = True

        if (
            method == "POST"
            and req_path.endswith("/actions")
            and status == 403
            and actor_id in organizer_ids
            and isinstance(expect.get("body"), dict)
        ):
            code, _ = error_code_and_reason(expect["body"])
            if code == "not_a_player":
                coverage.organizer_observer_action_rejected_seen = True

        if "schema" in expect and expect["schema"] == "GameView":
            body = expect["body"]
            actor_id = actor_ids.get(actor) if isinstance(actor, str) else None
            if actor_id is None:
                fail(f"{step_name}: GameView response requires an actor")
                continue
            you = body.get("you", {})
            viewer_id = you.get("participant_id")
            viewer_role = you.get("role")
            if viewer_id != actor_id:
                fail(f"{step_name}: you.participant_id does not match actor")
            if "result" in body:
                fail(f"{step_name}: GameView must not contain a winner or outcome")
            view_game_id = body.get("game_id")
            view_status = body.get("status")
            players = body.get("players", [])
            if isinstance(view_game_id, str) and isinstance(view_status, str):
                game_status[view_game_id] = view_status
                if view_status in {"completed", "cancelled"}:
                    for table_id, game_id in list(active_games.items()):
                        if game_id == view_game_id:
                            del active_games[table_id]
            if isinstance(view_game_id, str) and isinstance(players, list):
                player_ids = [
                    player.get("participant_id") for player in players if isinstance(player, dict)
                ]
                if view_game_id in game_players and game_players[view_game_id] != player_ids:
                    fail(
                        f"{step_name}: game {view_game_id!r} player list changed unexpectedly; "
                        f"expected {game_players[view_game_id]}, got {player_ids}"
                    )
                else:
                    game_players[view_game_id] = player_ids
            if len(players) >= 3:
                coverage.three_plus_players_seen = True
            if method == "POST" and req_path.endswith("/reveal") and status == 200:
                if viewer_role == "observer" and actor_id in organizer_ids:
                    coverage.organizer_observer_reveal_seen = True

            if body.get("game_type") == "rock_paper_scissors":
                if view_status in {"active", "cancelled"}:
                    for player in players:
                        owner = player.get("participant_id") == viewer_id
                        submitted = player.get("submitted")
                        choice = player.get("choice")
                        if not isinstance(submitted, bool):
                            continue
                        if not submitted and choice is not None:
                            fail(f"{step_name}: unsubmitted player exposes a choice")
                        if not owner and choice is not None:
                            fail(f"{step_name}: hidden choice leaked to {actor}")
                        if owner and submitted and choice is None:
                            fail(f"{step_name}: player cannot see own submitted choice")
                        if owner and not submitted and choice is not None:
                            fail(f"{step_name}: unsubmitted owner exposes a choice")
                    if view_status == "active":
                        if viewer_role == "observer" and all(
                            player.get("choice") is None for player in players
                        ) and any(player.get("submitted") for player in players):
                            coverage.observer_hidden_seen = True
                        if viewer_role == "player":
                            for player in players:
                                if (
                                    player.get("participant_id") != viewer_id
                                    and player.get("submitted") is True
                                    and player.get("choice") is None
                                ):
                                    coverage.opponent_hidden_seen = True
                        if len(players) >= 2 and all(
                            player.get("submitted") is True for player in players
                        ):
                            coverage.all_submitted_no_reveal_seen = True
                elif view_status == "completed":
                    for player in players:
                        if player.get("submitted") is not True:
                            fail(f"{step_name}: completed game requires all players submitted")
                        if player.get("choice") is None:
                            fail(f"{step_name}: completed game must show every submitted choice")
                    if viewer_role == "player":
                        coverage.completed_player_seen = True
                    elif viewer_role == "observer":
                        coverage.completed_observer_seen = True
                    revealed_views.setdefault(view_game_id, []).append((index, body))
                    revealed_first_step.setdefault(view_game_id, index)
                else:
                    fail(f"{step_name}: unexpected game status {view_status!r}")

        if "schema" in expect and expect["schema"] == "GameView":
            reveal_status = expect["body"].get("status")
            if method == "POST" and req_path.endswith("/reveal") and status == 200:
                if reveal_status != "completed":
                    fail(f"{step_name}: successful reveal must return completed status")

        if method == "POST" and req_path.endswith("/games") and status == 201:
            body = expect.get("body")
            if isinstance(body, dict):
                table_id = body.get("table_id")
                game_id = body.get("game_id")
                if isinstance(table_id, str) and isinstance(game_id, str):
                    game_creations.append((index, table_id, game_id))

        if method == "GET":
            signature = (actor if isinstance(actor, str) else None, method, req_path)
            previous = request_signatures.setdefault(signature, [])
            for previous_body in previous:
                if previous_body == expect.get("body"):
                    coverage.reconnect_seen = True
            previous.append(expect.get("body"))

    for game_id, views in revealed_views.items():
        first = views[0][1]
        first_choices = {
            player.get("participant_id"): player.get("choice")
            for player in first.get("players", [])
        }
        for _, view in views[1:]:
            choices = {
                player.get("participant_id"): player.get("choice")
                for player in view.get("players", [])
            }
            if choices != first_choices:
                fail(f"revealed game {game_id!r} has inconsistent choices across recipients")

    for first_index, first_table, first_game in game_creations:
        for second_index, second_table, second_game in game_creations:
            if (
                first_table == second_table
                and first_game != second_game
                and first_index < second_index
                and revealed_first_step.get(first_game, second_index + 1) < second_index
            ):
                coverage.repeat_play_seen = True

    return errors, len(steps)


def main() -> int:
    """Run all validations and report a concise summary."""
    errors: list[str] = []
    try:
        openapi = load_json(OPENAPI_PATH)
        lifecycle = load_json(LIFECYCLE_PATH)
        membership = load_json(MEMBERSHIP_PATH)
        authority = load_json(AUTHORITY_PATH)
        naming = load_json(NAMING_PATH)
        listing = load_json(LISTING_PATH)
    except RuntimeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    openapi_errors, stats = validate_openapi(openapi)
    errors.extend(openapi_errors)
    validator = SchemaValidator(openapi)
    errors.extend(validate_architecture(openapi, validator))
    errors.extend(validate_compatibility(openapi, validator))
    coverage = Coverage()

    lifecycle_errors, lifecycle_steps = validate_scenario(
        LIFECYCLE_PATH, lifecycle, openapi, validator, coverage
    )
    membership_errors, membership_steps = validate_scenario(
        MEMBERSHIP_PATH, membership, openapi, validator, coverage
    )
    authority_errors, authority_steps = validate_scenario(
        AUTHORITY_PATH, authority, openapi, validator, coverage
    )
    naming_errors, naming_steps = validate_scenario(
        NAMING_PATH, naming, openapi, validator, coverage
    )
    listing_errors, listing_steps = validate_scenario(
        LISTING_PATH, listing, openapi, validator, coverage
    )
    errors.extend(lifecycle_errors)
    errors.extend(membership_errors)
    errors.extend(authority_errors)
    errors.extend(naming_errors)
    errors.extend(listing_errors)

    components = openapi.get("components", {}).get("schemas", {})
    expected_codes = set(known_values(components.get("ErrorCode", {})))
    expected_reasons = set(known_values(components.get("ConflictReason", {})))
    for code in sorted(expected_codes - coverage.error_codes):
        errors.append(f"fixtures: missing error code coverage for {code!r}")
    for reason in sorted(expected_reasons - coverage.conflict_reasons):
        errors.append(f"fixtures: missing conflict reason coverage for {reason!r}")

    required_coverage = {
        "opponent_hidden_seen": "active hidden-choice check for an opponent",
        "observer_hidden_seen": "active hidden-choice check for an observer",
        "all_submitted_no_reveal_seen": "all players submitted without reveal check",
        "three_plus_players_seen": "three or more players check",
        "unauthorized_reveal_seen": "unauthorized reveal check",
        "organizer_observer_reveal_seen": "organizer-as-observer reveal check",
        "organizer_observer_action_rejected_seen": "organizer-as-observer player-action rejection check",
        "completed_player_seen": "completed revealed state for a player",
        "completed_observer_seen": "completed revealed state for an observer",
        "reconnect_seen": "reconnect state-fetch check",
        "repeat_play_seen": "repeat-play check",
        "table_renamed_seen": "successful table rename check",
        "table_listing_seen": "authenticated table listing check",
        "table_listing_empty_seen": "empty table listing check",
        "automatic_enrollment_seen": "automatic enrollment of all ordinary table members check",
        "organizer_player_start_seen": "organizer-as-player game start check",
        "organizer_observer_start_seen": "organizer-as-observer game start check",
        "organizer_capability_exposed_seen": "organizer participation capability exposure check",
        "late_arrival_rejected_seen": "late table arrival rejection during active game check",
        "active_departure_allowed_seen": "allowed active-game departure check",
        "active_departure_rejected_seen": "minimum-player active-game departure rejection check",
        "pre_launch_membership_change_seen": "membership change before game launch check",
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
        f"{lifecycle_steps + membership_steps + authority_steps + naming_steps + listing_steps} scenario steps"
    )
    print(
        "OK: contract layers are separated, unknown error values are accepted, and coverage includes "
        "automatic enrollment of all ordinary members, organizer-as-player and organizer-as-observer starts, "
        "organizer participation capability, membership lifecycle during active games, three or more players, "
        "all submitted without reveal, hidden choices, unauthorized reveal, organizer-as-observer reveal, "
        "atomic reveal, table naming and listing, reconnect, repeat play and all known error values"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
