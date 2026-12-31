# Mini App Boundary v1 (Docs-Only Scope)

## Purpose

Define what belongs in bot chat UX vs mini app UX for Telegram-clone platforms.

This is a design lock for future implementation.

## Strategic Goal

Use bot chat for fast operational interactions and mini app for deep management workflows.

## Bot Chat Responsibilities (v1)

- Start a new `درخواست رونویسی`.
- Show live status via edited card.
- Provide cancel action.
- Provide quick result access.
- Provide quick history entry points.

Characteristics:
- low-friction,
- short interactions,
- action-focused,
- real-time progress UX.

## Mini App Responsibilities (implemented)

Primary planned scope:
1. Billing and usage views
   - current usage,
   - quota/entitlement projection,
   - payment and plan flows (Zarinpal in MiniApp; Bale Wallet in-bot on Bale).

2. History and export center
   - richer transcript browsing,
   - filtering/search,
   - copy/download/export actions.

Future scope (later):
- team/workspace capabilities,
- roles and shared dashboards,
- collaborative controls.

Optional later (not v1 implementation):
- advanced profile/preferences management.

## Why This Split

- Keeps bot chat clean and quick.
- Avoids overloading chat with management UI.
- Enables stronger user identity/session handling in mini app context.
- Better path for billing and account-centered workflows.

## Integration Contract (High-Level)

Bot -> Mini app handoff must include context tokens for:
- user identity linkage,
- active transcription id (optional),
- requested view target (billing/history/result).

Mini app -> Bot return path:
- deep-link back to relevant bot context,
- optional status refresh trigger.

## Mini App Scaling and Reuse Strategy

### Goals

- Avoid building each mini app from scratch per platform.
- Reuse UI and business logic as much as possible.
- Keep platform-specific differences isolated.

### Frontend Architecture (shared-first)

- Single shared frontend codebase (React + shared UI kit + shared CSS/theme tokens).
- Platform-specific integration through a data/provider abstraction layer in JS/TS.
- Keep routing, components, feature modules, and design system platform-agnostic.

Recommended layers:
1. `core-ui`:
   - pages, components, styles, feature logic (shared)
2. `platform-provider`:
   - bridge wrappers for platform SDKs/apis
   - auth/session context bootstrap
   - deep-link and navigation interoperability
3. `backend-api-client`:
   - shared HTTP contracts to Sootak backend

### Provider Abstraction Contract

Each platform provider should expose a stable interface, for example:
- `getUserContext()`
- `getAuthTokenOrInitData()`
- `openExternalLink(url)`
- `closeMiniApp()`
- `onThemeChanged(handler)` (optional)

This keeps most UI code identical across Bale/Telegram/Rubika/Eita.

### Scaling Considerations for Mini Apps

- Mini app traffic is mostly web traffic; scale with normal web/backend patterns.
- Use CDN/static caching for frontend assets.
- Keep backend APIs stateless and horizontally scalable.
- Reuse existing queue-backed backend workers for heavy async processing.
- Avoid platform-specific forks in frontend feature modules to reduce maintenance overhead.

### Risks and Mitigations

Risk: platform SDK capability mismatch.
Mitigation: provider layer supports capability flags and graceful fallbacks.

Risk: duplicated styling and component drift across platforms.
Mitigation: single design system and shared component package.

Risk: auth/session inconsistency across platforms.
Mitigation: normalized provider session contract + backend token exchange policy.

## UX Principles for Handoff

- always provide explicit "open in mini app" from active request card,
- preserve user context during handoff,
- avoid forcing mini app for core chat-native tasks,
- fail gracefully if mini app unavailable.
