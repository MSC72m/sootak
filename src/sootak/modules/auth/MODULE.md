# Module: Auth

## Responsibility

Owns mini app and provider-backed authentication flow.

Current primary responsibility is Bale mini app authentication, including:

- provider credential validation,
- JWT issuance,
- token validation and revocation,
- user creation/lookup during auth exchange.

## Non-responsibilities

- chat command authorization logic beyond identity bridge concerns,
- billing/entitlement decisions,
- transcription lifecycle,
- mini app UI rendering,
- generic AI feature authorization rules beyond providing authenticated identity.

## Public Interfaces

- `/v1/miniapp/auth/exchange`
- `/v1/miniapp/auth/validate`
- `/v1/miniapp/auth/revoke`
- `AuthService`
- auth adapter ports and Bale auth adapter implementation

## Domain Concepts

- provider credentials / init data
- provider user id vs internal user id
- JWT session token
- token hash persistence
- revoked/expired token checks

## Invariants

- provider credentials must be validated before token issuance
- JWT must be signed with configured secret and expiration
- token revocation must invalidate future validation
- auth flow must create or reuse a stable internal user id
- provider-specific validation behavior stays behind adapter boundaries

## Side Effects

- validates provider credential payloads
- creates user records when needed
- stores token hashes in persistence layer
- revokes stored tokens on logout/revoke flow

## Failure Modes

- invalid provider credentials
- missing provider user id after validation
- token expired or signature invalid
- revoked token presented as active
- user creation or token storage persistence failure

## Dependencies

- provider adapter implementation such as Bale auth adapter
- auth repository
- user persistence model
- JWT library and configured secret

## Testing Strategy

- auth service tests for exchange, validate, and revoke behavior
- integration tests for Bale adapter credential validation
- API tests for mini app auth endpoints
- security tests for invalid token, expired token, and revoked token flows

## Operational Notes

- this module sits on a trust boundary; validation and error handling must remain explicit
- avoid leaking raw credential or token values into logs
- internal user id strategy should remain stable once external clients depend on it

## Common Pitfalls

- mixing provider-specific validation logic into generic auth service behavior
- treating token decode success as enough without revocation lookup
- changing user id conventions casually after data already exists
- logging sensitive auth payloads or full tokens
