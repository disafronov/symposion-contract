#!/usr/bin/env python3
"""Validate the Symposion v1 wire contract and its executable fixtures.

The validator uses only the Python standard library. It validates fixture
payloads against the schemas in protocol/openapi.json, checks OpenAPI
references and endpoint coverage, and enforces protocol invariants such as
hidden-choice visibility, reconnect, repeat play and all RPS outcomes.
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
OUTCOMES_PATH = ROOT / "fixtures" / "rps_outcomes.json"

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

RPS_BEATS = {
    ("rock", "scissors"),
    ("scissors", "paper"),
    ("paper", "rock"),
}
CHOICES = ("rock", "paper", "scissors")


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


def rps_expected(choice_one: str, choice_two: str) -> tuple[str | None, str, str]:
    """Return winner id or None, outcome for player one and player two."""
    if choice_one == choice_two:
        return None, "draw", "draw"
    if (choice_one, choice_two) in RPS_BEATS:
        return "player-one", "win", "loss"
    return "player-two", "loss", "win"


class Coverage:
    """Collect coverage indicators across all fixtures."""

    def __init__(self) -> None:
        self.error_codes: set[str] = set()
        self.conflict_reasons: set[str] = set()
        self.schemas: set[str] = set()
        self.opponent_hidden_seen = False
        self.observer_hidden_seen = False
        self.reconnect_seen = False
        self.repeat_play_seen = False
        self.combinations: set[tuple[str, str]] = set()
        self.player_outcomes: set[str] = set()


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
    resolved_first_step: dict[str, int] = {}
    resolved_views: dict[str, list[tuple[int, dict[str, Any]]]] = {}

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
            game_status = body.get("status")
            players = body.get("players", [])
            result = body.get("result")
            if game_status == "open":
                if result is not None:
                    fail(f"{step_name}: open game must have null result")
                for player in players:
                    if player.get("submitted") is not False or player.get("choice") is not None:
                        fail(f"{step_name}: open game must not expose choices")
            elif game_status == "active":
                if result is not None:
                    fail(f"{step_name}: active game must have null result")
            elif game_status == "resolved":
                if result is None:
                    fail(f"{step_name}: resolved game must have a result")
                for player in players:
                    if player.get("submitted") is not True or player.get("choice") is None:
                        fail(f"{step_name}: resolved game must reveal all submitted choices")
            elif game_status == "cancelled":
                if result is not None:
                    fail(f"{step_name}: cancelled game must have null result")

            if game_status in {"active", "cancelled"}:
                for player in players:
                    owner = player.get("participant_id") == viewer_id
                    if player.get("submitted") is False and player.get("choice") is not None:
                        fail(f"{step_name}: unsubmitted player exposes a choice")
                    if not owner and player.get("choice") is not None:
                        fail(f"{step_name}: hidden choice leaked to {actor}")
                    if owner and player.get("submitted") is True and player.get("choice") is None:
                        fail(f"{step_name}: player cannot see own submitted choice")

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

            if game_status == "resolved":
                game_id = body.get("game_id")
                resolved_views.setdefault(game_id, []).append((index, body))
                resolved_first_step.setdefault(game_id, index)
                if not isinstance(result, dict):
                    continue
                winner = result.get("winner_participant_id")
                your_outcome = result.get("your_outcome")
                if viewer_role == "player":
                    if winner is None:
                        expected_outcome = "draw"
                    elif winner == viewer_id:
                        expected_outcome = "win"
                    else:
                        expected_outcome = "loss"
                    if your_outcome != expected_outcome:
                        fail(
                            f"{step_name}: your_outcome {your_outcome!r} does not match "
                            f"expected {expected_outcome!r}"
                        )
                    if your_outcome in {"win", "loss", "draw"}:
                        coverage.player_outcomes.add(your_outcome)
                elif viewer_role == "observer":
                    if your_outcome is not None:
                        fail(f"{step_name}: observer your_outcome must be null")

                choice_map = {
                    player.get("participant_id"): player.get("choice")
                    for player in players
                }
                if len(choice_map) == 2 and all(value in CHOICES for value in choice_map.values()):
                    ordered = list(choice_map.values())
                    expected_winner, _, _ = rps_expected(ordered[0], ordered[1])
                    expected_id = None
                    if expected_winner == "player-one":
                        expected_id = list(choice_map.keys())[0]
                    elif expected_winner == "player-two":
                        expected_id = list(choice_map.keys())[1]
                    if winner != expected_id:
                        fail(
                            f"{step_name}: winner_participant_id {winner!r} does not match "
                            f"RPS rules"
                        )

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

    for game_id, views in resolved_views.items():
        first = views[0][1]
        first_choices = {
            player.get("participant_id"): player.get("choice")
            for player in first.get("players", [])
        }
        first_result = first.get("result")
        first_winner = first_result.get("winner_participant_id") if isinstance(first_result, dict) else None
        for _, view in views[1:]:
            choices = {
                player.get("participant_id"): player.get("choice")
                for player in view.get("players", [])
            }
            result = view.get("result")
            winner = result.get("winner_participant_id") if isinstance(result, dict) else None
            if choices != first_choices:
                fail(f"resolved game {game_id!r} has inconsistent choices across recipients")
            if winner != first_winner:
                fail(f"resolved game {game_id!r} has inconsistent winner across recipients")

    for first_index, first_table, first_game in game_creations:
        for second_index, second_table, second_game in game_creations:
            if (
                first_table == second_table
                and first_game != second_game
                and first_index < second_index
                and resolved_first_step.get(first_game, second_index + 1) < second_index
            ):
                coverage.repeat_play_seen = True

    return errors, len(steps)


def validate_outcomes(
    path: Path,
    document: dict[str, Any],
    openapi: dict[str, Any],
    validator: SchemaValidator,
    coverage: Coverage,
) -> tuple[list[str], int]:
    """Validate RPS outcome fixtures across all choice pairs and perspectives."""
    errors: list[str] = []
    label = path.name

    def fail(message: str) -> None:
        errors.append(f"{label}: {message}")

    if document.get("fixture_version") != 1:
        fail("fixture_version must be 1")
    if document.get("kind") != "outcomes":
        fail("kind must be outcomes")
    participants = document.get("participants")
    if not isinstance(participants, list) or len(participants) != 2:
        return errors + [f"{label}: participants must contain two ids"], 0
    if not all(isinstance(item, str) and item for item in participants):
        return errors + [f"{label}: participant ids must be non-empty strings"], 0
    observer_id = document.get("observer_id")
    if not isinstance(observer_id, str) or not observer_id:
        fail("observer_id must be a non-empty string")
    view_schema_name = document.get("view_schema")
    components = openapi.get("components", {}).get("schemas", {})
    if view_schema_name not in components:
        return errors + [f"{label}: unknown view_schema {view_schema_name!r}"], 0
    coverage.schemas.add(view_schema_name)
    cases = document.get("cases")
    if not isinstance(cases, list) or not cases:
        return errors + [f"{label}: cases array is required"], 0

    for index, case in enumerate(cases):
        case_name = f"case {index + 1}"
        if not isinstance(case, dict):
            fail(f"{case_name} must be an object")
            continue
        choice_one = case.get("player_one_choice")
        choice_two = case.get("player_two_choice")
        if choice_one not in CHOICES or choice_two not in CHOICES:
            fail(f"{case_name}: choices must be rock, paper or scissors")
            continue
        coverage.combinations.add((choice_one, choice_two))
        expected_winner, outcome_one, outcome_two = rps_expected(choice_one, choice_two)
        if case.get("winner_participant_id") != expected_winner:
            fail(
                f"{case_name}: winner_participant_id {case.get('winner_participant_id')!r} "
                f"does not match expected {expected_winner!r}"
            )
        views = case.get("views")
        if not isinstance(views, dict):
            fail(f"{case_name}: views object is required")
            continue
        expected_view_keys = {participants[0], participants[1], observer_id}
        if set(views) != expected_view_keys:
            fail(f"{case_name}: views must contain both players and the observer")
            continue
        for view_name, view in views.items():
            errors.extend(
                f"{label}: {case_name}: {view_name}: {item}"
                for item in validator.validate(
                    view, components[view_schema_name], f"$views.{view_name}"
                )
            )
            if not isinstance(view, dict):
                continue
            if view.get("winner_participant_id") != expected_winner:
                fail(f"{case_name}: {view_name} winner does not match")
            if view_name == participants[0]:
                if view.get("your_outcome") != outcome_one:
                    fail(f"{case_name}: player one outcome should be {outcome_one!r}")
            elif view_name == participants[1]:
                if view.get("your_outcome") != outcome_two:
                    fail(f"{case_name}: player two outcome should be {outcome_two!r}")
            elif view.get("your_outcome") is not None:
                fail(f"{case_name}: observer outcome must be null")
            if view.get("your_outcome") in {"win", "loss", "draw"}:
                coverage.player_outcomes.add(view["your_outcome"])

    expected_combinations = set()
    for first in CHOICES:
        for second in CHOICES:
            expected_combinations.add((first, second))
    missing_combinations = sorted(expected_combinations - coverage.combinations)
    if missing_combinations:
        fail(f"missing choice combinations {missing_combinations}")
    for outcome in ("win", "loss", "draw"):
        if outcome not in coverage.player_outcomes:
            fail(f"missing player outcome {outcome!r}")

    return errors, len(cases)


def main() -> int:
    """Run all validations and report a concise summary."""
    errors: list[str] = []
    try:
        openapi = load_json(OPENAPI_PATH)
        lifecycle = load_json(LIFECYCLE_PATH)
        membership = load_json(MEMBERSHIP_PATH)
        outcomes = load_json(OUTCOMES_PATH)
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
    outcome_errors, outcome_cases = validate_outcomes(
        OUTCOMES_PATH, outcomes, openapi, validator, coverage
    )
    errors.extend(lifecycle_errors)
    errors.extend(membership_errors)
    errors.extend(outcome_errors)

    components = openapi.get("components", {}).get("schemas", {})
    expected_codes = set(components.get("ErrorCode", {}).get("enum", []))
    expected_reasons = set(components.get("ConflictReason", {}).get("enum", []))
    for code in sorted(expected_codes - coverage.error_codes):
        errors.append(f"fixtures: missing error code coverage for {code!r}")
    for reason in sorted(expected_reasons - coverage.conflict_reasons):
        errors.append(f"fixtures: missing conflict reason coverage for {reason!r}")

    if not coverage.opponent_hidden_seen:
        errors.append("fixtures: missing active hidden-choice check for an opponent")
    if not coverage.observer_hidden_seen:
        errors.append("fixtures: missing active hidden-choice check for an observer")
    if not coverage.reconnect_seen:
        errors.append("fixtures: missing reconnect state-fetch check")
    if not coverage.repeat_play_seen:
        errors.append("fixtures: missing repeat-play check")
    if coverage.player_outcomes != {"win", "loss", "draw"}:
        errors.append(
            f"fixtures: player outcomes coverage incomplete: {sorted(coverage.player_outcomes)}"
        )

    if errors:
        for item in errors:
            print(f"ERROR: {item}", file=sys.stderr)
        print(f"FAILED: {len(errors)} validation error(s)", file=sys.stderr)
        return 1

    print(
        "OK: "
        f"{stats['operations']} operations, {stats['schemas']} schemas, "
        f"{lifecycle_steps + membership_steps} scenario steps, "
        f"{outcome_cases} outcome cases"
    )
    print(
        "OK: coverage includes hidden choices for opponents and observers, "
        "reconnect, repeat play, all RPS outcomes and all error codes"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
