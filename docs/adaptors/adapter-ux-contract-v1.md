# Adapter UX Contract v1 (Shared)

## Purpose

Define the shared user experience contract for all bot adapters in Telegram-like platforms.

This contract is platform-agnostic and must be reused by:
- Bale (Phase 3 first)
- Telegram (next)
- Rubika (next)
- Eita (potential future)

## Product Language and Naming

- UX language is Persian-first.
- Canonical user-facing entity name is `درخواست رونویسی`.
- Do not use the word "job" in any user-facing text.
- Internal/backend naming remains English (domain entities, queue labels, API contracts, logs, metrics).

## Core UX Principles

- Single live card per active request (message edit based updates).
- Throttled update edits every 2-3 seconds for partial/progress refresh.
- Never spam chat with a new message for each progress tick.
- Use short, actionable Persian copy.
- Always provide clear next action on errors.

## Shared Command Set

- `/start` onboarding and quick actions
- `/new` create new transcription request
- `/status` active request status
- `/history` recent transcription requests
- `/cancel` cancel active request
- `/settings` user preferences (language/display style/update mode)
- `/help` usage guidance and limits
- `/app` open mini app dashboard
- `/privacy` retention and deletion policy

## Shared Inline Buttons

Global (home card):
- `رونویسی جدید`
- `وضعیت فعلی`
- `تاریخچه`
- `باز کردن داشبورد`
- `تنظیمات`

Active request card:
- `بروزرسانی وضعیت`
- `لغو درخواست`
- `نمایش متن کامل` (only when available)
- `باز کردن در مینی اپ`

Constraints:
- No pause/resume button in v1.
- No destructive action without clear confirmation where needed.

## Message Card Structure (Editable)

Each active request owns one editable status card message.

Recommended card sections:
1. Header: request title and current status
2. Progress: percent + chunk done/total/failed
3. Partial preview: latest meaningful snippet (when available)
4. Last update timestamp
5. Actions (inline buttons)

Status labels (Persian):
- `در حال بارگذاری`
- `در صف پردازش`
- `در حال پردازش`
- `متن اولیه آماده است`
- `تکمیل شد`
- `ناموفق`
- `لغو شد`

## Update Policy (2-3 second throttle)

- Edit the status card when one of these happens:
  - status transition
  - percent changed meaningfully
  - partial revision advanced
  - terminal state reached
- Throttle edits to 2-3 seconds in non-terminal processing path.
- Skip edit if rendered content hash has no change.
- Always force final edit on terminal state.

## Error UX Contract

For every failure path:
- Show short reason category (upload, processing, platform, rate limit).
- Show at least one direct recovery action.
- Keep copy non-technical for end users.

Example action mapping:
- upload issue -> `تلاش دوباره برای بارگذاری`
- processing issue -> `تلاش دوباره برای پردازش`
- terminal failure -> `شروع درخواست جدید`

## Accessibility and Usability Notes

- Keep button labels short and mobile-friendly.
- Avoid dense multiline technical output by default.
- Keep partial preview brief; full text lives in result view / mini app.

## Adapter Compliance Requirements

All adapters must:
- implement the same command semantics,
- preserve interaction states and transitions,
- respect the same edit-throttle policy,
- enforce per-platform text/button limits in formatter layer,
- keep business logic outside adapter transport handlers.
