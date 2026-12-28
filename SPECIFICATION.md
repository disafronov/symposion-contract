# Symposion foundations

## Purpose

Symposion provides digital tables for people playing together in person. It automates game mechanics where useful, not social interaction. Chat, voice, matchmaking, rankings and engagement mechanics are outside the initial scope.

## Components

- [Contract](https://github.com/disafronov/symposion-contract): independently versioned normative specification of externally observable behavior and interoperability. It is not a shared implementation library.
- [Server](https://github.com/disafronov/symposion-server): authoritative table and game state, rule enforcement, identity integration and access control.
- [Client](https://github.com/disafronov/symposion-client): presents authorized state and submits user intentions. It does not determine authoritative outcomes.

Client and server are independently deployed containerized services. The contract is independently released. Both implementations must conform to a compatible contract version.

## Domain boundaries

A table is a game-independent session of shared presence for a group of people. Its identity persists as participants join or leave and as games change. A table is not an instance of, or bound to, any particular game.

A game session is an instance of a game within the context of a table, with its own lifecycle. Participants can play different games at the same table without recreating it. Completing a game does not inherently close the table.

The table contract must not encode game-specific rules, player counts, roles, turns, rounds, teams or victory conditions. Each game defines its own participation requirements, actions and rules. The table abstraction must not constrain which games can be supported; this does not require a universal game engine or implementation of every game.

A participant is a user participating at a table. An organizer manages the table, not the game rules or outcomes. An organizer may participate under exactly the same game rules as other players.

Game actions express intentions; the server validates them against identity, permissions, current state and game rules. State exposed to each participant must respect the information visibility rules of the game.

Table management and gameplay are distinct logical interfaces, not necessarily distinct services. Table invitations may be represented as links or QR codes. Displaying an invitation on a shared screen is optional and requires no dedicated display client.

## Identity and access

Authentication and authorization integrations must not dictate the domain model. Telegram is an initial external integration, not a prerequisite of the core protocol. Provider-specific credentials and identifiers belong at the integration boundary. Symposion determines table and game permissions.

Participants play free of charge. Table provisioning may have a separate access policy, including paid organizer access and sponsor-funded capacity. Funding does not grant gameplay privileges. Pricing, quotas and payment implementation are deferred.

## Permanent reference game

Rock-paper-scissors is a permanent, fully free game for both organizers and participants, without payment, sponsorship or advertising requirements. It must remain part of every deployment, including production, and use the same contract and runtime path as other games. It is a real user-facing game, not a test-only bypass.

Two players independently submit rock, paper or scissors. Neither receives the other's choice before resolution. The server determines the outcome using standard rules, including draws. The reference scenario must exercise table creation, invitation, joining, authorized state, action submission, resolution, reconnection and repeat play.

Automated end-to-end and post-deployment checks should exercise this scenario through the ordinary interfaces, using isolated test sessions.

## Deferred decisions

Wire protocol, transport, schemas, implementation languages, persistence, resource limits, exact table lifecycle transitions and deployment configuration remain to be specified. This document establishes semantic boundaries rather than inventing those details in advance.
