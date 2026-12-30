# Symposion foundations

## Purpose

Symposion provides digital tables for people playing together in person. It is a transport for human decisions, not a game engine. It asks people what they decided and records who answered, without encoding the rules of any particular game. Chat, voice, matchmaking, rankings, engagement mechanics and game-specific computation are outside the initial scope.

## Components

- [Contract](https://github.com/disafronov/symposion-contract): independently versioned normative specification of externally observable behavior and interoperability. It is not a shared implementation library.
- [Server](https://github.com/disafronov/symposion-server): authoritative table, request and response state, identity integration and access control. It enforces the generic contract and does not implement game rules, retrieve profiles or execute profiles.
- [Client](https://github.com/disafronov/symposion-client): presents authorized state, loads bundled host-side profile artifacts in generic host-side tooling to compose requests, submits user intentions and renders self-contained requests. It does not determine authoritative outcomes.

Client and server are independently deployed containerized services. The contract is independently released. Both implementations must conform to a compatible contract version as defined under [Versioning and compatibility](#versioning-and-compatibility).

The current interoperable wire contract is specified in [protocol/PROTOCOL.md](protocol/PROTOCOL.md), with machine-readable OpenAPI 3.1 schemas in [protocol/openapi.json](protocol/openapi.json) and executable validation fixtures in [fixtures/](fixtures/).

## Domain boundaries

A table is a game-independent session of shared presence for a group of people. Its identity persists as participants join or leave and as requests are created, completed or cancelled. A table is not an instance of, or bound to, any particular game or profile. A table has an editable display name separate from its immutable public table identifier; renaming does not change table identity.

The wire contract consists of two protocol layers:

1. The **table contract** defines identity boundaries, host authority, membership, invitations and table lifetime.
2. The **generic request/response contract** defines request identity, explicit authorized recipients, self-contained content, typed input fields, response visibility, collection lifecycle and recipient-specific views.

Host-side profile tooling is outside the wire protocol and composes generic requests. Profiles are separate bundled host-side profile artifacts, such as the built-in rock-paper-scissors artifact, loaded by generic host-side profile tooling. They are not request discriminators and are separate from request/response semantics. The wire contract defines no profile retrieval API, no database persistence and no wire schema solely for built-in profiles. Participants never load or retrieve profiles and receive self-contained recipient-specific requests without needing profile, game or round knowledge.

A profile artifact supplies declarative content sufficient to compose a request template, host participation capability and minimum recipient constraint; the host-side workflow applies those constraints and creates an ordinary generic request with explicit recipients. Servers do not execute profiles, and requests carry no mandatory or optional profile discriminator.

A request is the generic unit of a question or decision collection at a table. It names an explicit set of authorized recipients, carries self-contained content and typed input constraints, and collects at most one response per recipient. A response is bound to its request and to the authenticated participant who submitted it. There is no mandatory game, session, player or profile discriminator in any request, response or generic view.

No manual participant enrollment per request exists: there is no endpoint to add or remove recipients after a request is created, and no separate join step. Host-side composition defaults to including all ordinary table members as recipients and allows the host to address a subset for a particular request. Ordinary table membership implies eligibility for default participation; leaving the table removes eligibility for future requests. The host may be an explicit recipient and then answers under exactly the same rules as every other recipient.

The table and generic request contract must not encode game-specific rules, choices, player counts, roles, turns, rounds, teams or victory conditions. Each profile composes ordinary generic requests with its own host-side content and input fields. The platform must not constrain which games can be represented; this does not require a universal game engine, DSL, scripting runtime or implementation of every game.

The generic input model defines named typed fields. Version 3 starts with single-choice and free-text fields, and the response is a JSON object keyed by the declared field keys. This supports a structured document such as a character-sheet form without the core knowing any D&D fields or rules: a host composes a form with named fields, each participant submits their own structured response bound to the authenticated participant and request, and the host retrieves responses without manual reconciliation, including after reconnect. Composite or nested structured field types and a full character-sheet user interface are not defined in version 3; they are future compatible additions to the field type set. Editable persistent character state and document versioning are not assumed and remain to be specified.

A host manages the table and the request lifecycle, not the participants' answers. A host remains host regardless of recipient status. Clients display the host member marker as `[Host]` in member lists; the marker is presentation only and does not create a new role, change authority or grant response privileges. Host table authority permits creating requests, closing collection, revealing responses and cancelling requests. It never permits submitting a response unless the host is an explicit recipient and never bypasses the request's response visibility mode: under `hidden_until_reveal` a host sees submission status but not hidden response content before reveal, whether the host is a recipient or an observer, while under `host_visible` the host may read submitted content as defined by that mode. When the host is an explicit recipient, the host answers under the same validation, locking and visibility rules as other recipients.

Responses express submissions; the server validates them against identity, table membership, explicit recipient authorization, request status and the declared input fields. State exposed to each participant respects response visibility and may differ per recipient. Collection closure, reveal and cancellation are distinct operations: closing stops further responses without disclosing hidden content, reveal atomically publishes submitted responses to authorized readers, and cancellation terminates a request without disclosing hidden content. No cross-request response leakage is permitted.

The participant interaction acceptance principle is "take out phone, respond, put it away". Participant interactions must stay self-contained: a participant opens an authorized request, reads its title, content and typed fields, submits one response and leaves. No profile selection or configuration, game join, unnecessary confirmation screen or waiting screen is required to answer. Clients must not require participants to load profiles or wait for other participants before submitting; reveal and other host operations remain host-side.

Table management and request composition are distinct logical interfaces, not necessarily distinct services. Table invitations may be represented as links or QR codes. Displaying an invitation on a shared screen is optional and requires no dedicated display client.

## Identity and access

Authentication and authorization integrations must not dictate the domain model. Telegram is an initial external integration, not a prerequisite of the core protocol. Provider-specific credentials and identifiers belong at the integration boundary. Symposion determines table and request permissions and uses provider-independent participant identifiers in the protocol.

## Participation and pricing

Participants participate free of charge. All built-in profiles, manual request composition and table creation remain free. Custom profile upload or use is a planned paid extension only; it must never restrict ordinary participation, manual composition or built-in profile functionality. Table provisioning may have a separate access policy for non-reference deployments, but funding does not grant answer privileges or bypass visibility. Pricing, quotas, billing, profile marketplace and payment implementation are deferred, and the protocol defines no payment, sponsorship or advertising fields.

## Permanent free rock-paper-scissors bundled profile

Rock-paper-scissors is a permanent, fully free built-in host-side profile for both hosts and participants. It is not a game engine feature and has no game-specific core handler or request discriminator. It is a separate bundled built-in profile artifact, for example [`profiles/rock_paper_scissors.json`](profiles/rock_paper_scissors.json), loaded by generic host-side profile tooling. It is not persisted through a profile retrieval API or server database schema and does not hardcode client composition. The resulting request is an ordinary generic request, and every subsequent response, reveal and repeat request uses exactly the same generic API used for manually composed questions. The built-in profile remains part of every base application distribution, including production.

The reference workflow preserves the following behavior through generic requests:

- The host-side workflow obtains recipients from current ordinary table members by default and requires at least two explicit recipients. The host explicitly chooses whether to participate; the host is included as a recipient when participating and excluded when observing. The host may address a subset of ordinary members for a particular request only while satisfying the minimum of two recipients.
- Each recipient receives a self-contained request asking for one choice among rock, paper or scissors. The request uses the generic named-field input model and hidden-until-reveal response visibility.
- Submitted choices remain private to their submitter and must not be exposed to any other recipient, including the host, before explicit reveal. Submission does not automatically reveal choices or complete the request.
- The host explicitly reveals choices in a single atomic generic reveal operation visible to all authorized readers, whether the host participated as a recipient or remained an observer. The server records submitted choices and does not calculate winners or outcomes.
- Repeated requests at the same table require no game restart or table recreation. Each repeated request is a new generic request at the same table.

The reference scenario must exercise table creation, invitation, joining, host-side composition from the bundled profile artifact, authorized state, at least two recipients, all recipients submitted without reveal, rejection of unauthorized response and reveal, explicit host reveal, reconnection and repeated requests at the same table.

Automated end-to-end and post-deployment checks should exercise this scenario through the ordinary generic interfaces, using isolated test sessions.

## Versioning and compatibility

The contract repository is independently released through the existing semantic release workflow. Consumers pin an exact contract release independently; consumers do not have to share the same contract release version.

The `/api` path namespace is reserved for all application HTTP API routes independently of the wire version. The wire protocol major version is part of the endpoint path beneath that namespace (`/api/v3` for the current wire major version) and is advertised by the server. Operational `/healthz` and `/readyz` endpoints remain at the server root outside `/api`, and the existing Telegram authentication integration route `/api/v1/auth/telegram` is preserved under `/api`. Moving the versioned wire endpoints under `/api` is a compatibility-affecting path change handled under the existing release policy with coordinated client, server and ingress rollout; no specific release version number is assumed here. Wire version 3 replaces the mandatory table -> game -> game-specific action hierarchy with the table -> request -> response contract as part of the breaking 3.0.0 release; wire versions 1 and 2 remain unchanged in their prior releases and are not silently redefined. Server storage must migrate or map previously persisted game data before serving v3 state; the wire contract adds no profile retrieval API, profile database persistence or profile wire schema. Within one wire major version, contract releases are backward compatible: optional fields, endpoints, field types, response visibility modes, error codes or conflict reasons may be added, but existing field meanings, required fields, status codes and documented error semantics do not change. Error code and conflict reason identifiers are open extensible sets accepted by the schemas; a conflict requires a reason. Host-side bundled profiles are outside the wire contract and do not add request discriminators. Breaking changes require a new wire major version and a new contract major release.

Clients and servers must ignore unknown JSON object fields, must not depend on object field ordering, and must handle future field types, bundled profiles and unknown error codes without misinterpreting them. A server and client that do not share a supported wire major version must not interoperate and must fail closed rather than silently guessing compatibility. Within wire major version 3, the request response visibility, collection closure, atomic reveal and cancellation-without-disclosure semantics defined by the contract do not change.

## Deferred decisions

Implementation languages, persistence, resource limits, deployment configuration and future wire protocol major versions remain to be specified. The current wire protocol transport, schemas, table lifecycle transitions and generic request/response semantics are defined in [protocol/PROTOCOL.md](protocol/PROTOCOL.md). This document establishes semantic boundaries; the linked protocol defines the interoperable realization.

Explicitly deferred policy and feature decisions include: composite and nested structured document field types and their user interface, editable versus immutable persistent character state, document versioning, Lua or JavaScript as a future host-side scripting environment (not chosen and not required for this milestone), custom profile upload/update/use, profile marketplace, billing and a catalog of additional games. Version 3 defines no profile retrieval API, profile database persistence, profile wire schema, upload, update, execution or billing endpoints; built-in profiles are separate bundled host-side artifacts outside the wire contract. None of these may require game-specific core handlers; missing primitives must be justified by concrete real-world profile use cases and added generically to the platform.
