# Symposion wire protocol version 2

This document is the normative human-readable specification of the Symposion wire protocol version 2. The machine-readable schema is [`openapi.json`](openapi.json); executable validation fixtures live in [`../fixtures/`](../fixtures/) and are checked by [`../scripts/validate_fixtures.py`](../scripts/validate_fixtures.py). Version 2 makes table membership imply game participation and replaces manual game joining and separate start with one host start action and explicit host participation; it is a new wire major version because those changes are not backward compatible with wire version 1.

The contract separates three layers:

1. The **table contract** defines identity boundaries, host authority, membership, invitations and table lifetime.
2. The **generic game-session contract** defines game identity and type, participation and the shared lifecycle without game-specific fields.
3. The **game-type-specific contract** defines actions, state, visibility and game-specific operations. Rock-paper-scissors is the reference game type and the only game type defined in v1.

Adding a game type extends the explicit `game_type` discriminator and game-specific schemas without changing table semantics, existing rock-paper-scissors semantics or mandatory fields of generic session and player schemas. The protocol remains intentionally small: it does not define a universal game engine.

The protocol defines the provider-independent identity boundary, host-controlled game-independent table lifecycle and naming, immutable public table identifiers, authenticated table listing, invitations, membership, automatic game enrollment, one host start action with explicit host participation, generic session lifecycle, game-type-specific state and actions, recipient-specific rock-paper-scissors visibility, explicit host reveal, reconnect and repeat play, errors, authorization and compatibility. Implementation details such as languages, persistence and deployment configuration remain outside this contract.

## Transport and schema

