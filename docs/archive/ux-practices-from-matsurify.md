# Sootak UX Practices From Direct Matsurify Interaction

## Scope

This document replaces the earlier speculative version.

It is based on direct interaction with `@matsurify_bot` in Telegram Web on
2026-06-23. The goal is not to copy that bot's text or domain behavior. The
goal is to extract reusable UX practices and adapt them to Sootak's domain:
audio upload, transcription, partial text delivery, history, billing, and
post-processing.

## What Was Observed

Observed surfaces in `@matsurify_bot`:

- `/start` welcome message
- persistent reply keyboard
- service status / expiry alert messages
- service list messages
- fulfillment message after a test config was generated
- billing message for a purchase flow

Observed keyboard entries:

- `خرید کانفیگ`
- `کانفیگ تستی`
- `سرویس های من`
- `کیف پول / شارژ حساب`
- `لینک دعوت`
- `آمار مشارکت`
- `حساب بانکی`
- `ایدی عددی`
- `قوانین`
- `پشتیبانی`
- `نوتیفیکیشن`

Observed inline action groups:

- delivery: one CTA only, `ورود به لینک هوشمند`
- billing: two CTAs only, `پرداخت با کیف پول` and `پرداخت کارت به کارت`
- service status: a small action set tied to that one service
- list management: one destructive cleanup action on the list screen

## Core Practices To Reuse

### 1. Use the reply keyboard for product sections, not for per-result actions

Matsurify keeps its top-level product navigation in the persistent keyboard.
That keeps the user oriented and avoids repeating the same menu inside every
message.

For Sootak:

- top-level navigation belongs in reply keyboard or one stable home screen
- per-transcription actions must not live in the global keyboard
- result-specific actions belong to the specific status/result message

Recommended Sootak top-level sections:

- `🎙 رونویسی جدید`
- `📂 فایل‌های من`
- `✨ خروجی‌ها و تبدیل‌ها`
- `💳 اعتبار و پلن`
- `❓ راهنما`
- `⚙️ تنظیمات`

### 2. Keep one message focused on one state

Matsurify does not combine welcome, purchase, fulfillment, support, and account
management into one giant block. Each message has one job.

For Sootak, split messages by state:

- intake message: explains what to send
- active job status card: shows progress and only in-progress actions
- result message: shows completion and only result actions
- billing message: only purchase / top-up actions
- history page: only browsing and detail entry actions
- help page: only help / support actions

### 3. Inline buttons are state-scoped

The buttons shown under a Matsurify message match that message's state:

- welcome message gets one website CTA
- fulfillment message gets one access CTA
- billing message gets payment method choices
- expired service message gets renewal/support choices

This is the main practice Sootak currently needs.

For Sootak:

- while processing: `بروزرسانی`, `لغو`
- when partial text exists: `مشاهده متن`, `توقف`, maybe `خلاصه`
- when completed: `متن کامل`, `خلاصه`, `ترجمه`, `استخراج نکات`, `اشتراک`, `بازگشت`
- never show all post-processing actions in the same first result card

### 4. Post-fulfillment actions should be paged

The user specifically wants "buttons should follow each other go to different
pages on same message". Matsurify shows the principle indirectly: it avoids
overloading one message, and lets the user move into the relevant area first.

Sootak should make this explicit with paged inline navigation.

Bad:

- one completed transcription message with 8 to 12 buttons under it

Good:

- page 1: primary result actions
- page 2: export/share actions
- page 3: AI actions
- page 4: metadata/admin actions

### 5. Separate delivery from billing

Matsurify's generated-config message is a delivery message.
Its payment-choice message is a billing message.
They are not mashed together.

Sootak should do the same:

- transcript/result delivery must never include top-up or pricing buttons
- if user hits credit limits, send a separate billing screen
- if a premium action is tapped, route to billing page, then return

### 6. List screens should be lists first, actions second

The "services" view in Matsurify behaves like a list page:

- title
- short instruction
- list items
- one list-level maintenance action

Sootak history should follow that pattern:

- short title
- short instruction
- recent transcription items
- optional pagination
- one maintenance/filter action row if needed

### 7. Destructive actions should be isolated

Matsurify places destructive cleanup as a separate clear action rather than
mixing it with all routine actions.

For Sootak:

- `حذف` should not sit beside `خلاصه` or `ترجمه`
- destructive actions should live on a secondary page or require confirmation

### 8. Welcome should orient, not overwhelm

Observed `/start` behavior:

- concise welcome
- plain explanation of what the bot can do
- one CTA

For Sootak:

- do not show every feature on `/start`
- do not expose every button immediately
- orient the user to the first step: send audio or open main sections

## Sootak Information Architecture

### Recommended top-level structure

Reply keyboard:

```text
[🎙 رونویسی جدید] [📂 فایل‌های من]
[✨ ابزارهای متن] [💳 اعتبار و پلن]
[❓ راهنما] [⚙️ تنظیمات]
```

Meaning:

- `🎙 رونویسی جدید`: intake entry point
- `📂 فایل‌های من`: history and active jobs
- `✨ ابزارهای متن`: summaries, translation, tasks, formatting
- `💳 اعتبار و پلن`: balance, plans, recharge
- `❓ راهنما`: onboarding and support
- `⚙️ تنظیمات`: language, default output, notification preferences

### Inline page model for one transcription

Use one editable canonical card for navigation around one transcription.

