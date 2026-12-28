# Symposion wire protocol version 1

This document is the normative human-readable specification of the first interoperable Symposion wire protocol. The machine-readable schema is [`openapi.json`](openapi.json); executable validation fixtures live in [`../fixtures/`](../fixtures/) and are checked by [`../scripts/validate_fixtures.py`](../scripts/validate_fixtures.py).

The protocol is intentionally small. It defines the provider-independent identity boundary, organizer-controlled game-independent table lifecycle, invitations, membership, game selection and start, player actions, explicit organizer reveal, recipient-specific state, reconnect and repeat play, errors, authorization and compatibility for the rock-paper-scissors reference scenario. Implementation details such as languages, persistence and deployment configuration remain outside this contract.

## Transport and schema

- Transport: HTTP/1.1 over TLS (HTTPS) using standard HTTP methods, status codes and headers.
- Payload format: UTF-8 JSON. Requests and responses with bodies use `Content-Type: application/json`.
- Base path: `/v1`. The major version in the path is the wire major version.
- Synchronization: request/response snapshots. No WebSocket, Server-Sent Events, long polling or persistent transport session is required. Clients may poll `GET` endpoints; reconnection is simply re-authentication followed by fetching current state.
- Machine-readable schema: OpenAPI 3.1.0 in JSON (`protocol/openapi.json`), whose components use JSON Schema 2020-12. OpenAPI was chosen because it describes both HTTP operations and JSON payloads with one standard, JSON-native document, and its schemas can be validated without a custom schema language or code generator.
- Success responses are plain resource objects without a custom envelope. Error responses use the single envelope described under [Errors](#errors).
- All identifiers and tokens are opaque strings. Clients must not parse them or infer ordering, provider identity or permissions from them.
- Unknown JSON object fields must be ignored by clients and servers. Object field order is not significant.

## Identity boundary

Except for `GET /v1/protocol`, every request requires:

```http
Authorization: Bearer <session-token>
```

The session token is opaque and is issued by the server's identity integration after server-side validation of provider-specific credentials. The exchange between a provider credential (for example Telegram init data) and a server session token is deployment-specific integration outside this wire contract. The integration must validate credentials server-side and must not trust a client-asserted identity or provide a production test bypass.

All domain resources use a server-assigned, provider-independent `participant_id`. Provider-specific identifiers and credentials must not appear in protocol payloads. Missing, invalid or expired session tokens return `401 unauthenticated`.

## Authorization model

Table roles:

- `organizer`: the authenticated principal that created the table. The organizer is also a member of the table. There is exactly one organizer.
- `member`: any other authenticated principal that joined through an invitation.

Organizer-only operations: create, list and revoke invitations; close the table; remove another member; create, start, reveal and cancel games. Table management permissions never alter game rules, player choices, reveal visibility or outcomes; the server does not calculate winners or outcomes.

Member operations: read table state, list and read games, accept invitations, join an open game as a player, leave the table and receive recipient-specific game state. The organizer may join game sessions and play under exactly the same game rules as other members; the organizer may still perform organizer-only operations such as revealing choices.

Within a game session, `player` is a table member admitted to that game under its rules, and `observer` is any other table member. Observers may read recipient-specific state allowed by visibility rules but cannot submit game actions or reveal choices.

For requests targeting an existing resource, servers check authentication first (`401`), then resource existence (`404`), then table membership and role (`403`), then payload validation (`400`), then lifecycle state conflicts (`409`). Requests without an identified resource or with an unparseable body may be rejected with `400 invalid_request`.

## Tables

A table is game-independent. Its view is:

- `table_id`: opaque table identifier.
- `status`: `open` or `closed`.
- `organizer_id`: participant identifier of the organizer.
- `members`: table members ordered organizer first, then other members in join order.
- `current_game_id`: identifier of the open or active game session, or `null` when no non-terminal game exists.

Lifecycle:

1. `POST /v1/tables` by any authenticated principal creates a table in `open` status. The requester becomes `organizer` and first member. Table creation has no billing, sponsorship or advertising fields and is free for rock-paper-scissors.
2. `GET /v1/tables/{table_id}` returns the table view to a member, including for a closed table.
3. `POST /v1/tables/{table_id}/close` by the organizer transitions the table to `closed`. Closing revokes all invitations and cancels any open or active game. Closed is terminal. Closing an already closed table is idempotent and returns the closed table view.
4. After closure, members may still read table state and game history, but all mutating requests other than an idempotent `close` return `409 conflict` with reason `table_closed`.

## Invitations and membership

`POST /v1/tables/{table_id}/invitations` by the organizer creates a reusable opaque invitation `token` with an `invitation_id`. The token may be represented as a link or QR code. `GET /v1/tables/{table_id}/invitations` by the organizer lists active invitations in creation order. `DELETE /v1/tables/{table_id}/invitations/{invitation_id}` by the organizer revokes an invitation permanently.

`POST /v1/invitations/accept` with body `{"token":"<invitation-token>"}` by an authenticated principal joins the table:

- An unknown or revoked invitation token for an open table returns `404 not_found`.
- A known invitation token whose table is closed returns `409 conflict` with reason `table_closed`. Closing revokes invitations; `table_closed` takes precedence over revocation for a token that was issued for that table.
- Accepting again as an existing member is idempotent and returns the current table view.
- Otherwise the caller is added as role `member` and the current table view is returned.

Invitations are reusable until revoked or the table closes; version 1 defines no expiry.

`DELETE /v1/tables/{table_id}/members/{participant_id}` removes membership with `204`:

- A member may remove itself (leave).
- The organizer may remove another member.
- The organizer cannot leave or remove itself; that returns `409 conflict` with reason `organizer_must_close`.
- A non-organizer trying to remove another member returns `403 not_organizer`.
- Removing a non-member target returns `404 not_found`.
- Removing a member who is a player in an active game returns `409 conflict` with reason `active_game_member`.
- Removing a member who is a player in an open game also removes them from that game's players.

## Game sessions

A game session is a game instance within a table. Its table-independent fields are `game_id`, `table_id`, `game_type`, `status`, `players` and, for rock-paper-scissors, submitted choices under the recipient visibility rules. Game-specific actions are defined by `game_type`.

At most one non-terminal (`open` or `active`) game session may exist per table. `TableView.current_game_id` identifies it. Terminal statuses are `revealed` and `cancelled`. Repeat play creates a new game session at the same table; the table is not recreated.

Lifecycle and operations:

1. `POST /v1/tables/{table_id}/games` by the organizer with `{"game_type":"rock_paper_scissors"}` creates an `open` game session and returns the organizer's `GameView` as an observer. An unknown or unsupported `game_type` returns `400 invalid_request`. An existing open or active game returns `409 conflict` with reason `game_in_progress`.
2. `POST /v1/tables/{table_id}/games/{game_id}/players` by a table member joins the member as a player while the game is `open`. Joining as an existing player is idempotent. If the game is not `open`, it returns `409 conflict` with reason `game_state_invalid`. There is no maximum player count for rock-paper-scissors. The organizer joins on equal terms.
3. `POST /v1/tables/{table_id}/games/{game_id}/start` by the organizer transitions `open` to `active` when the game type's participation requirement is satisfied. Rock-paper-scissors requires at least two players with no fixed maximum; fewer than two players return `409 conflict` with reason `not_enough_players`. A non-open game returns `game_state_invalid`.
4. `POST /v1/tables/{table_id}/games/{game_id}/actions` submits a game action as defined by the game type. Submission does not automatically reveal choices or complete the game; the game remains `active` even after every player has submitted.
5. `POST /v1/tables/{table_id}/games/{game_id}/reveal` by the organizer transitions `active` to terminal `revealed` in one atomic state transition. It requires every current player to have submitted; otherwise it returns `409 conflict` with reason `not_all_submitted`. Reveal from a non-active game returns `game_state_invalid`. Once revealed, all submitted choices are visible to all authorized table members simultaneously and the server calculates no winner or outcome.
6. `POST /v1/tables/{table_id}/games/{game_id}/cancel` by the organizer transitions `open` or `active` to terminal `cancelled`. Cancelling a revealed or cancelled game returns `409 conflict` with reason `game_state_invalid`. Cancellation reveals no hidden choices.
7. `GET /v1/tables/{table_id}/games` by a member lists game summaries in creation order without hidden choices. `GET /v1/tables/{table_id}/games/{game_id}` returns the recipient-specific `GameView` for the requester, including for terminal games.

## Recipient-specific state and visibility

`GameView` contains `you` (`participant_id` and `role` of the requester), `players` in join order and `status`. It has no winner or outcome field. The server filters every response for the authenticated recipient:

| Game status | `submitted` | `choice` |
| --- | --- | --- |
| `open` | `false` for all | `null` for all |
| `active` | visible for all players | non-null only on the requester's own player entry after submission; `null` for every other player entry and for observers |
| `revealed` | `true` for all players | revealed for all players to all authorized table members, including observers |
| `cancelled` | visible for all players | non-null only on the requester's own player entry if submitted; `null` for other entries and observers |

The server must never include another player's choice in any response, error, game summary or header to a recipient who is not entitled to it. In particular, a player must not learn another player's choice before explicit reveal, including when all players have already submitted. `submitted` may be visible without revealing the choice.

Reveal is atomic for all authorized table members: the transition from `active` to `revealed` commits once and no recipient observes a partially revealed state. Clients discover the revealed state by fetching the game view; no server push channel is required.

## Rock-paper-scissors

`game_type` value: `rock_paper_scissors`.

- Participation: two or more table members join as players; there is no maximum player count. The organizer may be one of them and participates under the same rules. Other table members are observers.
- Action request body: `{"action":"choose","choice":"rock"|"paper"|"scissors"}`.
- Only a current player in an `active` game may submit an action. A table member who is not a player returns `403 not_a_player`. A non-member returns `403 not_a_member`. A non-active game returns `409 game_state_invalid`.
- The first accepted choice for each player is locked for the game. Resubmitting the same choice is idempotent and returns the current view with `200`. Resubmitting a different choice returns `409 conflict` with reason `choice_locked`.
- Submission never reveals choices automatically and does not complete the game. All players may submit while the game remains `active` and every choice remains private to its owner and hidden from other recipients.
- Only the organizer may reveal (`POST /v1/tables/{table_id}/games/{game_id}/reveal`), and only when the game is `active` and every current player has submitted. The reveal atomically makes all submitted choices visible to all authorized table members.
- The server records the submitted rock, paper or scissors values. It does not calculate winners, rankings, draws or any other outcome.
- Rock-paper-scissors is free for organizers and participants, including table provisioning. This protocol defines no payment, sponsorship or advertising fields or endpoints, and deployments must not restrict rock-paper-scissors tables or gameplay through such policies.

## Errors

Error responses use:

```json
{
  "error": {
    "code": "conflict",
    "message": "Human-readable diagnostic",
    "details": {
      "reason": "choice_locked"
    }
  }
}
```

`message` is non-normative diagnostic text. Clients must branch on HTTP status, `error.code` and, for conflicts, `error.details.reason`.

| HTTP | `error.code` | Meaning |
| --- | --- | --- |
| 400 | `invalid_request` | Malformed JSON, schema violation, unsupported or invalid value or action. |
| 401 | `unauthenticated` | Missing, invalid or expired bearer token. |
| 403 | `not_a_member` | Authenticated principal is not a member of the table. |
| 403 | `not_organizer` | Organizer-only operation requested by a non-organizer member. |
| 403 | `not_a_player` | Game action requested by a table member who is not a player in that game. |
| 404 | `not_found` | Unknown table, game, invitation, member or invitation token. |
| 409 | `conflict` | Request conflicts with current state; `error.details.reason` is required. |

Conflict reasons (`error.details.reason`):

| Reason | Meaning |
| --- | --- |
| `table_closed` | Mutation attempted on a closed table. |
| `game_in_progress` | Game creation attempted while an open or active game exists. |
| `game_state_invalid` | Operation is not valid for the current game status. |
| `not_enough_players` | Game start attempted before the minimum participation requirement is met. |
| `not_all_submitted` | Reveal attempted before every current player has submitted. |
| `choice_locked` | Player attempted to change an already accepted choice. |
| `active_game_member` | Member removal or leave attempted while the member is a player in an active game. |
| `organizer_must_close` | Organizer attempted to leave or remove itself instead of closing the table. |

Error responses must not disclose state or hidden choices to recipients not authorized to observe them.

## Compatibility and version pinning

`GET /v1/protocol` is unauthenticated and returns:

```json
{
  "wire_version": 1,
  "contract_version": "1.0.0",
  "game_types": ["rock_paper_scissors"]
}
```

- `wire_version` is the integer major version of this protocol and matches the `/v1` path. A client must verify that the server supports the wire major it implements and fail closed otherwise.
- `contract_version` is a SemVer string identifying the contract release implemented by the server. Clients do not need to match it exactly.
- `game_types` lists supported game type identifiers. Clients must tolerate additional game types in future compatible releases.

Compatibility rules within wire major version 1:

- Contract releases are backward compatible within the major version: optional response fields, new endpoints, new game types, new actions and new error codes may be added.
- Existing field meanings, required fields, HTTP statuses, error codes, conflict reasons, player-count minimum and rock-paper-scissors visibility and reveal semantics do not change.
- Clients and servers ignore unknown object fields and treat unknown error codes and future game types safely without corrupting known behavior.
- Breaking changes require a new wire major version (`/v2`) and a new contract major release.

The contract repository publishes version tags and GitHub Releases through the existing semantic release workflow. Server and client consumers pin an exact contract release independently; they coordinate through the wire major version and do not need to consume the same contract patch or minor release.

## Executable validation fixtures

Fixtures are JSON data consumed by [`../scripts/validate_fixtures.py`](../scripts/validate_fixtures.py), which validates every request and response payload against the OpenAPI component schemas and checks protocol invariants:

- [`../fixtures/rps_lifecycle.json`](../fixtures/rps_lifecycle.json): table creation, invitation, joining, game selection and start with three or more players, hidden-choice checks for players and observers, all players submitted without reveal, rejection of unauthorized reveal, atomic explicit organizer reveal to all members, reconnection via repeated state fetch and repeat play at the same table.
- [`../fixtures/membership_and_errors.json`](../fixtures/membership_and_errors.json): invitation revocation, membership leave and removal rules, minimum player requirement, active game restrictions, invalid input, unsupported game type and unknown resources.

Run the validation script from the repository root:

```sh
python3 scripts/validate_fixtures.py
```

The script exits non-zero if schemas, fixture payloads, hidden-choice visibility, reveal rules, reconnect, repeat play or required coverage checks fail.
