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

## Mini App Responsibilities (v1 docs, later implementation)

Primary planned scope:
1. Billing and usage views
   - current usage,
   - quota/entitlement projection,
   - payment and plan placeholders.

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

## UX Principles for Handoff

- always provide explicit "open in mini app" from active request card,
- preserve user context during handoff,
- avoid forcing mini app for core chat-native tasks,
- fail gracefully if mini app unavailable.