- Transport: HTTP/1.1 over TLS (HTTPS) using standard HTTP methods, status codes and headers.
- Payload format: UTF-8 JSON. Requests and responses with bodies use `Content-Type: application/json`.
- Base path: `/v2`. The major version in the path is the wire major version.
- Synchronization: request/response snapshots. No WebSocket, Server-Sent Events, long polling or persistent transport session is required. Clients may poll `GET` endpoints; reconnection is simply re-authentication followed by fetching current state.
- Machine-readable schema: OpenAPI 3.1.0 in JSON (`protocol/openapi.json`), whose components use JSON Schema 2020-12. OpenAPI was chosen because it describes both HTTP operations and JSON payloads with one standard, JSON-native document, and its schemas can be validated without a custom schema language or code generator.
- Success responses are plain resource objects without a custom envelope. Error responses use the single envelope described under [Errors](#errors).
- All identifiers and tokens are opaque strings. Clients must not parse them or infer ordering, provider identity or permissions from them.
- Unknown JSON object fields must be ignored by clients and servers. Object field order is not significant.
- Game-type-specific views and action requests use the explicit `game_type` discriminator. Generic table and game-session schemas contain no mandatory game-type-specific fields.

## Identity boundary

Except for `GET /v2/protocol`, every request requires:

```http
Authorization: Bearer <session-token>
```

The session token is opaque and is issued by the server's identity integration after server-side validation of provider-specific credentials. The exchange between a provider credential (for example Telegram init data) and a server session token is deployment-specific integration outside this wire contract. The integration must validate credentials server-side and must not trust a client-asserted identity or provide a production test bypass.

All domain resources use a server-assigned, provider-independent `participant_id`. Provider-specific identifiers and credentials must not appear in protocol payloads. Missing, invalid or expired session tokens return `401 unauthenticated`.

## Authorization model

The contract explicitly separates table authority from game participation role.

Table roles:

- `host`: the authenticated principal that created the table. The host is also a member of the table. There is exactly one host.
- `member`: any other authenticated principal that joined through an invitation.

Clients mark the host member entry as `[Host]` in member lists. The marker is presentation only; ordinary members have no marker, and the marker does not create a new role or alter table authority or game role.

Table authority covers host-only operations: create, list and revoke invitations; close the table; remove another member; start and cancel games; and any host-only operation defined by a game type (for rock-paper-scissors, reveal). Table authority is independent of a game session role. A host who is an observer of a game retains host table authority for that game, including the rock-paper-scissors reveal operation. Table authority never grants game player privileges and never alters game rules, player choices, visibility or outcomes. The server does not calculate winners or outcomes.

Member operations: read table state, list and read games, accept invitations, leave the table, receive recipient-specific state and submit game-type actions for games in which they are a player. Ordinary members have no manual game join or participation toggle.

Within a game session:

- `player`: a table member enrolled in that game. All ordinary table members are enrolled automatically when the host starts a game; the host is enrolled only when the host explicitly opts in through the start action and the game type permits it. Player role permits game-type-defined player actions and recipient state for that player.
- `observer`: a table member who is not a player of that game, notably the host when the host does not participate. Observers may read recipient-specific state allowed by the game type's visibility rules, but they cannot submit game actions or invoke host-only operations. A player who is not the host also cannot invoke host-only operations.

Thus host authority is checked from table role, while permission to perform player actions is checked from game role. A host who is an observer may reveal rock-paper-scissors choices but cannot submit a rock-paper-scissors choice.

For requests targeting an existing resource, servers check authentication first (`401`), then resource existence (`404`), then table membership and role (`403`), then payload validation (`400`), then lifecycle state conflicts (`409`). Requests without an identified resource or with an unparseable body may be rejected with `400 invalid_request`. The host participation capability is part of payload validation: an explicit `host_participates` value that contradicts a `required` or `prohibited` capability returns `400 invalid_request`.

## Tables

A table is game-independent. Its view is:

- `table_id`: opaque table identifier.
- `name`: editable display name; default `Table` on creation.
- `public_id`: immutable, non-secret public table identifier or its stable short form, for example `A7F2`; stable for the table lifetime and unchanged by rename.
- `status`: `open` or `closed`.
- `host_id`: participant identifier of the host.
- `members`: table members ordered host first, then other members in join order.
- `current_game_id`: identifier of the active game session, or `null` when no active game exists.

The editable `name` is deliberately separate from the immutable `public_id`. Clients render them together as `{name} ({public_id})`, for example `Table (A7F2)` initially and `Friday Games (A7F2)` after rename, including in table listings. The parentheses are presentation only and are not part of the editable `name`. The `public_id` is server-assigned from non-secret table identity, never derived from an invitation or session token, and never used for authorization. Names are not required to be unique.

Lifecycle:

1. `POST /v2/tables` by any authenticated principal creates an `open` table with default name `Table` and a server-assigned immutable `public_id`. The requester becomes `host` and first member. Table creation has no billing, sponsorship or advertising fields and is free for rock-paper-scissors.
2. `GET /v2/tables` by any authenticated principal lists the open tables in which the caller currently has membership, including host memberships regardless of game participation role. It returns a `TableList` ordered by table creation, oldest first. Closed tables, other users' tables and departed memberships are excluded. When the caller belongs to no open table, the response is `200` with an empty `tables` array. Missing or invalid authentication returns `401 unauthenticated`.
3. `GET /v2/tables/{table_id}` returns the table view to a member, including for a closed table.
4. `POST /v2/tables/{table_id}/rename` by the host renames an `open` table and returns the updated table view. The request body is `{"name":"<table-name>"}`. `name` is a trimmed non-empty string of 1 to 64 characters with no leading or trailing whitespace and no control characters; invalid names are rejected with `400 invalid_request`. Renaming to the current name is idempotent and returns `200`. Renaming does not change `table_id`, `public_id`, status, host, membership, invitations or games; it has no effect on existing invitation links. A non-member returns `403 not_a_member`, a non-host member returns `403 not_host`, an unknown table returns `404 not_found`, and renaming a closed table returns `409 conflict` with reason `table_closed`.
5. `POST /v2/tables/{table_id}/close` by the host transitions the table to `closed`. Closing revokes all invitations and cancels any active game. Closed is terminal. Closing an already closed table is idempotent and returns the closed table view.
6. After closure, members may still read table state and game history, but all mutating requests other than an idempotent `close` return `409 conflict` with reason `table_closed`.

## Invitations and membership

`POST /v2/tables/{table_id}/invitations` by the host creates a reusable opaque invitation `token` with an `invitation_id`. The token is represented as a link or QR code. A new invitation link includes the table's immutable `public_id` (for example `A7F2`) so users can correlate a link with its table; that identifier is non-secret, is never derived from the invitation token or any secret token fragment, and never authorizes access. Invitation authorization relies solely on the opaque invitation token. Existing token-only invitation links remain valid, and links that also carry the non-secret `public_id` resolve through the same `POST /v2/invitations/accept` request with the token. `GET /v2/tables/{table_id}/invitations` by the host lists active invitations in creation order. `DELETE /v2/tables/{table_id}/invitations/{invitation_id}` by the host revokes an invitation permanently.

`POST /v2/invitations/accept` with body `{"token":"<invitation-token>"}` by an authenticated principal joins the table:

- An unknown or revoked invitation token for an open table returns `404 not_found`.
- A known invitation token whose table is closed returns `409 conflict` with reason `table_closed`. Closing revokes invitations; `table_closed` takes precedence over revocation for a token that was issued for that table.
- Accepting again as an existing member is idempotent and returns the current table view, including while a game is active.
- Adding a new member while a game is active returns `409 conflict` with reason `game_in_progress`: late arrivals cannot sit at the table outside participation, and version 2 does not force entry into an already started game. A future compatible game type may define supported active-game entry explicitly.
- Otherwise the caller is added as role `member` and the current table view is returned. The new member is included in the next game the host starts.

Invitations are reusable until revoked or the table closes; version 2 defines no expiry.

Membership changes before game start simply change who is seated; the next game start enrolls the current ordinary members.

`DELETE /v2/tables/{table_id}/members/{participant_id}` removes membership with `204`:

- A member may remove itself (leave). Ordinary members have no participation toggle; leaving the table is their opt-out.
- The host may remove another member.
- The host cannot leave or remove itself; that returns `409 conflict` with reason `host_must_close`.
- A non-host trying to remove another member returns `403 not_host`.
- Removing a non-member target returns `404 not_found`.
- Removing or leaving a member who is a player in an active game withdraws that player from the active game and discards any submitted hidden choice without revealing it. When the departure would leave the active game unable to satisfy the game type's minimum participation requirement (for rock-paper-scissors, fewer than two players), the request returns `409 conflict` with reason `active_game_member`.
- Removing a member when no active game exists, or during a terminal game, is allowed.

## Game sessions

A game session is a game instance within a table. Its generic fields are:

- `game_id`: opaque game identifier.
- `table_id`: owning table identifier.
- `game_type`: extensible game-type discriminator identifier.
- `status`: generic session lifecycle status.
- `you`: requester's `participant_id` and game `role` (`player` or `observer`).
- `players`: enrolled players in table membership order (the host first when participating, then ordinary table members in table join order), each with at least `participant_id`. Game types add game-specific state through game-specific player and session schemas.

Generic `GameStatus` values are:

- `active`: started; game-type actions may be submitted according to the game type contract.
- `completed`: terminal normal completion defined by the game type.
- `cancelled`: terminal cancellation by the host; reveals no hidden choices or private state.

Game types map their semantics to these generic statuses and must not add RPS-specific fields or statuses to the generic session contract. At most one active game session may exist per table. `TableView.current_game_id` identifies it. Terminal statuses are `completed` and `cancelled`. Repeat play creates a new game session at the same table; the table is not recreated.

Generic lifecycle and operations:

1. `POST /v2/tables/{table_id}/games` by the host is the single Start game action. Its body is `StartGameRequest` with `game_type` and the explicit boolean `host_participates`. It selects the game type and starts an `active` game in one transition. All ordinary table members are automatically enrolled as players in table membership order; no manual join step exists. The host remains host and is enrolled as a player only when `host_participates` is true and the game type capability permits it. Game type capabilities exposed by `GET /v2/protocol` declare `host_participation` as `optional`, `required` or `prohibited`: `optional` accepts either boolean, `required` requires `true`, `prohibited` requires `false`; a contradictory or missing value returns `400 invalid_request`. An unknown or unsupported `game_type` returns `400 invalid_request`. An existing active game returns `409 conflict` with reason `game_in_progress`. If the game type minimum participation requirement is not satisfied after automatic enrollment, the start fails with `409 conflict` with reason `not_enough_players` and no game is created. The response is `201` with the requester's discriminated active `GameView`.
2. `POST /v2/tables/{table_id}/games/{game_id}/actions` submits a game-type-specific action. The request body is discriminated by `game_type` and its action semantics, locking and effects are defined by the game-type section. Submission never completes the game unless the game type explicitly defines that transition; for rock-paper-scissors it never completes the game.
3. `POST /v2/tables/{table_id}/games/{game_id}/cancel` by the host transitions `active` to terminal `cancelled`. Cancelling a terminal game returns `409 conflict` with reason `game_state_invalid`. Cancellation reveals no hidden choices or game-type-specific private state.
4. `GET /v2/tables/{table_id}/games` by a member lists generic game summaries in creation order without game-type-specific recipient state. `GET /v2/tables/{table_id}/games/{game_id}` returns the recipient-specific discriminated `GameView` for the requester, including for terminal games.

There are no ordinary-member manual join or separate start operations. Game start is authoritative: ordinary members are players from the start transition without a participation toggle or opt-out while remaining at the table. The explicit `game_type` discriminator selects the game-type-specific `GameView` schema. The contract includes a generic fallback view for unknown future game types containing only generic session fields, so clients can handle future game types safely.

## Recipient-specific state and visibility

`GameView` is discriminated by `game_type`. Its generic part contains `you` (`participant_id` and `role` of the requester), `players` in table membership order and generic `status`. It has no winner or outcome field. Game-type-specific schemas add game-specific player and session fields and define their visibility rules.

The server filters every response for the authenticated recipient according to the game-type visibility rules. The server must never include another value, choice or state in any response, error, summary or header to a recipient who is not entitled to it. Content may differ per recipient. Atomic transitions defined by a game type commit once so no recipient observes a partial state.

## Rock-paper-scissors game type

`game_type` value: `rock_paper_scissors`.

`RpsGameView` extends the generic game session and `RpsPlayerView` extends the generic player entry with `submitted` and `choice`. The generic `completed` status is the revealed terminal state for rock-paper-scissors. The exposed RPS game type capability is `host_participation: optional`.

- Participation: all ordinary table members are automatically enrolled as players when the host starts the game; there is no maximum player count. The host explicitly chooses `host_participates` at start: `true` enrolls the host as one of the players under the same rules, `false` leaves the host as an observer with host table authority. There is no manual join. A start that produces fewer than two players returns `409 conflict` with reason `not_enough_players`.
- Action request body: `{"game_type":"rock_paper_scissors","action":"choose","choice":"rock"|"paper"|"scissors"}`. The request uses the explicit `game_type` discriminator.
- Only a current player in an `active` game may submit an action. A table member who is not a player returns `403 not_a_player`, including the host when the host is an observer. A non-member returns `403 not_a_member`. A non-active game returns `409 game_state_invalid`.
- The first accepted choice for each player is locked for the game. Resubmitting the same choice is idempotent and returns the current view with `200`. Resubmitting a different choice returns `409 conflict` with reason `choice_locked`.
- Submission never reveals choices automatically and does not complete the game. All players may submit while the game remains `active` and every choice remains private to its owner and hidden from other recipients.
- A player may leave the table during an active game only when at least two players would remain; the departing player is withdrawn and any submitted hidden choice is discarded without reveal. With only two players, leaving is rejected with `409 conflict` with reason `active_game_member`; the host may cancel the game to end it.
- Reveal: `POST /v2/tables/{table_id}/games/{game_id}/reveal` is an RPS-specific host operation. It checks host table authority, not game player role. Only the host may reveal, whether the host is a player or an observer; any non-host table member, whether player or observer, returns `403 not_host`; a non-member returns `403 not_a_member`. It requires the game to be `active` and every current player to have submitted; otherwise it returns `409 conflict` with reason `not_all_submitted` or `game_state_invalid`.
- Reveal atomically transitions the game from `active` to terminal `completed` in one state transition so all submitted choices become visible to all authorized table members simultaneously, including observers and an observing host. The server records the submitted rock, paper or scissors values. It does not calculate winners, rankings, draws or any other outcome.
- Rock-paper-scissors is free for hosts and participants, including table provisioning. This protocol defines no payment, sponsorship or advertising fields or endpoints, and deployments must not restrict rock-paper-scissors tables or gameplay through such policies.

Rock-paper-scissors visibility:

| Game status | `submitted` | `choice` |
| --- | --- | --- |
| `active` | visible for all players | non-null only on the requester's own player entry after submission; `null` for every other player entry and for observers |
| `completed` | `true` for all players | revealed for all players to all authorized table members, including observers |
| `cancelled` | visible for all players | non-null only on the requester's own player entry if submitted; `null` for other entries and observers |

In particular, a player must not learn another player's choice before explicit reveal, including when all players have already submitted. `submitted` may be visible without revealing the choice. Cancellation reveals no hidden choices. Reveal is atomic for all authorized table members: the transition from `active` to `completed` commits once and no recipient observes a partially revealed state. Clients discover the revealed state by fetching the game view; no server push channel is required.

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

`error.code` and `error.details.reason` are open extensible identifier sets. The OpenAPI schemas accept any string matching `^[a-z][a-z0-9_]*$` and document known values; future compatible releases may add codes and reasons without changing existing meanings. Clients must handle unknown codes and reasons safely without misinterpreting them as known success or known conflicts. Whenever `error.code` is `conflict` (HTTP 409), `error.details.reason` is required; the schema enforces this requirement. Unknown detail objects or fields must be ignored.

Known error codes:

| HTTP | `error.code` | Meaning |
| --- | --- | --- |
| 400 | `invalid_request` | Malformed JSON, schema violation, unsupported or invalid value or action. |
| 401 | `unauthenticated` | Missing, invalid or expired bearer token. |
| 403 | `not_a_member` | Authenticated principal is not a member of the table. |
| 403 | `not_host` | Host-only operation requested by a non-host member. |
| 403 | `not_a_player` | Game action requested by a table member who is not a player in that game. |
| 404 | `not_found` | Unknown table, game, invitation, member or invitation token. |
| 409 | `conflict` | Request conflicts with current state; `error.details.reason` is required. |

Known conflict reasons (`error.details.reason`):

| Reason | Meaning |
| --- | --- |
| `table_closed` | Mutation attempted on a closed table. |
| `game_in_progress` | Game start attempted while an active game exists, or new table membership attempted while a game is active. |
| `game_state_invalid` | Operation is not valid for the current game status. |
| `not_enough_players` | Game start attempted before the game type minimum participation requirement is met. |
| `not_all_submitted` | Reveal attempted before every current player has submitted. |
| `choice_locked` | Player attempted to change an already accepted choice. |
| `active_game_member` | Member removal or leave attempted while the member is a player in an active game and departure would violate the game type participation rules. |
| `host_must_close` | Host attempted to leave or remove itself instead of closing the table. |

Error responses must not disclose state or hidden choices to recipients not authorized to observe them.

## Compatibility and version pinning

`GET /v2/protocol` is unauthenticated and returns:

```json
{
  "wire_version": 2,
  "contract_version": "2.0.0",
  "game_types": [
    {
      "game_type": "rock_paper_scissors",
      "host_participation": "optional"
    }
  ]
}
```

- `wire_version` is the integer major version of this protocol and matches the `/v2` path. A client must verify that the server supports the wire major it implements and fail closed otherwise.
- `contract_version` is a SemVer string identifying the contract release implemented by the server. Clients do not need to match it exactly.
- `game_types` lists supported game types with exposed capabilities. `host_participation` is `optional`, `required` or `prohibited`; clients keep an explicit Participate as a player control visible in all three states (optional editable, required checked and disabled, prohibited unchecked and disabled) and server-side validation enforces the capability. Clients must tolerate additional game types and capability fields in future compatible releases.

Wire version 2 replaces organizer terminology with host terminology in roles and wire identifiers (`host`, `host_id`, `host_participates`, `host_participation`, `not_host`, `host_must_close`). This rename is part of the breaking v2.0.0 release; v1 remains unchanged at `/v1`. Server persistence must migrate or map previously persisted organizer role and field identifiers before serving v2 state.

Compatibility rules within wire major version 2:

- Contract releases are backward compatible within the major version: additive response fields (existing clients ignore unknown fields), new endpoints, new game types, new actions and new error codes or conflict reasons may be added.
- Existing field meanings, required fields, HTTP statuses, error codes, conflict reasons, player-count minimum and rock-paper-scissors visibility and reveal semantics do not change. Additive table response fields such as `name` and `public_id` extend `TableView` without changing existing fields; existing clients that ignore unknown fields remain compatible.
- Adding a game type extends the `game_type` discriminator mapping and adds game-specific schemas and actions; it must not change table semantics, existing rock-paper-scissors semantics or add mandatory game-type-specific fields to generic session and player schemas.
- Error code and conflict reason identifiers are open extensible sets accepted by the schemas; clients must handle unknown codes and reasons safely using HTTP status and known semantics.
- Clients and servers ignore unknown object fields and treat unknown error codes, conflict reasons and future game types safely without corrupting known behavior. Unknown future game types validate against the generic fallback game view containing only generic session fields.
- Breaking changes require a new wire major version (`/v3`) and a new contract major release.

The contract repository publishes version tags and GitHub Releases through the existing semantic release workflow. Server and client consumers pin an exact contract release independently; they coordinate through the wire major version and do not need to consume the same contract patch or minor release.

## Executable validation fixtures

Fixtures are JSON data consumed by [`../scripts/validate_fixtures.py`](../scripts/validate_fixtures.py), which validates every request and response payload against the OpenAPI component schemas, verifies the table/game-session/game-type schema separation and open error compatibility, and checks protocol invariants:

- [`../fixtures/rps_lifecycle.json`](../fixtures/rps_lifecycle.json): table creation, invitation, automatic enrollment of all ordinary members on game start, host-as-player and host-as-observer start cases, hidden-choice checks for players and observers, all players submitted without reveal, rejection of unauthorized reveal, atomic explicit host reveal to all members, reconnection via repeated state fetch and repeat play at the same table.
- [`../fixtures/membership_and_errors.json`](../fixtures/membership_and_errors.json): invitation revocation, membership leave and removal before launch and during an active game including late-arrival rejection and minimum-player departure rejection, host participation validation, minimum player requirement, invalid input, unsupported game type and unknown resources.
- [`../fixtures/rps_host_authority.json`](../fixtures/rps_host_authority.json): host table authority independent of game role, including host-as-observer rejection of player actions and host-as-observer atomic reveal.
- [`../fixtures/table_naming.json`](../fixtures/table_naming.json): default table name, host-only rename, validation errors, idempotent rename, unchanged public identifier, duplicate names, preserved name after close and `table_closed` rejection.
- [`../fixtures/table_listing.json`](../fixtures/table_listing.json): authenticated `GET /v2/tables` for host, member and unrelated users, creation-order listing, empty list, authentication error, leave and close exclusion and table isolation.

Run the validation script from the repository root:

```sh
python3 scripts/validate_fixtures.py
```

The script exits non-zero if schemas, fixture payloads, structural layer separation, unknown-error compatibility, table naming or listing behavior, automatic enrollment, host participation cases, membership lifecycle during active games, hidden-choice visibility, reveal rules, reconnect, repeat play or required coverage checks fail.
