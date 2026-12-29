# Symposion foundations

## Purpose

Symposion provides digital tables for people playing together in person. It automates game mechanics where useful, not social interaction. Chat, voice, matchmaking, rankings and engagement mechanics are outside the initial scope.

## Components

- [Contract](https://github.com/disafronov/symposion-contract): independently versioned normative specification of externally observable behavior and interoperability. It is not a shared implementation library.
- [Server](https://github.com/disafronov/symposion-server): authoritative table and game state, rule enforcement, identity integration and access control.
- [Client](https://github.com/disafronov/symposion-client): presents authorized state and submits user intentions. It does not determine authoritative outcomes.

Client and server are independently deployed containerized services. The contract is independently released. Both implementations must conform to a compatible contract version as defined under [Versioning and compatibility](#versioning-and-compatibility).

The first interoperable wire contract is specified in [protocol/PROTOCOL.md](protocol/PROTOCOL.md), with machine-readable OpenAPI 3.1 schemas in [protocol/openapi.json](protocol/openapi.json) and executable validation fixtures in [fixtures/](fixtures/).

## Domain boundaries

A table is a game-independent session of shared presence for a group of people. Its identity persists as participants join or leave and as games change. A table is not an instance of, or bound to, any particular game. A table has an editable display name separate from its immutable public table identifier; renaming does not change table identity.

A game session is an instance of a game within the context of a table, with its own lifecycle and game-defined participation requirements. Participants can play different games at the same table without recreating it. Completing a game does not inherently close the table.

The table contract must not encode game-specific rules, player counts, roles, turns, rounds, teams or victory conditions. Each game defines its own participation requirements, actions and rules. The table abstraction must not constrain which games can be supported; this does not require a universal game engine or implementation of every game.

The wire contract separates three layers within this repository: the table contract (identity, host, membership, invitations and table lifetime), the generic game-session contract (game identity and type, participation and generic lifecycle) and game-type-specific contracts (actions, state, visibility and game-specific operations such as rock-paper-scissors reveal). A small explicit `game_type` discriminator selects game-specific schemas. Generic session and player schemas contain no mandatory game-specific fields; adding a game type must not change table semantics, existing rock-paper-scissors semantics or generic required fields.

An ordinary table member is a user participating at a table. Table membership implies game participation: when the host starts a game, all ordinary table members are automatically enrolled as game players in that game without a manual join step. An ordinary member cannot opt out of participation while remaining at the table; leaving the table is the opt-out. The host may participate as an ordinary player if the selected game's rules permit, or remain an observer where permitted; the game type exposes whether host participation is optional, required or prohibited. A table participant who is not a player of a game session is an observer of that session: they may receive recipient-specific state allowed by the game's visibility rules, but they cannot submit game actions.

A host manages the table, not the game rules or player choices. A host remains host regardless of player participation, and chooses participation explicitly when starting a game. Clients display the host member marker as `[Host]` in member lists; the marker is presentation only and does not create a new role or change authority. When participating, the host is a game player under exactly the same game rules as other players; otherwise the host is an observer. Table management authority is independent of game participation role: an observing host retains host-only table and game-type operations such as rock-paper-scissors reveal, while table authority does not grant game action privileges or alter player choices, visibility or reveal state.

Game actions express intentions; the server validates them against identity, permissions, current state and game rules. State exposed to each participant must respect the information visibility rules of the game and may differ per recipient.

Table management and gameplay are distinct logical interfaces, not necessarily distinct services. Table invitations may be represented as links or QR codes. Displaying an invitation on a shared screen is optional and requires no dedicated display client.

## Identity and access

Authentication and authorization integrations must not dictate the domain model. Telegram is an initial external integration, not a prerequisite of the core protocol. Provider-specific credentials and identifiers belong at the integration boundary. Symposion determines table and game permissions and uses provider-independent participant identifiers in the protocol.

Participants play free of charge. Table provisioning may have a separate access policy, including paid host access and sponsor-funded capacity for non-reference deployments. Funding does not grant gameplay privileges. Pricing, quotas and payment implementation are deferred, and no such policy may restrict rock-paper-scissors.

## Permanent reference game

Rock-paper-scissors is a permanent, fully free game for both hosts and participants, without payment, sponsorship or advertising requirements. Table provisioning for rock-paper-scissors is free in every deployment, including production: paid host access, sponsor-funded capacity restrictions, advertising and sponsorship must not apply to rock-paper-scissors tables or gameplay. It must remain part of every deployment, including production, and use the same contract and runtime path as other games. It is a real user-facing game, not a test-only bypass.

A rock-paper-scissors game supports two or more game players with no fixed maximum; all ordinary table members are automatically enrolled as players when the host starts a game, and the host may explicitly participate as one of them under the same rules or remain an observer. Each game player independently submits rock, paper or scissors. Submitted choices remain private to their submitter and must not be exposed to any other recipient before reveal. Submission does not automatically reveal choices or complete the game. The host explicitly reveals choices in a single atomic state transition visible to all authorized table members, whether the host is a player or an observer; the server records submitted choices and does not calculate winners or outcomes. The reference scenario must exercise table creation, invitation, joining, authorized state, three or more players, all players submitted without reveal, rejection of unauthorized reveal, explicit host reveal, reconnection and repeat play.

Automated end-to-end and post-deployment checks should exercise this scenario through the ordinary interfaces, using isolated test sessions.

## Versioning and compatibility

The contract repository is independently released through the existing semantic release workflow. Consumers pin an exact contract release independently; consumers do not have to share the same contract release version.

The wire protocol major version is part of the endpoint path (`/v2` for the current wire major version) and is advertised by the server. Wire version 2 replaces organizer terminology with host terminology in roles and wire identifiers (`host`, `host_id`, `host_participates`, `host_participation`, `not_host`, `host_must_close`) as part of the breaking v2.0.0 release; v1 remains unchanged at `/v1`. Server storage must migrate or map previously persisted organizer fields and role values before serving v2 state. Within one wire major version, contract releases are backward compatible: optional fields, endpoints, game types, actions and error codes or conflict reasons may be added, but existing field meanings, required fields, status codes and documented error semantics do not change. Error code and conflict reason identifiers are open extensible sets accepted by the schemas; a conflict requires a reason. Breaking changes require a new wire major version and a new contract major release.

Clients and servers must ignore unknown JSON object fields, must not depend on object field ordering, and must handle future game types and unknown error codes without misinterpreting them. A server and client that do not share a supported wire major version must not interoperate and must fail closed rather than silently guessing compatibility. Within a wire major version, the rock-paper-scissors visibility and reveal semantics defined by the contract do not change.

## Deferred decisions

Implementation languages, persistence, resource limits, deployment configuration and future wire protocol major versions remain to be specified. The first wire protocol transport, schemas, table lifecycle transitions and RPS semantics are defined in [protocol/PROTOCOL.md](protocol/PROTOCOL.md). This document establishes semantic boundaries; the linked protocol defines the first interoperable realization.
