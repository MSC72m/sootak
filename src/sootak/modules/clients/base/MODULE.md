# Module: Clients/Base

## Responsibility

Owns shared abstractions and reusable plumbing for platform clients.

This includes:

- command and message context contracts,
- adapter formatter and delivery ports,
- adapter state-store contracts,
- shared service and ingest patterns for client integrations.

## Non-responsibilities

- Bale-specific formatting or UX,
- raw transcription business logic,
- billing rules,
- mini app frontend behavior,
- provider-specific API request details.

## Public Interfaces

- `AdapterCommandType`
- `RequestStage`
- `AdapterCommand`
- `AdapterMessageContext`
- `RequestStatusView`
- `AdapterFormatterPort`
- `AdapterDeliveryPort`
- `AdapterStateStorePort`
- shared base service/adapter helpers in `adapter.py`, `service.py`, and `ingest.py`

## Domain Concepts

- platform-neutral command model
- platform-neutral status/render model
- delivery markup abstraction
- active/recent transcription tracking per platform chat/user
- deduplication and render-hash state

## Invariants

- shared contracts must remain platform-neutral
- client modules should depend on these abstractions rather than re-invent their own
- request stage semantics must stay aligned with transcription status semantics
- state-store behavior must support idempotent and retry-safe delivery patterns

## Side Effects

- base abstractions themselves should contain minimal business side effects
- concrete implementations using these ports may write state, send messages, or orchestrate uploads

## Failure Modes

- contract drift between platform-specific client and shared base layer
- state-store inconsistency leading to duplicate or stale updates
- formatter/delivery mismatch across client implementations

## Dependencies

- downstream client modules such as `clients/bale`
- transcription status semantics
- optional shared infra implementations for state store

## Testing Strategy

- unit tests for shared helper behavior and command parsing where present
- contract tests to ensure client-specific implementations satisfy shared ports
- regression tests for status rendering assumptions and state-store coordination patterns

## Operational Notes

- keep this layer small and genuinely reusable
- do not turn it into a dumping ground for business logic
- add abstraction here only when at least one real client-specific implementation needs it

## Common Pitfalls

- pushing Bale-specific assumptions into shared base contracts
- growing generic abstractions ahead of a second use case
- hiding important delivery state behavior behind unclear helpers
- letting stage/status meanings drift from the transcription module
