#!/usr/bin/env python3
"""Validate the Symposion v1 wire contract and its executable fixtures.

The validator uses only the Python standard library. It validates fixture
payloads against the schemas in protocol/openapi.json, checks OpenAPI
references and endpoint coverage, and enforces protocol invariants such as
hidden-choice visibility before explicit reveal, organizer-only atomic reveal,
three or more players, reconnect, repeat play and error coverage.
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

EXPECTED_OPERATIONS = {
    ("/v1/protocol", "get"),
    ("/v1/tables", "post"),
    ("/v1/tables/{table_id}", "get"),
    ("/v1/tables/{table_id}/invitations", "post"),
    ("/v1/tables/{table_id}/invitations", "get"),
    ("/v1/tables/{table_id}/invitations/{invitation_id}", "delete"),
    ("/v1/invitations/accept", "post"),
    ("/v1/tables/{table_id}/members/{participant_id}", "delete"),
    ("/v1/tables/{table_id}/close", "post"),
    ("/v1/tables/{table_id}/games", "get"),
    ("/v1/tables/{table_id}/games", "post"),
    ("/v1/tables/{table_id}/games/{game_id}", "get"),
    ("/v1/tables/{table_id}/games/{game_id}/players", "post"),
    ("/v1/tables/{table_id}/games/{game_id}/start", "post"),
    ("/v1/tables/{table_id}/games/{game_id}/actions", "post"),
    ("/v1/tables/{table_id}/games/{game_id}/reveal", "post"),
    ("/v1/tables/{table_id}/games/{game_id}/cancel", "post"),
}

ANNOTATION_KEYWORDS = {"description", "title"}
SCHEMA_KEYWORDS = {
    "$ref",
    "type",
    "const",
    "enum",
    "oneOf",
    "anyOf",
    "allOf",
    "properties",
    "required",
    "items",
    "minItems",
    "maxItems",
    "minLength",
    "pattern",
    "additionalProperties",
} | ANNOTATION_KEYWORDS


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
        if not path.startswith("/v1/"):
            errors.append(f"openapi.json: path {path!r} must be under /v1/")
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
        self.revealed_player_seen = False
        self.revealed_observer_seen = False
        self.reconnect_seen = False
        self.repeat_play_seen = False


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
    game_creations: list[tuple[int, str, str]] = []
    revealed_first_step: dict[str, int] = {}
    revealed_views: dict[str, list[tuple[int, dict[str, Any]]]] = {}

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
        if not isinstance(req_path, str) or not req_path.startswith("/v1/"):
            fail(f"{step_name}: path must start with /v1/")
            continue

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

        if method == "POST" and req_path.endswith("/reveal") and status == 403:
            coverage.unauthorized_reveal_seen = True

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
            game_status = body.get("status")
            players = body.get("players", [])
            if len(players) >= 3:
                coverage.three_plus_players_seen = True

            if game_status == "open":
                for player in players:
                    if player.get("submitted") is not False or player.get("choice") is not None:
                        fail(f"{step_name}: open game must not expose choices")
            elif game_status in {"active", "cancelled"}:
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
                if game_status == "active":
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
            elif game_status == "revealed":
                for player in players:
                    if player.get("submitted") is not True:
                        fail(f"{step_name}: revealed game requires all players submitted")
                    if player.get("choice") is None:
                        fail(f"{step_name}: revealed game must show every submitted choice")
                if viewer_role == "player":
                    coverage.revealed_player_seen = True
                elif viewer_role == "observer":
                    coverage.revealed_observer_seen = True
                game_id = body.get("game_id")
                revealed_views.setdefault(game_id, []).append((index, body))
                revealed_first_step.setdefault(game_id, index)
            else:
                fail(f"{step_name}: unexpected game status {game_status!r}")

        if "schema" in expect and expect["schema"] == "GameView":
            game_status = expect["body"].get("status")
            if method == "POST" and req_path.endswith("/reveal") and status == 200:
                if game_status != "revealed":
                    fail(f"{step_name}: successful reveal must return revealed status")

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
    except RuntimeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    openapi_errors, stats = validate_openapi(openapi)
    errors.extend(openapi_errors)
    validator = SchemaValidator(openapi)
    coverage = Coverage()

    lifecycle_errors, lifecycle_steps = validate_scenario(
        LIFECYCLE_PATH, lifecycle, openapi, validator, coverage
    )
    membership_errors, membership_steps = validate_scenario(
        MEMBERSHIP_PATH, membership, openapi, validator, coverage
    )
    errors.extend(lifecycle_errors)
    errors.extend(membership_errors)

    components = openapi.get("components", {}).get("schemas", {})
    expected_codes = set(components.get("ErrorCode", {}).get("enum", []))
    expected_reasons = set(components.get("ConflictReason", {}).get("enum", []))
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
        "revealed_player_seen": "revealed state for a player",
        "revealed_observer_seen": "revealed state for an observer",
        "reconnect_seen": "reconnect state-fetch check",
        "repeat_play_seen": "repeat-play check",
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
        f"{lifecycle_steps + membership_steps} scenario steps"
    )
    print(
        "OK: coverage includes three or more players, all submitted without reveal, "
        "hidden choices, unauthorized reveal, atomic reveal, reconnect, repeat play "
        "and all error codes"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
