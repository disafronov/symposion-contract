# Symposion wire protocol version 3

This document is the normative human-readable specification of the Symposion wire protocol version 3. The machine-readable schema is [`openapi.json`](openapi.json); executable validation fixtures live in [`../fixtures/`](../fixtures/) and are checked by [`../scripts/validate_fixtures.py`](../scripts/validate_fixtures.py). Version 3 replaces the mandatory table -> game -> game-specific action hierarchy with the generic table -> request -> response contract. It is a new wire major version because the v2 game endpoints, schemas and discriminators are not backward compatible with this contract.

The contract consists of two protocol layers:

1. The **table contract** defines identity boundaries, host authority, membership, invitations and table lifetime.
2. The **generic request/response contract** defines request identity, explicit authorized recipients, self-contained content, typed input fields, response visibility, collection lifecycle and recipient-specific views.

Host-side profile tooling is outside the wire protocol. Profiles are host-side profile artifacts or tools, such as the permanent free built-in rock-paper-scissors reference profile, loaded by generic host-side profile tooling to compose generic requests. They are not request discriminators and are separate from request/response semantics. The wire contract does not define or require a profile retrieval endpoint, does not mandate that all profile artifacts be bundled, and places no profile discriminator in requests or responses. Participants never load profiles and receive self-contained requests without needing profile, game or round knowledge.

Normative requirements in this document describe externally observable wire behavior and permanent availability guarantees. Implementation and storage choices such as storage layout, whether host-side profile artifacts are loaded from bundled resources or from persistent storage when justified, implementation languages, internal data structures and deployment configuration are outside normative behavior unless they affect observable interoperability or availability guarantees.

The protocol defines the provider-independent identity boundary, host-controlled game-independent table lifecycle and naming, immutable public table identifiers, authenticated table listing, invitations, membership, generic request creation and listing, explicit recipient authorization, typed response submission bound to the authenticated participant, distinct collection closure, atomic reveal and cancellation semantics, recipient-specific visibility, reconnect, stale request rejection, errors, authorization and compatibility. Hosts control request content and organization; the protocol serves any in-person human interaction, not exclusively games. Rock-paper-scissors is the permanent free built-in host-side reference profile composed over the generic API, not a core game type or request discriminator.

## Transport and schema

