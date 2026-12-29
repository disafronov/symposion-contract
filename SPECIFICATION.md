# Symposion foundations

## Purpose

Symposion facilitates in-person human interactions, not exclusively games. Hosts control content and organization at their tables, and Symposion is a transport for human decisions, not a game engine. It asks people what they decided and records who answered, without encoding the rules of any particular game. Chat, voice, matchmaking, rankings, engagement mechanics and game-specific computation are outside the initial scope.

## Components

- [Contract](https://github.com/disafronov/symposion-contract): independently versioned normative specification of externally observable behavior and interoperability. It is not a shared implementation library.
- [Server](https://github.com/disafronov/symposion-server): authoritative table, request and response state, identity integration and access control. It enforces the generic contract and does not implement game rules or execute profile-specific rules.
- [Client](https://github.com/disafronov/symposion-client): presents authorized state, loads host-side profile artifacts in generic host-side tooling to compose requests, submits user intentions and renders self-contained requests. It does not determine authoritative outcomes.

Client and server are independently deployed containerized services. The contract is independently released. Both implementations must conform to a compatible contract version as defined under [Versioning and compatibility](#versioning-and-compatibility).

The current interoperable wire contract is specified in [protocol/PROTOCOL.md](protocol/PROTOCOL.md), with machine-readable OpenAPI 3.1 schemas in [protocol/openapi.json](protocol/openapi.json) and executable validation fixtures in [fixtures/](fixtures/).

This document specifies normative externally observable behavior and permanent availability guarantees. It does not prescribe implementation or storage choices: languages, persistence technology, deployment configuration, whether host-side profile artifacts are loaded from bundled resources or from persistent storage when justified, and internal data structures remain implementation choices unless they affect observable interoperability or availability guarantees.

## Domain boundaries

A table is a game-independent session of shared presence for a group of people. Its identity persists as participants join or leave and as requests are created, completed or cancelled. A table is not an instance of, or bound to, any particular game or profile. A table has an editable display name separate from its immutable public table identifier; renaming does not change table identity.

The wire contract consists of two protocol layers:

1. The **table contract** defines identity boundaries, host authority, membership, invitations and table lifetime.
2. The **generic request/response contract** defines request identity, explicit authorized recipients, self-contained content, typed input fields, response visibility, collection lifecycle and recipient-specific views.

Host-side profile tooling is outside the wire protocol and composes generic requests. Profiles are host-side artifacts or tools separate from request/response semantics. The wire contract does not define or require a profile retrieval endpoint and places no profile discriminator in requests or responses. It does not require all profile artifacts to be bundled; implementations may load built-in profile artifacts from bundled resources or from persistent storage when justified. Participants never load profiles and receive self-contained recipient-specific requests without needing profile, game or round knowledge.

The permanent free built-in rock-paper-scissors reference profile is a real demonstration application and reference profile available in every base deployment, usable by hosts without installing, uploading, configuring or purchasing any profile. It is not a disposable test fixture. Its domain-specific content is extracted into the separate reference profile artifact [`profiles/rock_paper_scissors.json`](profiles/rock_paper_scissors.json), loaded by generic host-side profile tooling while preserving generic request/response execution and ordinary table, invitation and recipient prerequisites.

A profile artifact supplies declarative content sufficient to compose a request template, host participation capability and minimum recipient constraint; the host-side workflow applies those constraints and creates an ordinary generic request with explicit recipients. Servers execute only generic request/response semantics and do not implement profile-specific rules, and requests carry no mandatory or optional profile discriminator.

A request is the generic unit of a question or decision collection at a table. It names an explicit set of authorized recipients, carries self-contained content and typed input constraints, and collects at most one response per recipient. A response is bound to its request and to the authenticated participant who submitted it. There is no mandatory game, session, player or profile discriminator in any request, response or generic view.

No manual participant enrollment per request exists: there is no endpoint to add or remove recipients after a request is created, and no separate join step. Host-side composition defaults to including all ordinary table members as recipients and allows the host to address a subset for a particular request. Ordinary table membership implies eligibility for default participation; leaving the table removes eligibility for future requests. The host may be an explicit recipient and then answers under exactly the same rules as every other recipient.

The table and generic request contract must not encode game-specific rules, choices, player counts, roles, turns, rounds, teams or victory conditions. Each profile composes ordinary generic requests with its own host-side content and input fields. The platform must not constrain which interactions or decisions can be represented; hosts control content and organization. This does not require a universal game engine, DSL, scripting runtime or implementation of every game.

The generic input model defines named typed fields. Version 3 starts with single-choice and free-text fields, and the response is a JSON object keyed by the declared field keys. This supports a structured document such as a character-sheet form without the core knowing any D&D fields or rules: a host composes a form with named fields, each participant submits their own structured response bound to the authenticated participant and request, and the host retrieves responses without manual reconciliation, including after reconnect. Composite or nested structured field types and a full character-sheet user interface are not defined in version 3; they are future compatible additions to the field type set. Editable persistent character state and document versioning are not assumed and remain to be specified.

A host manages the table and the request lifecycle, not the participants' answers. A host remains host regardless of recipient status. Clients display the host member marker as `[Host]` in member lists; the marker is presentation only and does not create a new role, change authority or grant response privileges. Host table authority permits creating requests, closing collection, revealing responses and cancelling requests. It never permits submitting a response unless the host is an explicit recipient and never bypasses the request's response visibility mode: under `hidden_until_reveal` a host sees submission status but not hidden response content before reveal, whether the host is a recipient or an observer, while under `host_visible` the host may read submitted content as defined by that mode. When the host is an explicit recipient, the host answers under the same validation, locking and visibility rules as other recipients.

Responses express submissions; the server validates them against identity, table membership, explicit recipient authorization, request status and the declared input fields. State exposed to each participant respects response visibility and may differ per recipient. Collection closure, reveal and cancellation are distinct operations: closing stops further responses without disclosing hidden content, reveal atomically publishes submitted responses to authorized readers, and cancellation terminates a request without disclosing hidden content. No cross-request response leakage is permitted. Concurrent submissions from multiple recipients are independent and request transitions are atomic with respect to response submission.

The participant interaction acceptance principle is "take out phone, respond, put it away". Participant interactions must stay self-contained: a participant opens an authorized request, reads its title, content and typed fields, submits one response and leaves. No profile selection or configuration, game join, unnecessary confirmation screen or waiting screen is required to answer. Clients must not require participants to load profiles or wait for other participants before submitting; reveal and other host operations remain host-side.

Table management and request composition are distinct logical interfaces, not necessarily distinct services. Table invitations may be represented as links or QR codes. Displaying an invitation on a shared screen is optional and requires no dedicated display client.

## Identity and access

Authentication and authorization integrations must not dictate the domain model. Telegram is an initial external integration, not a prerequisite of the core protocol. Provider-specific credentials and identifiers belong at the integration boundary. Symposion determines table and request permissions and uses provider-independent participant identifiers in the protocol.

## Participation and pricing

Participants participate free of charge. Built-in profiles, manual request composition and table creation are free in general in every deployment, including rock-paper-scissors and non-game interactions; the protocol defines no payment, sponsorship or advertising fields. Custom profile upload or use is a planned paid extension only; it must never restrict ordinary participation, manual composition, built-in profile functionality or table creation. Funding never grants response privileges or bypasses visibility. Pricing, quotas, billing, profile marketplace and payment implementation are deferred.

## Permanent free rock-paper-scissors reference profile

Rock-paper-scissors is the permanent, fully free built-in reference and demonstration profile available in every base deployment, including production. It is not a disposable test fixture and not a game engine feature; it has no game-specific core handler or request discriminator. Hosts can use it without installing, uploading, configuring or purchasing any profile. Its domain-specific content is extracted into the separate reference profile artifact [`profiles/rock_paper_scissors.json`](profiles/rock_paper_scissors.json), loaded by generic host-side profile tooling while preserving the existing working interaction and generic request/response execution. Storage and loading implementation choices are open: the artifact may be supplied as a bundled resource or from persistent storage when justified; the wire contract requires no profile retrieval endpoint and no profile discriminator. The resulting request is an ordinary generic request, and every subsequent response, reveal, reconnect and repeat request uses exactly the same generic API used for manually composed questions. Ordinary table, invitation and recipient prerequisites remain unchanged, and existing generic interfaces support repeat, reconnect and concurrent recipients without game-specific endpoints or speculative primitives.

The reference workflow preserves the following behavior through generic requests:

- The host-side workflow obtains recipients from current ordinary table members by default and requires at least two explicit recipients. The host explicitly chooses whether to participate; the host is included as a recipient when participating and excluded when observing. The host may address a subset of ordinary members for a particular request only while satisfying the minimum of two recipients.
- Each recipient receives a self-contained request asking for one choice among rock, paper or scissors. The request uses the generic named-field input model and hidden-until-reveal response visibility.
- Submitted choices remain private to their submitter and must not be exposed to any other recipient, including the host, before explicit reveal. Submission does not automatically reveal choices or complete the request.
- The host explicitly reveals choices in a single atomic generic reveal operation visible to all authorized readers, whether the host participated as a recipient or remained an observer. The server records submitted choices and does not calculate winners or outcomes.
- Repeated requests at the same table require no game restart or table recreation. Each repeated request is a new generic request at the same table.

The reference scenario must exercise table creation, invitation, joining, host-side composition using the reference profile artifact, authorized state, at least two recipients, all recipients submitted without reveal, rejection of unauthorized response and reveal, explicit host reveal, reconnection and repeated requests at the same table.

Automated end-to-end and post-deployment checks should exercise this scenario through the ordinary generic interfaces, using isolated test sessions.

## Versioning and compatibility

The contract repository is independently released through the existing semantic release workflow. Consumers pin an exact contract release independently; consumers do not have to share the same contract release version.

The wire protocol major version is part of the endpoint path (`/v3` for the current wire major version) and is advertised by the server. Wire version 3 replaces the mandatory table -> game -> game-specific action hierarchy with the table -> request -> response contract as part of the breaking 3.0.0 release; wire versions 1 and 2 remain unchanged in their prior releases and are not silently redefined. Server storage must migrate or map previously persisted game data before serving v3 state. The wire contract requires no profile retrieval endpoint, defines no profile wire schema and adds no profile discriminator; profile artifact storage and loading remain implementation choices. Within one wire major version, contract releases are backward compatible: optional fields, endpoints, field types, response visibility modes, error codes or conflict reasons may be added, but existing field meanings, required fields, status codes and documented error semantics do not change. Error code and conflict reason identifiers are open extensible sets accepted by the schemas; a conflict requires a reason. Host-side profiles are outside request/response wire and do not add request discriminators. Breaking changes require a new wire major version and a new contract major release.

Clients and servers must ignore unknown JSON object fields, must not depend on object field ordering, and must handle future field types, host-side profiles and unknown error codes without misinterpreting them. A server and client that do not share a supported wire major version must not interoperate and must fail closed rather than silently guessing compatibility. Within wire major version 3, the request response visibility, collection closure, atomic reveal and cancellation-without-disclosure semantics defined by the contract do not change.

## Deferred decisions

Implementation languages, persistence, resource limits, deployment configuration and future wire protocol major versions remain to be specified. The current wire protocol transport, schemas, table lifecycle transitions and generic request/response semantics are defined in [protocol/PROTOCOL.md](protocol/PROTOCOL.md). This document establishes semantic boundaries; the linked protocol defines the interoperable realization.

Explicitly deferred policy and feature decisions include: composite and nested structured document field types and their user interface, editable versus immutable persistent character state, document versioning, Lua or JavaScript as a future host-side scripting environment (not chosen and not required for this milestone), custom profile upload/update/use, profile marketplace, billing and a catalog of additional games. Version 3 does not define or require a profile retrieval endpoint and defines no profile wire schema; storage and loading of host-side profile artifacts remain implementation choices. Version 3 defines no profile upload, update, execution or billing endpoints; the reference built-in profile is a separate host-side artifact outside the wire contract. None of these may require game-specific core handlers; missing primitives must be justified by concrete real-world profile use cases and added generically to the platform.
