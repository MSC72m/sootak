# Bot UI/UX Practices v1

## Purpose

Practical guidelines for designing and implementing bot UI/UX across Telegram-like adapters (Bale, Telegram, Rubika, Eita). Covers button naming, page layout, navigation patterns, and reply keyboard structure.

## Language

- **User-facing copy**: Persian-first. All button labels, page titles, status texts, and error messages are in Persian.
- **Internal identifiers**: English (queue names, callback data prefixes, method names, log keys).
- **Tone**: Friendly, casual, but not overly informal. Address user as "تو" (informal "you"), consistent with Persian bot convention.

## Button Naming Conventions

### Principles

1. **Action-oriented**: Start with a verb or clear action indicator (emoji prefix).
2. **Semantic, not literal**: Avoid boring technical names like "خروجی" or "پردازش". Use engaging phrases:
   - `📜 متن کامل` (Full text) instead of `متن`
   - `🔮 ابزارهای هوشمند` (Smart tools) instead of `پردازش` or `ابزارهای متن`
   - `📎 دریافت خروجی` (Get output) instead of `خروجی`
   - `📊 وضعیت و جزئیات` (Status & details) instead of `جزئیات`
3. **Short**: Max 3-4 words per button. Labels longer than ~20 chars may wrap on narrow inline keyboards.
4. **Consistent emoji vocabulary**:
   - `📜` / `📖` — text, reading
   - `🔮` / `✨` — AI, smart features
   - `📎` / `📄` — export, download
   - `📊` — status, details
   - `📂` / `📁` — archive, history
   - `🎙` — recording, transcription
   - `🧠` — AI tools hub
   - `💳` / `💰` — billing, wallet
   - `🎯` — tasks, extraction
   - `📝` — summarization
   - `🌍` — translation
   - `🔙` — back
   - `🏠` — home

### Current Button Map

| Action | Label | Notes |
|--------|-------|-------|
| `/start` welcome | `🎙 شروع رونویسی` | Intake entry point |
| `/history` | `📂 آرشیو من` | Archive/list page |
| AI tools hub | `🧠 هوش مصنوعی` | Introduction to AI features |
| `/balance` | `💳 کیف پول` | Wallet / credits |
| `/help` | `❓ راهنما` | Help page |
| `/settings` | `⚙️ تنظیمات` | Settings |
| Nav: text | `📜 متن کامل` | Category entry point |
| Nav: ai | `🔮 ابزارهای هوشمند` | Category entry point |
| Nav: export | `📎 دریافت خروجی` | Category entry point |
| Nav: details | `📊 وضعیت و جزئیات` | Category entry point |
| Subpage: full text | `📖 خواندن متن کامل` | Concrete action |
| Subpage: summary | `📝 خلاصه هوشمند` | Concrete action |
| Subpage: translation | `🌍 ترجمه` | Concrete action |
| Subpage: tasks | `🎯 استخراج وظایف` | Concrete action |
| Subpage: export | `📄 دریافت متن` | Concrete action |
| Subpage: status | `📊 مشاهده وضعیت` | Concrete action |
| Back | `🔙 برگشت` | Return to parent page |
| Home | `🏠 خانه` | Return to welcome |

## Page Hierarchy

```
🏠 خانه (welcome with reply keyboard)
├── 🎙 شروع رونویسی → new transcription flow
├── 📂 آرشیو من → transcription list (nav:history_root)
│   └── per-item entry points
│       ├── 📜 متن کامل
│       ├── 🔮 ابزارهای هوشمند
│       │   ├── 📝 خلاصه هوشمند
│       │   ├── 🌍 ترجمه
│       │   └── 🎯 استخراج وظایف
│       ├── 📎 دریافت خروجی
│       └── 📊 وضعیت و جزئیات
├── 🧠 هوش مصنوعی → AI tools intro page
├── 💳 کیف پول → balance & plans
├── ❓ راهنما → help page
└── ⚙️ تنظیمات → settings
```

## Navigation Patterns

### Nav Card Pattern

Completed transcriptions use **one single editable nav card** per chat — never multiple messages:

1. User taps a category entry point on the status card
2. Bot **edits the same message** to show the subpage
3. User taps a concrete action → bot sends a **new message** with the result
4. User taps `🔙 برگشت` → bot edits back to the parent page
5. User taps `🏠 خانه` → bot returns to welcome with reply keyboard

### Reply Keyboard (Persistent)

The reply keyboard is attached to the welcome message and provides `2x3` grid access:

```
🎙 شروع رونویسی  |  📂 آرشیو من
🧠 هوش مصنوعی    |  💳 کیف پول
❓ راهنما        |  ⚙️ تنظیمات
```

- Each button is handled by a text message handler in the ingress.
- Keyboard persists until the user sends media or types a command.
- When the user taps these buttons, the ingress routes to the corresponding command handler.

### Completed Status Card Buttons

The status card shows `4` category entry points when completed:
```
[📜 متن کامل]
[🔮 ابزارهای هوشمند]
[📎 دریافت خروجی]
[📊 وضعیت و جزئیات]
```

No concrete actions on the status card itself. All concrete actions are inside subpages.

## Style Guide for Persian UX Copy

### Page Titles
- Short, warm, inviting
- Start with the relevant emoji
- Use `\n` for a subtitle line where helpful

### Error Messages
- Blame the system, not the user
- Always provide a recovery path (retry button / suggestion)
- Example: "خطا در ایجاد درخواست. لطفاً دوباره تلاش کنید."

### Confirmation Flows
- Show cost breakdown clearly
- Show balance before and after
- Use ✅ / ❌ for confirm/cancel buttons
- Set 5-minute timeout; warn on expiry

### Progress Messages
- Use `⏳` for pending
- Animate dots: `"در حال پردازش."` → `"در حال پردازش.."` → `"در حال پردازش..."`
- Edit the same message, don't send new ones

## Adding a New Feature

1. Add the callback handler in `ingress.py` with proper error handling
2. Add the method in `worker_services.py` (in `BaleCommandService`)
3. Add the button in `formatter.py` (in `BaleStatusFormatter` and/or `BaleNavFormatter`)
4. Add the navigation page render method to `BaleNavFormatter`
5. Register the nav type in the `nav:` dispatch handler in `ingress.py`
6. If the feature needs user confirmation, use `_show_ai_confirmation`
7. If the feature has a backend polling loop, use `_poll_and_send_ai_result`
8. All user-facing strings must be in Persian

## Testing

- All 35 core tests must pass after any UX change
- Run: `pytest tests/ -x --no-header -q` or `make test`
- Run only Bale tests: `pytest tests/modules/clients/bale/ -x --no-header -q`
