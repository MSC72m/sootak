# Module: Miniapp

## Responsibility

Owns Bale mini app authentication, frontend presentation, and management-oriented user workflows.

Today it primarily covers:

- auth exchange,
- balance and usage views,
- plan browsing,
- transactions,
- purchase initiation flow.

Longer term it should also cover transcript history, AI outputs, and user preferences.

## Non-responsibilities

- raw transcription processing
- Bale chat command orchestration
- billing core rules
- AI generation internals

## Public Interfaces

- `/v1/miniapp/auth/*`
- `/v1/miniapp/balance`
- `/v1/miniapp/usage`
- `/v1/miniapp/plans`
- `/v1/miniapp/purchase/initiate`
- `/v1/miniapp/transactions*`
- React frontend routes and deep-link handling in the mini app frontend

## Domain Concepts

- Bale WebApp auth exchange
- JWT-backed mini app sessions
- management views vs future product content views
- deep-linked view routing from chat

## Invariants

- mini app must validate Bale-provided auth data through backend auth flow
- current billing/account views must remain functional while new product views are added
- routing should remain mobile-friendly and work inside Bale WebView constraints
- frontend should consume explicit backend contracts rather than infer hidden behavior

## Side Effects

- exchanges init data for auth token
- fetches user billing/account data
- initiates purchase flows
- will later expose transcript history and settings management

## Failure Modes

- auth exchange fails or token becomes invalid
- backend billing endpoints return incomplete placeholder data
- payment flow remains pending or fails
- deep links point to views not yet implemented

## Dependencies

- auth module
- billing endpoints
- Bale WebApp SDK
- backend API client in frontend service layer

## Testing Strategy

- auth flow tests for exchange/validate/revoke
- frontend view tests for loading/error/empty states
- route/deep-link tests for mini app navigation
- endpoint tests for balance/usage/plans/transactions/purchase contracts

## Operational Notes

- the current mini app is account-management-heavy; product-management flows are still missing
- preserve Persian/RTL and mobile constraints in all additions
- avoid turning the mini app into a duplicate of the chatbot; keep it focused on management and review

## Common Pitfalls

- mixing frontend route assumptions with backend business rules
- adding transcript/AI views without first defining API contracts
- treating placeholder totals and summaries as production-finished behavior
- overloading the mini app before chatbot-first flows are proven
