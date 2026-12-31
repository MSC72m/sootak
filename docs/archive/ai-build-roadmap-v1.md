# Sootak AI Build Roadmap v1

## 1. Purpose

This document translates `docs/ai-product-direction-v1.md` into a practical build roadmap based on the current implementation.

It answers four questions:

1. what already exists,
2. what exists but needs refinement,
3. what is missing,
4. what should be built first.

---

## 2. Current Implementation Snapshot

## 2.1 Implemented Well Enough To Build On

### Transcription platform

Implemented:

- direct upload flow,
- async transcription creation,
- status polling,
- partial transcript polling,
- partial delta polling,
- final transcript result,
- cancellation,
- chunked long-audio pipeline,
- Bale adapter orchestration and status delivery.

Relevant code:

- `src/sootak/app/api/routers/uploads.py`
- `src/sootak/app/api/routers/transcriptions.py`
- `src/sootak/modules/transcription/application/services.py`
- `src/sootak/modules/audio_chunking/`
- `src/sootak/modules/clients/bale/backend_api.py`
- `src/sootak/modules/clients/bale/worker_services.py`

Assessment:

- this is the strongest part of the product,
- it already supports the core wedge of long-audio transcription,
- it is a valid foundation for AI features.

### Bale chatbot baseline

Implemented:

- bot welcome/help flows,
- audio submission flow,
- status updates in chat,
- partial transcript streaming in chat,
- cancel/status/history commands,
- balance/plans/app commands.

Relevant code:

- `src/sootak/modules/clients/bale/worker_services.py`
- `src/sootak/modules/clients/bale/commands/balance.py`
- `src/sootak/modules/clients/bale/commands/plans.py`
- `src/sootak/modules/clients/bale/commands/app.py`

Assessment:

- chatbot is already the real primary surface,
- it supports operational transcription workflows,
- it does not yet support AI follow-up actions.

### Mini app billing/account management

Implemented:

- Bale mini app auth,
- balance screen,
- usage screen,
- plans screen,
- transactions screen,
- purchase flow,
- JWT-backed auth flow,
- deep link routing for billing views.

Relevant code:

- `src/sootak/app/api/routers/miniapp_auth.py`
- `src/sootak/app/api/routers/miniapp_billing.py`
- `src/sootak/modules/miniapp/frontend/src/App.tsx`
- `src/sootak/modules/miniapp/frontend/src/views/BalanceView.tsx`
- `src/sootak/modules/miniapp/frontend/src/views/UsageView.tsx`
- `src/sootak/modules/miniapp/frontend/src/views/PlansView.tsx`
- `src/sootak/modules/miniapp/frontend/src/views/TransactionView.tsx`

Assessment:

- mini app currently behaves more like a billing dashboard than a product control center,
- the infrastructure is usable,
- the product-facing views are mostly missing.

---

## 2.2 Implemented But Needs Refinement

### Chatbot information architecture

Current state:

- commands exist for status/history/settings/app,
- chat can stream transcript progress,
- no structured AI action menu exists after completion.

Issues:

- chatbot is operationally capable but product-light,
- current value ends close to raw transcript completion,
- there is no strong post-transcription loop.

### Mini app alignment with intended product role

Current state:

- mini app is positioned in docs as a management surface,
- current screens are almost entirely billing-related,
- routes for transcript/result/preferences/history management do not exist.

Issues:

- product surface mismatch,
- no transcript archive UI,
- no AI output review UI,
- no user preference controls for summary style, language, or default actions.

### Billing AI readiness

Current state:

- billing enums and cost fields already reference `summary`, `translation`, and `tasks`,
- usage history supports `ai_feature` style records.

Issues:

- product-level AI features are not yet wired,
- costs exist conceptually before feature experience exists,
- useful once AI jobs are introduced, but currently ahead of product execution.

### Incomplete management endpoints

Observed gaps:

- usage summary in `/miniapp/balance` is still TODO,
- totals in usage/transactions are placeholder-style,
- receipts are incomplete,
- settings are placeholder-only in Bale chat.

---

## 2.3 Missing Product Capabilities

These are the main gaps between the current codebase and the desired AI product.

### AI output layer

Missing:

- summary generation,
- detailed summary generation,
- tasks extraction,
- translation generation,
- chaptering/topic segmentation,
- Q&A over a transcript,
- cleaned notes from voice dumps.

### AI job model and APIs

Missing:

- user-facing AI run creation endpoints,
- AI run status/result endpoints,
- storage model for multiple AI outputs per transcript,
- chat-triggered AI actions,
- mini-app access to AI outputs.

### Product archive and transcript management

Missing:

- transcript history in mini app,
- transcript result view in mini app,
- transcript detail page,
- filter/search by audio type or status,
- saved AI outputs per transcription.

### Personalization layer

Missing:

- preferred summary length,
- preferred output language,
- preferred output mode,
- default post-processing actions,
- audio-type presets such as lecture, meeting, personal note.

---

## 3. Capability Matrix