```text
Result Root
  -> [📄 متن] [✨ پردازش]
  -> [📤 خروجی] [ℹ️ جزئیات]
  -> [🏠 خانه]

Text Page
  -> [مشاهده متن کامل]
  -> [کپی بخش آخر]
  -> [صفحه بعدی متن]
  -> [🔙 برگشت] [🏠 خانه]

AI Page
  -> [خلاصه]
  -> [ترجمه]
  -> [استخراج نکات]
  -> [تبدیل به تسک]
  -> [🔙 برگشت] [🏠 خانه]

Export Page
  -> [TXT]
  -> [Markdown]
  -> [اشتراک]
  -> [ارسال به مینی‌اپ]
  -> [🔙 برگشت] [🏠 خانه]

Details Page
  -> [زمان]
  -> [طول فایل]
  -> [هزینه مصرف]
  -> [حذف]
  -> [🔙 برگشت] [🏠 خانه]
```

This is the deep rework the current bot needs.

## Recommended Message Contracts

### 1. Home / welcome

Purpose:

- explain what Sootak does
- push the user to the first meaningful action

Rules:

- max one primary CTA inline
- no giant feature dump
- top-level sections live in reply keyboard

Example:

```text
👋 به سوتک خوش آمدید

فایل صوتی یا وویس بفرستید تا متن آن را تحویل بگیرید.
بعد از آماده شدن، می‌توانید خلاصه، ترجمه و خروجی‌های دیگر هم بگیرید.
```

Inline:

```text
[🎙 شروع رونویسی]
```

### 2. Intake state

Purpose:

- tell user what kind of input is accepted

Inline:

```text
[نمونه فایل قابل قبول] [راهنما]
```

### 3. Active status card

Purpose:

- track one running job

Show:

- state label
- progress sentence
- elapsed time or queue hint
- last short partial snippet if available

Inline:

```text
[🔄 بروزرسانی] [⛔ لغو]
[📄 مشاهده متن تا اینجا]
```

Do not show:

- summary
- translation
- export
- billing
- history

### 4. Completed result root

Purpose:

- entry point to post-result actions

Show:

- success state
- short preview
- one-sentence next-step hint

Inline:

```text
[📄 متن] [✨ پردازش]
[📤 خروجی] [ℹ️ جزئیات]
```

This is the main replacement for the current "all buttons mashed there" pattern.

### 5. Billing screen

Purpose:

- payment decisions only

Inline:

```text
[شارژ کیف پول]
[خرید پلن]
[🔙 برگشت]
```

Do not colocate billing actions with transcript delivery.

## Pagination Rules

### When to paginate buttons

Split onto another inline page when any of these are true:

- more than 4 primary actions
- actions belong to different intents
- one action group is destructive/admin
- one group is premium/billing
- user needs to read output before deciding next action

### Page grouping for Sootak

Group by user intent, not by implementation:

- read
- transform
- export
- manage

Do not group like:

- `summary`, `delete`, `wallet`, `history`, `retry`, `translate`, `plan`

That is exactly the broken pattern to avoid.

## Copywriting Rules

Practices inferred from Matsurify's better moments:

- short headings
- explicit task framing
- direct action labels
- support shown only where relevant

Sootak should use:

- one decision per message
- one sentence telling user what this page is for
- buttons that describe the outcome, not internal mechanics

Examples:

- good: `📄 متن کامل`
- bad: `نمایش خروجی پردازش شده مرحله ۲`

- good: `✨ خلاصه`
- bad: `اجرای ابزار summarize`

## Implementation Rules For Bale/Telegram-like Adapters

### Reply keyboard

Use reply keyboard for stable sections only.

Do not use reply keyboard for:

- one transcription's current actions
- confirmation dialogs
- pagination

### Inline keyboard

Use inline keyboard for:

- page navigation inside one result
- confirmation flows
- per-item actions
- billing choices inside billing screen

### Editable navigation message

Adopt one canonical editable message for:

- history page
- result root page
- AI page
- export page
- detail page

Do not spam new messages for each navigation step.

### Separate stream and control surfaces

For transcription specifically:

- stream message = transcript text
- status card = progress
- nav card = result actions and paging

This keeps text readable and keeps controls uncluttered.

## Concrete Design Changes Required In Sootak

1. Replace flat completed-state button blocks with paged inline navigation.
2. Remove billing and support buttons from the default completed transcript card.
3. Keep `history` as a list page with item entry, not a command dump.
4. Keep top-level product areas in reply keyboard.
5. Move destructive actions to a secondary details/manage page.
6. Add `Back` and `Home` on every inline subpage.
7. Use one editable nav message per chat for menu transitions.
8. Keep transcript text in its own stream rather than under button-heavy cards.

## Proposed Sootak Flow

```text
/start
  -> Welcome
  -> Inline: [🎙 شروع رونویسی]
  -> Reply keyboard shows main sections

User sends audio
  -> Status card
  -> Inline: [🔄 بروزرسانی] [⛔ لغو]

First partial ready
  -> Status card updates
  -> Transcript stream begins
  -> Inline still limited to progress actions

Completed
  -> Result root card
  -> Inline: [📄 متن] [✨ پردازش] [📤 خروجی] [ℹ️ جزئیات]

User taps "✨ پردازش"
  -> Same message edited
  -> Inline: [خلاصه] [ترجمه] [استخراج نکات] [تبدیل به تسک]
  -> Footer: [🔙 برگشت] [🏠 خانه]

User taps "📤 خروجی"
  -> Same message edited
  -> Inline: [TXT] [Markdown] [اشتراک] [مینی‌اپ]
  -> Footer: [🔙 برگشت] [🏠 خانه]
```

## Non-goals

This document does not recommend:

- cloning Matsurify's wording
- copying its domain model
- copying VPN-specific menu structure
- moving everything into website-first flow

## Final Decision

The main UX lesson from direct Matsurify interaction is simple:

Do not attach every possible action to the first result message.

Use:

- stable top-level sections in reply keyboard
- state-specific inline actions
- separate billing from fulfillment
- separate list pages from detail pages
- page-based navigation inside the same editable message

That is the pattern Sootak should implement.