- Transport: HTTP/1.1 over TLS (HTTPS) using standard HTTP methods, status codes and headers.
- Payload format: UTF-8 JSON. Requests and responses with bodies use `Content-Type: application/json`.
- Base path: `/api/v3`. The `/api` namespace is reserved for all application HTTP API routes independently of the wire version; the wire major version is the path segment beneath `/api`, so future wire major versions use `/api/vN`. Operational `/healthz` and `/readyz` endpoints remain at the server root outside `/api`, and the existing Telegram authentication integration route `/api/v1/auth/telegram` is preserved under `/api`.
- Synchronization: request/response snapshots. No WebSocket, Server-Sent Events, long polling or persistent transport session is required. Clients may poll `GET` endpoints; reconnection is simply re-authentication followed by fetching current state.
- Machine-readable schema: OpenAPI 3.1.0 in JSON (`protocol/openapi.json`), whose components use JSON Schema 2020-12. OpenAPI was chosen because it describes both HTTP operations and JSON payloads with one standard, JSON-native document, and its schemas can be validated without a custom schema language or code generator.
- Success responses are plain resource objects without a custom envelope. Error responses use the single envelope described under [Errors](#errors).
- All identifiers and tokens are opaque strings. Clients must not parse them or infer ordering, provider identity or permissions from them.
- Unknown JSON object fields must be ignored by clients and servers. Object field order is not significant.
- Generic table and request/response schemas contain no mandatory game, session, player or profile discriminator. The request input field list carries the only typed content discriminator in the protocol.

## Identity boundary

Except for `GET /api/v3/protocol`, every request requires:

```http
Authorization: Bearer <session-token>
```

The session token is opaque and is issued by the server's identity integration after server-side validation of provider-specific credentials. The exchange between a provider credential (for example Telegram init data) and a server session token is deployment-specific integration outside this wire contract. The integration must validate credentials server-side and must not trust a client-asserted identity or provide a production test bypass.

All domain resources use a server-assigned, provider-independent `participant_id`. Provider-specific identifiers and credentials must not appear in protocol payloads. Missing, invalid or expired session tokens return `401 unauthenticated`.

## Authorization model

The contract explicitly separates table authority from request recipient status.

Table roles:

- `host`: the authenticated principal that created the table. The host is also a member of the table. There is exactly one host.
- `member`: any other authenticated principal that joined through an invitation.

Clients mark the host member entry as `[Host]` in member lists. The marker is presentation only; ordinary members have no marker, and the marker does not create a new role, alter table authority or grant response privileges.

Table authority covers host-only operations: create, list and revoke invitations; close the table; remove another member; create requests; close request collection; reveal request responses; and cancel requests. Table authority is independent of request recipient status. A host who is not a recipient retains host authority for the request, including close, reveal and cancel, but cannot submit a response.

Member operations: read table state, list and read requests they are authorized to read, accept invitations, leave the table, receive recipient-specific state and submit responses for requests in which they are an explicit recipient. Ordinary members have no manual join or participation toggle for an existing request. Host-side profile artifacts are outside the wire protocol; v3 defines and requires no profile retrieval endpoint and participants never load profiles.

Within a request:

- `recipient`: a table member explicitly named in the request recipient list. A recipient may read the request and submit at most one response while collection is open. The host is a recipient only when explicitly included and then answers under exactly the same validation, locking and visibility rules as other recipients.
- `reader`: the table host and every explicit recipient of the request. Readers may read the request view and receive recipient-specific response visibility. A non-recipient ordinary table member is not a reader and receives `403 not_a_recipient` when addressing the request directly. A non-member receives `403 not_a_member`.

Host authority is checked from table role, while response submission is checked from explicit recipient membership. A host who is a recipient submits responses under identical rules; a host who is not a recipient may close, reveal or cancel the request but receives `403 not_a_recipient` when submitting a response. Table authority never bypasses the request response visibility mode: under `hidden_until_reveal` a host sees submission status but not hidden response content before reveal, whether the host is a recipient or an observer, while under `host_visible` the host may read submitted content as defined by that mode.

For requests targeting an existing resource, servers check authentication first (`401`), then resource existence (`404`), then table membership and role or recipient authorization (`403`), then payload validation (`400`), then lifecycle state conflicts (`409`). Requests without an identified resource or with an unparseable body may be rejected with `400 invalid_request`.

## Tables

A table is game-independent. Its view is:

- `table_id`: opaque table identifier.
- `name`: editable display name; default `Table` on creation.
- `public_id`: immutable, non-secret public table identifier or its stable short form, for example `A7F2`; stable for the table lifetime and unchanged by rename.
- `status`: `open` or `closed`.
- `host_id`: participant identifier of the host.
- `members`: table members ordered host first, then other members in join order.

The editable `name` is deliberately separate from the immutable `public_id`. Clients render them together as `{name} ({public_id})`, for example `Table (A7F2)` initially and `Friday Games (A7F2)` after rename, including in table listings. The parentheses are presentation only and are not part of the editable `name`. The `public_id` is server-assigned from non-secret table identity, never derived from an invitation or session token, and never used for authorization. Names are not required to be unique.

Lifecycle:

1. `POST /api/v3/tables` by any authenticated principal creates an `open` table with default name `Table` and a server-assigned immutable `public_id`. The requester becomes `host` and first member. Table creation is free in general in every deployment, including rock-paper-scissors and non-game interactions; the contract defines no billing, sponsorship or advertising fields.
2. `GET /api/v3/tables` by any authenticated principal lists the open tables in which the caller currently has membership, including host memberships regardless of recipient status. It returns a `TableList` ordered by table creation, oldest first. Closed tables, other users' tables and departed memberships are excluded. When the caller belongs to no open table, the response is `200` with an empty `tables` array. Missing or invalid authentication returns `401 unauthenticated`.
3. `GET /api/v3/tables/{table_id}` returns the table view to a member, including for a closed table.
4. `POST /api/v3/tables/{table_id}/rename` by the host renames an `open` table and returns the updated table view. The request body is `{"name":"<table-name>"}`. `name` is a trimmed non-empty string of 1 to 64 characters with no leading or trailing whitespace and no control characters; invalid names are rejected with `400 invalid_request`. Renaming to the current name is idempotent and returns `200`. Renaming does not change `table_id`, `public_id`, status, host, membership, invitations or requests; it has no effect on existing invitation links. A non-member returns `403 not_a_member`, a non-host member returns `403 not_host`, an unknown table returns `404 not_found`, and renaming a closed table returns `409 conflict` with reason `table_closed`.
5. `POST /api/v3/tables/{table_id}/close` by the host transitions the table to `closed`. Closing revokes all invitations and cancels every `open` or `closed` request at the table without disclosing hidden response content; revealed requests remain readable history. Closed is terminal. Closing an already closed table is idempotent and returns the closed table view.
6. After closure, members may still read table state and request history, but all mutating requests other than an idempotent table `close` return `409 conflict` with reason `table_closed`. For a closed table, `table_closed` takes precedence over request state conflicts.

## Invitations and membership

`POST /api/v3/tables/{table_id}/invitations` by the host creates a reusable opaque invitation `token` with an `invitation_id`. The token is represented as a link or QR code. A new invitation link includes the table's immutable `public_id` (for example `A7F2`) so users can correlate a link with its table; that identifier is non-secret, is never derived from the invitation token or any secret token fragment, and never authorizes access. Invitation authorization relies solely on the opaque invitation token. Existing token-only invitation links remain valid, and links that also carry the non-secret `public_id` resolve through the same `POST /api/v3/invitations/accept` request with the token. `GET /api/v3/tables/{table_id}/invitations` by the host lists active invitations in creation order. `DELETE /api/v3/tables/{table_id}/invitations/{invitation_id}` by the host revokes an invitation permanently.

`POST /api/v3/invitations/accept` with body `{"token":"<invitation-token>"}` by an authenticated principal joins the table:

- An unknown or revoked invitation token for an open table returns `404 not_found`.
- A known invitation token whose table is closed returns `409 conflict` with reason `table_closed`. Closing revokes invitations; `table_closed` takes precedence over revocation for a token that was issued for that table.
- Accepting again as an existing member is idempotent and returns the current table view.
- Otherwise the caller is added as role `member` and the current table view is returned. Joining is allowed while requests exist; it adds no manual enrollment to existing requests. The new member is not retrospectively added to implicit or explicit recipient lists of existing requests and becomes available for future request composition.

Invitations are reusable until revoked or the table closes; version 3 defines no expiry.

`DELETE /api/v3/tables/{table_id}/members/{participant_id}` removes membership with `204`:

- A member may remove itself (leave).
- The host may remove another member.
- The host cannot leave or remove itself; that returns `409 conflict` with reason `host_must_close`.
- A non-host trying to remove another member returns `403 not_host`.
- Removing a non-member target returns `404 not_found`.
- Membership removal has no active-request participation restriction. Existing requests retain their explicit recipient list as a historical snapshot; the departed participant loses membership access and can no longer read or answer at the table. Previously submitted responses remain persisted and bound to the request and participant and follow the request visibility rules.

## Requests

A request is the generic unit of a question or decision collection at a table. Its recipient-specific view is:

- `request_id`: opaque request identifier.
- `table_id`: owning table identifier.
- `title`: short human-readable title, 1 to 200 characters.
- `content`: self-contained human-readable prompt or description, 1 to 4000 characters. It must be sufficient for a recipient without profile, game or round knowledge.
- `fields`: ordered non-empty array of typed input field definitions. Field keys are unique within the request.
- `recipients`: explicit ordered array of participant identifiers authorized to respond. Entries are returned in table membership order: the host first when included, then ordinary members in join order.
- `response_visibility`: response visibility mode, `hidden_until_reveal` or `host_visible`.
- `status`: generic request lifecycle status: `open`, `closed`, `revealed` or `cancelled`.
- `you`: requester's `participant_id`, `is_recipient` boolean and `responded` boolean.
- `responses`: array aligned with `recipients`, each entry containing `participant_id`, `responded` boolean and `content` which is a JSON object or `null` according to the response visibility rules. The `content` object contains the same keys as `fields`.

Input field definitions are discriminated by explicit field `type`:

- `single_choice`: `{"type":"single_choice","key":"<key>","label":"<label>","options":[{"value":"<value>","label":"<label>"}, ...]}`. Keys and option values match `^[a-z][a-z0-9_]*$` and are at most 64 characters. `label` is a non-empty human-readable string of 1 to 200 characters. An option list contains at least two options with unique values.
- `free_text`: `{"type":"free_text","key":"<key>","label":"<label>","max_length":<integer>}`. `max_length` is a positive integer bounding the submitted string length.

Version 3 defines exactly these two field types. Response content is a JSON object keyed by the field keys. This named typed field model supports a single-choice RPS answer as the simplest case and allows a host-side form such as a character sheet with multiple named fields without the core knowing any game-specific fields or rules. Composite or nested structured field definitions are not defined in version 3; future compatible releases may add field types without changing the existing field meanings or closed/open semantics. Editable persistent character state and document versioning are not assumed.

Participant interaction follows the acceptance principle "take out phone, respond, put it away". A participant opens an authorized self-contained request, reads `title`, `content` and `fields`, submits one response and leaves. No profile selection or configuration, profile loading, game join, unnecessary confirmation screen or waiting screen is required to answer. Clients must not require participants to load profiles or wait for other responses before submitting; reveal and other host operations remain host-side.

Request status lifecycle:

- `open`: accepts responses from explicit recipients according to the field constraints. Collection closure, reveal and cancellation are available.
- `closed`: collection is closed; no further responses are accepted. Responses retain their visibility; reveal and cancellation remain available. Closing an already closed request is idempotent.
- `revealed`: terminal normal completion. Submitted responses are published according to response visibility. Reveal on an already revealed request is idempotent. Collection closure and cancellation are not available.
- `cancelled`: terminal cancellation. No further responses are accepted and hidden response content is never newly disclosed. Cancel on an already cancelled request is idempotent. Reveal and collection closure are not available.

There is no manual participant enrollment per request and no endpoint to modify a request envelope after creation. Recipients are fixed explicitly at creation. Host-side composition defaults to all ordinary table members plus the host only when the host explicitly participates; the host may address a subset for a particular request. The server performs no implicit enrollment.

Generic operations:

1. `POST /api/v3/tables/{table_id}/requests` by the host creates an `open` request and returns `201` with the requester's recipient-specific `RequestView`. The body is `CreateRequestRequest` with `title`, `content`, `fields`, `recipients` and `response_visibility`. `recipients` is a non-empty array of unique current table members and may include or exclude the host. Invalid fields, duplicate keys, duplicate recipient identifiers, non-member recipients or unsupported visibility return `400 invalid_request`. A non-member returns `403 not_a_member`, a non-host member returns `403 not_host`, an unknown table returns `404 not_found` and a closed table returns `409 conflict` with reason `table_closed`. Multiple requests may coexist at one table.
2. `GET /api/v3/tables/{table_id}/requests` by a table member returns a `RequestList` of `RequestSummary` entries in creation order, oldest first. The host sees every request at the table; an ordinary member sees only requests in which the caller is an explicit recipient; a non-recipient member sees an empty list. Summaries contain no response content. Closed tables remain readable.
3. `GET /api/v3/tables/{table_id}/requests/{request_id}` by a reader returns the requester-specific `RequestView`, including for terminal requests and closed tables. A non-recipient ordinary member returns `403 not_a_recipient`; a non-member returns `403 not_a_member`; an unknown request returns `404 not_found`.
4. `POST /api/v3/tables/{table_id}/requests/{request_id}/responses` by an explicit recipient submits the caller's response. The body is `SubmitResponseRequest` with a `content` object. The caller must be an explicit recipient and a current table member; a host who is not a recipient returns `403 not_a_recipient`; a non-member returns `403 not_a_member`. The submitted content must contain exactly the declared field keys with no missing or unknown keys: each `single_choice` value must equal one declared option value and each `free_text` value must be a string of 1 to the declared `max_length` characters. Invalid content returns `400 invalid_request`. Response submission requires an `open` request; any attempt for a `closed`, `revealed` or `cancelled` request, including an identical late retry, returns `409 conflict` with reason `request_state_invalid`. The first accepted response for a recipient is locked for the request. Retrying the identical content while the request is `open` is idempotent and returns `200` with the current `RequestView`. Submitting different content after acceptance returns `409 conflict` with reason `response_locked`. A response is bound to the request and the authenticated participant; it cannot be submitted for another participant. Success returns `200` with the requester-specific `RequestView`.
5. `POST /api/v3/tables/{table_id}/requests/{request_id}/close` by the host closes response collection without changing response visibility or disclosing hidden content. An `open` request transitions to `closed`; a `closed` request is idempotent and returns `200`; a `revealed` or `cancelled` request returns `409 conflict` with reason `request_state_invalid`. Success returns `200` with the requester-specific `RequestView`.
6. `POST /api/v3/tables/{table_id}/requests/{request_id}/reveal` by the host atomically transitions an `open` or `closed` request to terminal `revealed`, stops collection and publishes submitted responses according to the request response visibility. Revealing an already `revealed` request is idempotent and returns `200`. A `cancelled` request returns `409 conflict` with reason `request_state_invalid`. Reveal checks host table authority regardless of recipient status: a non-host recipient or non-recipient member returns `403 not_host`; a non-member returns `403 not_a_member`. The server records submitted response content and does not compute winners, outcomes, scores or other derived data. Success returns `200` with the requester-specific `RequestView`.
7. `POST /api/v3/tables/{table_id}/requests/{request_id}/cancel` by the host transitions an `open` or `closed` request to terminal `cancelled` without disclosing hidden content. Cancelling an already `cancelled` request is idempotent and returns `200`. A `revealed` request returns `409 conflict` with reason `request_state_invalid`. Non-host callers return `403 not_host`; non-members return `403 not_a_member`. Success returns `200` with the requester-specific `RequestView`.

## Response visibility and recipient-specific state

The server filters every request response for the authenticated recipient. The server must never include another response value or hidden state in any response, summary, error or header to a recipient who is not entitled to it. Content may differ per recipient. Atomic transitions commit once so no reader observes a partial state.

`responded` is visible for every recipient entry to all authorized readers in every request status. Response `content` visibility is:

For `hidden_until_reveal`:

| Request status | `content` visibility |
| --- | --- |
| `open` or `closed` | Non-null only on the requester's own entry after the requester submitted; `null` for every other entry, including the host when the host is not the submitter. |
| `revealed` | Revealed for every submitted response to every authorized reader, including an observing host and recipients who did not respond to other entries. |
| `cancelled` | Non-null only on the requester's own entry if the requester submitted; `null` for every other entry, including the host for other participants' entries. Cancellation never discloses hidden content. |

For `host_visible`:

| Request status | `content` visibility |
| --- | --- |
| `open`, `closed` or `cancelled` | Visible to the host for every submitted response; a non-host recipient sees content only on its own entry after submission; every other entry is `null`. Cancellation does not newly disclose content to recipients who could not already see it. |
| `revealed` | Revealed for every submitted response to every authorized reader. |

In particular, a recipient must not learn another recipient's hidden response before explicit reveal, including when every recipient has already submitted. `responded` may be visible without revealing content. Reveal is atomic for all authorized readers: the transition to `revealed` commits once and no reader observes a partially revealed state. Clients discover revealed state by fetching the request view; no server push channel is required. Cancellation reveals no hidden content. Request history, including revealed responses, remains readable by authorized readers after table closure.

Concurrent submissions from different recipients are independent and commit per participant without overwriting another recipient's response. A response racing with collection closure, reveal or cancellation either commits before the transition or is rejected with `409 conflict` and reason `request_state_invalid`; no response is partially visible or lost after acceptance.

## Host-side profile artifacts

Profiles are host-side artifacts or tools loaded by generic host-side profile tooling for composing generic requests. They are outside the wire protocol and separate from request/response semantics: v3 does not define or require a profile retrieval endpoint and defines no profile wire schema; no profile discriminator appears in requests or responses. Storage and loading choices are implementation details: a built-in profile artifact may be loaded from a bundled resource or from persistent storage when justified, and v3 does not require all profile artifacts to be bundled. Servers execute only generic request/response semantics and do not implement profile-specific rules, and participants never load profiles. Version 3 defines no profile upload, update, scripting or billing endpoints.

A host-side profile artifact declares profile identity and declarative content sufficient to compose a generic request:

- `profile_id`: stable opaque profile identity, for example `rock_paper_scissors`.
- `name` and `description`: human-readable host-side summary.
- `builtin`: true for free built-in profiles distributed with the base application.
- `request_template`: declarative `title`, `content`, `fields` and `response_visibility` using the same generic request-content shapes as `CreateRequestRequest`, without recipients and without any profile discriminator.
- `host_participation`: `optional`, `required` or `prohibited`. Generic host-side tooling keeps the host participation control visible in all three states: `optional` is editable and requires an explicit host choice, `required` is checked and disabled, and `prohibited` is unchecked and disabled.
- `host_participation_explanation`: optional human-readable explanation shown with the control, especially when fixed by the profile.
- `minimum_recipients`: positive integer minimum explicit recipients for composition from this profile.

Host-side composition uses the loaded declarative content to build an ordinary `CreateRequestRequest` with explicit recipients and submits it through `POST /api/v3/tables/{table_id}/requests`. The host-side workflow enforces profile constraints such as `minimum_recipients` and `host_participation`; the generic server validates only generic request rules because requests carry no profile identity. Profile identities are opaque; generic tooling must support future profile artifacts from their declarative fields without hardcoding profile-specific composition logic.

## Rock-paper-scissors reference profile

Rock-paper-scissors is the permanent, fully free built-in reference and demonstration profile available in every base deployment, including production. It is not a disposable test fixture and not a game engine feature. Hosts can use it without installing, uploading, configuring or purchasing any profile. Its domain-specific content is extracted into the separate reference profile artifact [`../profiles/rock_paper_scissors.json`](../profiles/rock_paper_scissors.json), loaded by generic host-side profile tooling while preserving the existing working interaction. Storage and loading implementation choices are open: the reference artifact may be supplied as a bundled resource or from persistent storage when justified; v3 requires no profile retrieval endpoint and no profile discriminator. It has no `game_type`, request profile discriminator, round, session or player discriminator in requests or responses, no dedicated game execution endpoint and no game-specific core schema or handler.

The reference profile artifact declarative content is sufficient for composition:

- `profile_id`: `rock_paper_scissors`; `builtin`: `true`.
- `request_template`: self-contained title and content, one `single_choice` field with option values `rock`, `paper` and `scissors`, and `response_visibility: hidden_until_reveal`.
- `host_participation`: `optional`, with an explanation that the host chooses whether to participate as a recipient.
- `minimum_recipients`: `2`.

Reference workflow behavior:

- Recipients are selected explicitly by the host-side workflow from current ordinary table members, defaulting to ordinary members and optionally addressing a subset, with a minimum of two explicit recipients. The host explicitly chooses whether to participate: when participating the host is included in the explicit recipient list and answers under identical rules; when observing the host is not a recipient and retains host authority.
- The host composes an ordinary generic request from the loaded profile artifact's `request_template` and explicit recipients. Participants receive that self-contained request; they never load or know the profile.
- Only explicit recipients may submit. The first accepted choice is locked; an identical retry while open is idempotent and a different choice returns `409 conflict` with reason `response_locked`. Submission never reveals choices automatically.
- Choices remain hidden from every other recipient, including the host, until explicit reveal. Reveal is host-only and atomic, requires host table authority regardless of host recipient status, transitions the request to `revealed`, and shows every submitted choice to all authorized readers. The server does not calculate winners or outcomes.
- Existing generic request views, idempotent response submission and reveal support repeat, reconnect and concurrent recipients without game-specific endpoints or speculative primitives. Ordinary table, invitation and recipient prerequisites remain unchanged.
- Repeated play uses a new generic request at the same table; no game restart or table recreation is required. All requests and choices remain associated with their own request identifiers without cross-request leakage.
- Rock-paper-scissors is free for hosts and participants, including table creation and provisioning. This protocol defines no payment, sponsorship or advertising fields or endpoints, and deployments must not restrict rock-paper-scissors tables or requests through such policies.

## Errors

Error responses use:

```json
{
  "error": {
    "code": "conflict",
    "message": "Human-readable diagnostic",
    "details": {
      "reason": "response_locked"
    }
  }
}
```

`message` is non-normative diagnostic text. Clients must branch on HTTP status, `error.code` and, for conflicts, `error.details.reason`.

`error.code` and `error.details.reason` are open extensible identifier sets. The OpenAPI schemas accept any string matching `^[a-z][a-z0-9_]*$` and document known values; future compatible releases may add codes and reasons without changing existing meanings. Clients must handle unknown codes and reasons safely without misinterpreting them as known success or known conflicts. Whenever `error.code` is `conflict` (HTTP 409), `error.details.reason` is required; the schema enforces this requirement. Unknown detail objects or fields must be ignored.

Known error codes:

| HTTP | `error.code` | Meaning |
| --- | --- | --- |
| 400 | `invalid_request` | Malformed JSON, schema violation, unsupported or invalid field, recipient or response value. |
| 401 | `unauthenticated` | Missing, invalid or expired bearer token. |
| 403 | `not_a_member` | Authenticated principal is not a member of the table. |
| 403 | `not_host` | Host-only operation requested by a non-host member. |
| 403 | `not_a_recipient` | Request addressed by a table member who is not an authorized recipient or reader, or response attempted by a non-recipient. |
| 404 | `not_found` | Unknown table, request, invitation, member or invitation token. |
| 409 | `conflict` | Request conflicts with current state; `error.details.reason` is required. |

Known conflict reasons (`error.details.reason`):

| Reason | Meaning |
| --- | --- |
| `table_closed` | Mutation attempted on a closed table. |
| `request_state_invalid` | Operation is not valid for the current request status, including a response attempt or late retry after collection closure, reveal or cancellation. |
| `response_locked` | Recipient attempted to change an already accepted response. |
| `host_must_close` | Host attempted to leave or remove itself instead of closing the table. |

Error responses must not disclose response content or hidden state to recipients not authorized to observe them.

## Compatibility and version pinning

`GET /api/v3/protocol` is unauthenticated and returns:

```json
{
  "wire_version": 3,
  "contract_version": "3.0.0",
  "field_types": [
    "single_choice",
    "free_text"
  ],
  "response_visibilities": [
    "hidden_until_reveal",
    "host_visible"
  ]
}
```

- `wire_version` is the integer major version of this protocol and matches the `/api/v3` path. A client must verify that the server supports the wire major it implements and fail closed otherwise.
- `contract_version` is a SemVer string identifying the contract release implemented by the server. Clients do not need to match it exactly.
- `field_types` lists the typed input field discriminators supported by the server. Clients must tolerate additional field types in future compatible releases and handle unknown types safely without misinterpreting known fields.
- `response_visibilities` lists supported response visibility modes. Clients must tolerate additional modes in future compatible releases and fail closed for an unknown visibility mode rather than guessing disclosure behavior.

Compatibility rules within wire major version 3:

- Contract releases are backward compatible within the major version: additive response fields (existing clients ignore unknown fields), new endpoints, new input field types, new response visibility modes and new error codes or conflict reasons may be added.
- Existing field meanings, required fields, HTTP statuses, error codes, conflict reasons, collection closure semantics, reveal semantics, cancellation-without-disclosure semantics and the `hidden_until_reveal` and `host_visible` visibility rules do not change. Additive table response fields extend `TableView` without changing existing fields; existing clients that ignore unknown fields remain compatible.
- Adding an input field type extends the field type discriminator set without adding mandatory game-specific or profile-specific fields to generic table or request schemas and without changing existing single-choice or free-text semantics.
- Host-side profile artifacts are outside the wire protocol; adding a profile artifact must not add any profile discriminator to requests or responses and must not change request semantics. Generic host-side tooling composes requests from declarative artifact content.
- Error code and conflict reason identifiers are open extensible sets accepted by the schemas; clients must handle unknown codes and reasons safely using HTTP status and known semantics.
- Clients and servers ignore unknown object fields and treat unknown error codes, conflict reasons, future field types and host-side profiles safely without corrupting known behavior. An unknown request field type must not be silently interpreted as a known type.
- Breaking changes require a new wire major version (`/api/v4`) and a new contract major release.

The `/api` namespace reservation and `/api/v3` path prefix are handled as a compatibility-affecting change under the existing release policy and require coordinated client, server and ingress rollout; no specific contract release version number is assumed in advance.

## Migration from wire version 2

Wire version 3 is a breaking major release served under `/api/v3`. It does not silently redefine version 2. Version 1 and version 2 remain unchanged in their prior contract releases and paths (`/v1`, `/v2`). Implementations migrating to v3 must map or migrate persisted game sessions to generic requests and responses before serving v3 state; game-specific fields become generic named request fields and responses. The v2 `game_type`, player, round and session concepts are not carried into v3 wire schemas. The rock-paper-scissors host workflow becomes the permanent free reference host-side profile loaded from its separate artifact through generic tooling over generic requests, preserving explicit host participation, automatic inclusion of ordinary members by default, minimum two recipients, hidden choices until explicit host reveal and no computed winners. Version 3 requires no profile retrieval endpoint and adds no profile discriminator or profile wire schema; implementations need not add profile retrieval API or persistence solely for built-in RPS. Storage and loading of the reference artifact are implementation choices, and servers must not implement profile-specific rules. Client implementations load the reference artifact through generic host-side profile tooling rather than hardcoding the workflow. Existing v2 implementation tickets for game-specific core endpoints are superseded by this direction.

The contract repository publishes version tags and GitHub Releases through the existing semantic release workflow. Server and client consumers pin an exact contract release independently; they coordinate through the wire major version and do not need to consume the same contract patch or minor release.

## Executable validation fixtures

Fixtures are JSON data consumed by [`../scripts/validate_fixtures.py`](../scripts/validate_fixtures.py), which validates every request and response payload against the OpenAPI component schemas, verifies the table/request schema separation, validates the RPS reference profile artifact against generic request-content schemas, checks open error compatibility, and checks protocol invariants:

- [`../fixtures/rps_reference_workflow.json`](../fixtures/rps_reference_workflow.json): permanent rock-paper-scissors reference profile composition over generic requests covering table creation, invitation, joining, minimum two recipients, explicit host participation as recipient and as observer, hidden choices for recipients and non-recipient host, all recipients submitted without reveal, rejection of unauthorized response and reveal, atomic explicit host reveal, reconnect, repeat consecutive requests at the same table and no cross-request leakage.
- [`../fixtures/manual_requests.json`](../fixtures/manual_requests.json): manually composed single-choice and free-text requests, idempotent response retry, locked response rejection, stale late retry rejection, collection closure separate from reveal, cancellation without disclosure, host as recipient under identical rules, host as non-recipient observer, unauthorized response and reveal rejection, reconnect and table closure.
- [`../fixtures/character_sheet_form.json`](../fixtures/character_sheet_form.json): named typed fields composing a structured character-sheet-like form without game-specific core knowledge, host-visible response retrieval without manual reconciliation, reconnection, multiple named fields and explicit distinction from editable persistent state or versioning.
- [`../fixtures/membership_and_errors.json`](../fixtures/membership_and_errors.json): invitation revocation, membership leave and removal, invalid input, invalid recipients, unsupported field type, unknown resources, authentication errors and table closure.
- [`../fixtures/table_naming.json`](../fixtures/table_naming.json): default table name, host-only rename, validation errors, idempotent rename, unchanged public identifier, duplicate names, preserved name after close and `table_closed` rejection.
- [`../fixtures/table_listing.json`](../fixtures/table_listing.json): authenticated `GET /api/v3/tables` for host, member and unrelated users, creation-order listing, empty list, authentication error, leave and close exclusion and table isolation.

Run the validation script from the repository root:

```sh
python3 scripts/validate_fixtures.py
```

The script exits non-zero if schemas, fixture payloads, structural separation, reference profile artifact checks, unknown-error compatibility, table naming or listing behavior, request lifecycle, visibility rules, host participation cases, atomic reveal, cancellation without disclosure, reconnect, consecutive requests, cross-request leakage, late retry or required coverage checks fail.