| Capability | Status | Notes |
|---|---|---|
| Long-audio upload/transcription | Implemented | Strong base |
| Progressive partial transcript | Implemented | Bale chat already uses it |
| Final transcript retrieval | Implemented | API exists |
| Chatbot status/cancel/history | Implemented | Needs polish, but usable |
| Mini app auth | Implemented | Good foundation |
| Mini app billing/usage/plans | Implemented | Most complete mini app area |
| Transcript archive UI | Missing | Important for management role |
| AI summaries | Missing | Planned only |
| AI tasks extraction | Missing | Planned only |
| AI translation | Missing | Planned only |
| Chaptering / topic structure | Missing | Important differentiation feature |
| Ask-this-audio Q&A | Missing | Important chatbot feature |
| Voice-note-to-clean-notes | Missing | Strong personal use-case feature |
| User preferences for AI behavior | Missing | Settings are placeholder-only |
| Mini app transcript/result views | Missing | Product-surface mismatch today |

---

## 4. Recommended Build Order

The first two phases should be tightly scoped around the existing strengths.

## Phase 1: Ship The First AI Product Layer

Goal:

- make every finished transcript immediately more useful.

### 4.1 Features to build

1. summary,
2. tasks extraction,
3. translation,
4. chapter/topic breakdown,
5. basic transcript history in mini app,
6. transcript detail/result view in mini app.

### 4.2 Why this phase first

- uses the current transcription foundation,
- upgrades chatbot value quickly,
- keeps product simple,
- starts turning mini app into actual management UI,
- covers voice notes, lectures, meetings, and personal dumps.

### 4.3 Backend work

Add or complete:

- `AiRun` persistence model and repositories,
- output persistence for `summary`, `tasks`, `translation`, `chapters`,
- queue tasks for AI processing,
- API endpoints to create AI runs,
- API endpoints to fetch AI outputs by transcription,
- usage metering hooks for AI runs.

Suggested module placement:

- new `src/sootak/modules/ai/` module, or
- extend `transcription` with a dedicated post-processing submodule.

Recommendation:

- create a dedicated `ai` module to avoid overloading transcription lifecycle logic.

### 4.4 Chatbot work

Add:

- post-completion action buttons:
  - summary,
  - tasks,
  - translate,
  - chapters,
  - open in mini app,
- follow-up command patterns,
- compact result formatting for each AI output.

### 4.5 Mini app work

Add screens:

- `HistoryView`,
- `TranscriptDetailView`,
- `AiOutputsView` or per-result sections,
- result deep linking from bot.

### 4.6 Refinement work required before or during phase 1

- complete usage summary in mini app balance endpoint,
- add real totals to usage/transactions responses,
- make `/settings` useful or move settings to mini app only,
- align docs and routing with actual mini app views.

---

## Phase 2: Ship Chat-Native Understanding And Personal Action

Goal:

- make the chatbot feel like an audio copilot, not just an upload bot.

### 5.1 Features to build

1. ask-this-audio Q&A,
2. voice-note-to-clean-notes,
3. decisions/deadlines/commitments extraction,
4. follow-up message drafts,
5. preference controls in mini app.

### 5.2 Why this phase second

- this is where differentiation becomes visible,
- it directly supports both understanding and execution,
- it fits your chatbot-first surface better than building web archive features first.

### 5.3 Backend work

Add:

- transcript-grounded Q&A endpoint/job flow,
- prompt templates by mode,
- structured extraction for decisions/deadlines/commitments,
- user preference persistence and retrieval.

### 5.4 Chatbot work

Add:

- natural prompts after completion,
- suggested follow-ups based on audio type,
- reusable actions like:
  - `summarize this`,
  - `extract tasks`,
  - `what deadlines are here?`,
  - `clean these notes`,
  - `translate to english`.

### 5.5 Mini app work

Add views/settings for:

- preferred language,
- preferred summary length,
- preferred output type,
- audio-type mode selection,
- saved outputs history.

---

## 6. What Not To Build Yet

Do not prioritize yet:

- multi-transcript semantic memory,
- cross-transcript compare,
- autonomous assistant behavior,
- full web app archive,
- enterprise collaboration features.

Reason:

- they add complexity before the chatbot-first single-user product loop is proven.

---

## 7. Recommended Priority List

### Priority 0: polish foundation

1. complete mini app management basics,
2. clean up placeholder settings/summary/totals,
3. align product surface naming and deep links.

### Priority 1: first AI layer

1. summary,
2. tasks,
3. translation,
4. chaptering,
5. transcript history and detail in mini app.

### Priority 2: chatbot product loop

1. ask-this-audio,
2. clean notes,
3. commitments/deadlines extraction,
4. follow-up drafts,
5. preferences.

---

## 8. Final Recommendation

The immediate product plan should be:

1. keep transcription as the platform strength,
2. add the first AI output layer on top of completed transcripts,
3. make the chatbot the place where users trigger and consume those outputs,
4. make the mini app the place where users review history and manage defaults.

In practical terms, the first two build phases should be:

1. `AI outputs + transcript history/detail`,
2. `chat-native Q&A + clean notes + personal action flows`.

That sequence matches the current codebase and moves Sootak toward the intended product identity with the least wasted work.
