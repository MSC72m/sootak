# Adapter UX Contract v1 (Shared)

## Purpose

Define the shared user experience contract for all Telegram-like bot adapters.

This contract is platform-agnostic and is intended to be reused by:
- Bale
- Telegram
- Rubika
- Eita

## Product Language and Naming

- UX language is Persian-first
- Canonical user-facing entity name is `درخواست رونویسی`
- Do not use the word `job` in user-facing copy
- Internal/backend naming remains English

## Core UX Principles

- Keep one canonical editable status card per request
- Keep transcript streaming separate from the status card
- Never spam chat with a new message for each progress tick
- Use short, actionable Persian copy
- Always provide a clear recovery action on failure
- Never lose transcript text because of platform message limits

## Shared Command Set

- `/start` onboarding and quick actions
- `/new` create a new transcription request
- `/status` show active or latest request status
- `/history` show recent transcription requests
- `/cancel` cancel active request
- `/settings` user preferences
- `/help` usage guidance and limits
- `/privacy` retention and deletion policy

Note:
- `/app` and mini-app affordances remain optional at the product layer, not mandatory in every active-request surface.

## Shared Inline Buttons

Global:
- `رونویسی جدید`
- `وضعیت فعلی`
- `تاریخچه`
- `تنظیمات`

Active request:
- `بروزرسانی وضعیت`
- `لغو درخواست`

Terminal request:
- `رونویسی جدید`
- `تاریخچه`

Optional:
- `نمایش متن کامل` only if the platform flow explicitly needs a result jump action

Constraints:
- no pause/resume in v1
- no destructive action without clear intent

## Status Card Contract

Each active request owns one editable status card message.

Recommended card sections:
1. Header: request title and localized status
2. Progress: display percent + chunk done/total/failed summary
3. Latest transcript snippet: short human-readable snippet or fallback summary
4. Last update timestamp
5. Actions

Status labels:
- `در حال بارگذاری`
- `در صف پردازش`
- `در حال پردازش`
- `متن در حال تکمیل است`
- `تکمیل شد`
- `ناموفق`
- `لغو شد`

Important:
- The status card is not the primary full-text container.
- It must stay concise and stable even for long transcripts.

## Transcript Stream Contract

Transcript delivery is separate from the status card.

Current contract:
- adapters may create one transcript stream message early as a placeholder
- first real assembled text replaces the placeholder instead of appending to it
- later transcript deltas are appended by editing the current stream message when they fit
- if the next delta does not fit inside the current platform-safe text limit, the adapter must send a continuation message and continue there
- no text may be dropped from the start or the end of the transcript

This is now the required no-loss behavior for adapters.

## Update Policy

Status card:
- edit on status transition
- edit when progress changed meaningfully
- edit when latest snippet changed materially
- always force final edit on terminal state

Transcript stream:
- advance on assembled partial revision change
- append only the newly assembled delta for that revision
- coalesce bursty backend events into a bounded flush window

## Snapshot vs Delta Rule

- `/partial` snapshot text is acceptable for simple status refresh and debugging
- `/partial-delta` is the preferred adapter feed for incremental transcript rendering

Reason:
- snapshot rendering alone can compromise continuity when multiple updates collapse together or when text approaches platform limits
- delta-based rendering preserves exact appended text and supports continuation messages safely

## Fallback Canonical Message Replacement

If a platform edit fails repeatedly:
- send one replacement status card
- store the replacement as the canonical status message
- continue editing only that replacement afterward

The same rule applies to stream segments:
- if a segment cannot be edited anymore for platform reasons, create the next canonical continuation segment
- do not fork multiple parallel transcript threads for the same request

## Error UX Contract

For every failure path:
- show a short reason category
- keep copy non-technical
- keep the existing status card as the canonical place where terminal failure is shown

Examples:
- upload issue -> `بارگذاری کامل نشد`
- processing issue -> `پردازش به مشکل خورد`
- cancellation -> `درخواست لغو شد`

## History and Status Readability Contract

History and status fallback views must not show raw internal values.

Required:
- localize status/stage labels
- replace raw ids with short summaries or short ids where needed
- always show a human-readable latest transcript snippet when available

## Adapter Compliance Requirements

All adapters must:
- implement the same command semantics
- preserve request state transitions
- keep status and transcript channels logically separate
- respect platform text/button limits in the formatter or delivery layer
- keep business logic outside transport handlers
- avoid in-memory-only authoritative state
