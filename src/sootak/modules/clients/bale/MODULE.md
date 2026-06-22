# Module: Clients/Bale

## Responsibility

Owns Bale-specific chatbot and mini-app integration behavior:

- ingesting Bale-origin media and commands,
- formatting status and result messages,
- orchestrating chat updates,
- invoking backend APIs for upload/transcription status,
- linking users into the mini app surface.

## Non-responsibilities

- raw transcription business rules
- billing calculations
- generic AI post-processing rules
- long-term transcript persistence decisions

## Public Interfaces

- Bale ingress/update handling
- Bale worker services
- Bale command handlers
- `BaleBackendApiClient`
- adapter delivery/orchestration contracts via base client abstractions

## Domain Concepts

- chat id as platform user identity bridge
- active vs recent transcription ids
- status card updates
- stream message revisions and partial transcript deltas
- deep links into the mini app

## Invariants

- Bale formatting stays in this module, not in transcription domain logic
- duplicate update delivery should be deduped or safely idempotent
- status and stream messages should reflect canonical backend state
- active transcription tracking must tolerate retries and worker restarts

## Side Effects

- sends and edits Bale messages
- stores platform state in adapter state store
- triggers upload/transcription-related backend requests
- deep-links users into mini app and purchase flows

## Failure Modes

- backend API timeout or inconsistent status read
- duplicate delivery/update attempts
- stale active transcription mapping
- upload/media ingest failure
- chat command with no active or recent transcription

## Dependencies

- `transcription` API contracts
- billing endpoints and services through backend APIs
- adapter state store
- Bale delivery transport

## Testing Strategy

- command handler tests for help/status/history/balance/plans/app flows
- adapter tests for deduped status delivery and stream updates
- backend API client tests for response mapping and error handling
- integration tests for Bale-origin upload to transcript status loop

## Operational Notes

- this module is user-facing and should optimize for clear, short messaging
- progress perception matters as much as raw speed
- keep platform quirks isolated here

## Common Pitfalls

- copying business logic from backend services into chat handlers
- treating Bale message ids/state as source of truth instead of backend state
- growing command handlers into domain orchestration code
- assuming mini app already covers product management workflows it does not yet implement
