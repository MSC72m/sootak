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
- After completion, use one canonical editable nav card for all result actions
- Keep one message focused on one state
- Inline buttons are state-scoped:
  - running: refresh + cancel only
  - completed: category entry points only (متن, پردازش, خروجی, جزئیات)
  - concrete actions live inside category subpages
- Use short, actionable Persian copy
- Always provide a clear recovery action on failure
- Never lose transcript text because of platform message limits
- Separate fulfillment, billing, and inventory into different screens

## Shared Command Set

- `/start` onboarding and quick actions with reply keyboard
- `/new` create a new transcription request
- `/status` show active or latest request status
- `/history` show recent transcription requests as a list page
- `/cancel` cancel active request
- `/settings` user preferences
- `/help` usage guidance and limits
- `/privacy` retention and deletion policy
- `/balance` show credits and plans
- `/plans` show available plans

Note:
- `/app` and mini-app affordances remain optional at the product layer.

## Reply Keyboard

Use reply keyboard for stable top-level sections only:

```text
[🎙 رونویسی جدید] [📂 فایل‌های من]
[✨ ابزارهای متن] [💳 اعتبار و پلن]
[❓ راهنما] [⚙️ تنظیمات]
```

Do not use reply keyboard for:
- one transcription's current actions
- confirmation dialogs
- pagination

## Shared Inline Buttons

### Running state (on status card):
- `بروزرسانی وضعیت`
- `لغو درخواست`

### Completed state (on status card — category entry points only):
- `📄 متن`
- `✨ پردازش`
- `📤 خروجی`
- `ℹ️ جزئیات`

### Completed state subpages (on nav card):
Text page:
- `مشاهده متن کامل`

AI page:
- `خلاصه`
- `ترجمه`
- `استخراج نکات`

Export page:
- `مشاهده متن کامل` (initially; concrete export actions added later)

Details page:
- `📄 وضعیت`

Navigation:
- `🔙 برگشت` on every subpage
- `🏠 خانه` on every subpage

### History page:
- per-item buttons: `stage_label • progress`
- `🏠 خانه`

### Constraints:
- no pause/resume in v1
- no destructive action without clear intent
- billing actions never appear on transcript result card
- support buttons only on help pages

## Status Card Contract

Each active request owns one editable status card message.

Recommended card sections:
1. Header: request title and localized status
2. Progress: display percent + chunk done/total/failed summary
3. Latest transcript snippet: short human-readable snippet or fallback summary
4. Credit deduction display (when chunks are being processed)
5. Last update timestamp
6. Actions

Status labels:
- `در حال بارگذاری`
- `در صف پردازش`
- `در حال پردازش`
- `متن اولیه آماده است`
- `تکمیل شد`
- `ناموفق`
- `لغو شد`

Important:
- The status card is not the primary full-text container.
- It must stay concise and stable even for long transcripts.
- Completed card shows only category entry points, not concrete actions.

## Nav Card Contract (Post-Completion)

After a transcription completes, the adapter should manage a separate canonical editable nav card.

Rules:
- One nav card per chat.
- All navigation (text, AI, export, details) edits this same message.
- Each subpage includes `🔙 برگشت` (to result root) and `🏠 خانه` (to start).
- The nav card is not a status card; it is a result-action navigator.
- Concrete action buttons (summary, translation, tasks) live only inside their scoped subpages.

## Transcript Stream Contract

Transcript delivery is separate from the status card.

Current contract:
- adapters may create one transcript stream message early as a placeholder
- first real assembled text replaces the placeholder instead of appending to it
- later transcript deltas are appended by editing the current stream message when they fit
- if the next delta does not fit inside the current platform-safe text limit, the adapter must send a continuation message and continue there
- no text may be dropped from the start or the end of the transcript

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

Nav card:
- edit on navigation action
- no automatic edits — only user-triggered nav changes

## Billing Contract

Billing is a separate screen.
- Do not attach billing/support buttons to the default completed transcript card or nav card.
- If a premium action is tapped and user lacks credits, show a separate billing screen.
- Billing screen shows payment choices only.
- After charge, return the user to their previous context.

## History Contract

History behaves as an inventory page, not an action dump.

Rules:
- `/history` sends/edits a list page with recent transcription items.
- Each item shows `stage_label • progress • snippet`.
- Selecting an item opens a history-item detail page with same category entry points as result root.
- No concrete AI/download/delete buttons on the list page itself.
- One maintenance action row if needed (future: `🗑 حذف سرویس های منقضی شده`).

## Error UX Contract

For every failure path:
- show a short reason category
- keep copy non-technical
- keep the existing status card as the canonical place where terminal failure is shown

Examples:
- upload issue -> `بارگذاری کامل نشد`
- processing issue -> `پردازش به مشکل خورد`
- cancellation -> `درخواست لغو شد`

## Adapter Compliance Requirements

All adapters must:
- implement the same command semantics
- preserve request state transitions
- keep status and transcript channels logically separate
- show category entry points on completed status card (not flat concrete actions)
- manage nav card for post-completion browsing
- respect platform text/button limits in the formatter or delivery layer
- keep business logic outside transport handlers
- avoid in-memory-only authoritative state
- use reply keyboard for top-level sections only
- keep billing separate from result delivery
- keep history as list page with item entry points
