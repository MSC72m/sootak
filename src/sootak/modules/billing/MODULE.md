# Module: Billing

## Responsibility

Owns user plans, subscriptions, credits, transactions, payment initiation, and usage metering.

It also provides entitlement checks that can gate transcription and future AI features.

## Non-responsibilities

- raw transcription processing
- transcript post-processing logic itself
- Bale chat UX beyond exposing data needed by chat commands
- mini app rendering logic

## Public Interfaces

- mini app billing endpoints under `/v1/miniapp/*`
- `BillingService`
- `PaymentService`
- `EntitlementService`
- repositories for plans, subscriptions, balances, transactions, and usage events

## Domain Concepts

- `Plan`
- `Subscription`
- `CreditBalance`
- `Transaction`
- `CreditLedgerEntry`
- AI feature costs and usage event types

## Invariants

- credits cannot be deducted or reserved beyond available balance
- ledger/transaction history must remain auditable
- transaction status changes must be explicit
- payment completion must not double-credit a user
- entitlement logic should remain separate from payment transport details

## Side Effects

- updates credit balances and subscriptions
- creates transactions and ledger entries
- records usage history for transcription and future AI features
- initiates external payment provider flows

## Failure Modes

- insufficient credits
- provider initiation or callback failure
- duplicate transaction completion
- plan lookup missing or inactive
- inconsistent totals or summary reads

## Dependencies

- payment gateway adapters
- persistence repositories
- user identity from auth layer

## Testing Strategy

- unit tests for credit add/deduct/reserve/release behavior
- integration tests for transaction lifecycle and subscription activation
- callback/payment adapter tests for idempotent completion
- endpoint tests for mini app billing responses and pagination behavior

## Operational Notes

- billing affects user trust; be conservative with retries and side effects
- keep money/credit transitions observable and audit-friendly
- AI feature costs already exist conceptually, but feature wiring should remain explicit

## Common Pitfalls

- mixing payment transport details into core balance logic
- allowing duplicate callback completion to double-apply credits
- treating placeholder usage totals as final product behavior
- coupling billing too tightly to a single client surface
