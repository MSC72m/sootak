# Sootak Chatbot + Mini App PRD v1

## 1. Document Goal

This PRD defines the user-facing product for the first two AI phases of Sootak.

It is based on the current product direction:

- chatbot-first,
- individual users,
- long-audio first,
- faster time to value,
- both understanding and execution.

It also reflects current implementation reality:

- transcription and Bale chat flows already exist,
- mini app exists but is mostly billing/account management,
- AI product features are not yet shipped.

---

## 2. Product Summary

Sootak helps individuals send spoken audio and quickly turn it into understanding and action.

Primary use cases:

- voice notes,
- lectures,
- meetings,
- personal brain dumps.

Primary surfaces:

- chatbot for sending audio and receiving results,
- mini app for managing history, outputs, and preferences.

---

## 3. Target User

Primary target:

- an individual who regularly captures information by voice.

User examples:

- student recording lectures,
- professional forwarding meeting audio,
- founder dictating ideas,
- person using voice for planning and memory.

---

## 4. User Problems

Users struggle to:

1. process long audio quickly,
2. remember what matters,
3. find important sections later,
4. turn audio into action,
5. use voice as a reliable personal workflow.

---

## 5. Product Goals

## 5.1 Phase 1 goals

1. make every transcript more useful,
2. reduce relistening,
3. let users consume AI outputs inside chat,
4. let users review transcripts/results in mini app.

## 5.2 Phase 2 goals

1. make chat interactions feel like an audio copilot,
2. help users convert audio into tasks and next steps,
3. add personalization for repeat use.

---

## 6. Non-Goals

Not in the first two phases:

- team collaboration,
- enterprise admin workflows,
- autonomous general agent behavior,
- full web app as a primary surface,
- cross-transcript memory features.

---

## 7. User Stories

## 7.1 Voice note stories

- As a user, I want to send a voice note and get a clean summary.
- As a user, I want my brain dump turned into structured notes and tasks.
- As a user, I want to ask follow-up questions without replaying the whole note.

## 7.2 Lecture stories

- As a student, I want a long lecture turned into chapters and study notes.
- As a student, I want to find important points and deadlines quickly.

## 7.3 Meeting stories

- As a user, I want meeting recordings turned into decisions and action items.
- As a user, I want a ready-to-send follow-up summary.

## 7.4 Management stories

- As a user, I want to review my transcript history in the mini app.
- As a user, I want to reopen previous AI outputs.
- As a user, I want to control my default language and output style.

---

## 8. Phase 1 Scope

## 8.1 Chatbot functionality

After a transcript finishes, the chatbot should offer:

- summary,
- tasks,
- translation,
- chapters,
- open in mini app.

User interaction model:

1. user sends audio,
2. bot acknowledges upload and progress,
3. bot streams partial transcript when available,
4. bot marks completion,
5. bot presents suggested AI actions,
6. user taps an action or sends a short follow-up command.

## 8.2 AI outputs in scope

- short summary,
- detailed summary,
- action items/tasks,
- translation,
- chapter/topic breakdown.

## 8.3 Mini app functionality

Mini app phase 1 should add:

- transcript history list,
- transcript detail page,
- AI outputs section on transcript detail,
- simple result deep links from chat.

## 8.4 Data shown in transcript detail

- transcript title or generated label,
- created date,
- duration,
- transcription status,
- transcript text,
- available AI outputs,
- actions to regenerate or switch output mode later.

---

## 9. Phase 2 Scope

## 9.1 Chatbot functionality

The chatbot should support conversational follow-up on a completed recording.

In scope:

- ask-this-audio,
- clean notes from voice dumps,
- decisions/deadlines/commitments extraction,
- follow-up draft generation.

## 9.2 Preference management

Mini app should allow:

- preferred output language,
- preferred summary length,
- preferred output style,
- preferred mode such as lecture, meeting, personal note.

## 9.3 Saved output management

Users should be able to:

- reopen summaries,
- reopen tasks,
- reopen translations,
- see which outputs exist per transcript.

---

## 10. UX Requirements

## 10.1 Chatbot UX principles

1. minimal typing,
2. useful suggestions,
3. fast visible progress,
4. concise output formatting,
5. low-friction repeat usage.

## 10.2 Mini app UX principles

1. lightweight management, not heavy editing,
2. mobile-first,
3. fast resume from deep links,
4. clear separation between account/billing and content/results,
5. accessible history and preferences.

---

## 11. Detailed User Flows

## 11.1 Phase 1 chatbot flow: voice note to summary/tasks

1. User sends a voice note.
2. Bot confirms receipt.
3. Bot shows upload/transcription progress.
4. Bot sends partial transcript snippets while processing.
5. Bot sends completion state.
6. Bot shows action buttons:
   - Summary
   - Tasks
   - Translate
   - Chapters
   - Open in Mini App
7. User taps `Tasks`.
8. Bot returns task list.
9. Bot suggests next step:
   - `Clean notes`
   - `Ask a question`
   - `Open full result`

## 11.2 Phase 1 lecture flow

1. User uploads lecture audio.
2. Bot shows progress and partial transcript.
3. Bot finishes with suggested actions.
4. User requests `Chapters`.
5. Bot returns topic breakdown.
6. User requests `Detailed summary`.
7. Bot returns lecture notes.
8. User opens mini app to review full transcript.

## 11.3 Phase 2 personal note flow

1. User sends a brain dump.
2. Bot finishes transcript.
3. Bot offers:
   - Clean notes
   - Tasks
   - Ask this audio
4. User taps `Clean notes`.
5. Bot returns structured notes.
6. User asks `What should I do next?`
7. Bot returns prioritized next steps.

## 11.4 Mini app flow: history to transcript detail

1. User opens mini app.
2. Default landing remains account/balance for now or shifts to history later.
3. User enters `History`.
4. User sees recent transcripts with status and type.
5. User taps one transcript.
6. User sees full transcript and available AI outputs.
7. User switches between summary/tasks/translation/chapters.

---

## 12. Information Architecture

## 12.1 Chatbot actions

Primary actions after transcript completion:

- Summary
- Tasks
- Translate
- Chapters
- Open Mini App

Secondary actions in phase 2:

- Ask this audio
- Clean notes
- Decisions
- Deadlines
- Draft follow-up

## 12.2 Mini app navigation target state

Recommended navigation after phase 1:

- History
- Balance
- Usage
- Plans
- Transactions
- Settings

Recommended transcript detail sections:

- Transcript
- Summary
- Tasks
- Translation
- Chapters

---

## 13. Functional Requirements

## 13.1 Chatbot requirements

1. Bot must continue to support upload, progress, partial transcript, result, cancel, and history.
2. Bot must provide AI action prompts after transcript completion.
3. Bot must allow users to request at least summary, tasks, translation, and chapters in phase 1.
4. Bot must support transcript-grounded Q&A in phase 2.
5. Bot responses must be readable in short message form.

## 13.2 Mini app requirements

1. Mini app must preserve current billing/account views.
2. Mini app must add transcript history and transcript detail in phase 1.
3. Mini app must expose saved AI outputs tied to a transcription.
4. Mini app must expose preference controls in phase 2.
5. Mini app deep links from chat must open the intended transcript or destination.

## 13.3 Backend/API requirements

1. System must persist multiple AI outputs per transcription.
2. System must support user-triggered AI generation jobs.
3. System must expose result retrieval APIs for mini app and chatbot use.
4. System must meter AI usage for future billing consistency.

---

## 14. Success Metrics

## 14.1 Phase 1

- % of completed transcripts that trigger at least one AI action
- summary usage rate
- tasks usage rate
- mini app transcript-detail open rate
- repeat usage within 7 days

## 14.2 Phase 2

- ask-this-audio usage rate
- clean-notes usage rate
- % of users setting preferences
- repeat usage on personal voice notes

---

## 15. Open Product Decisions

These should be finalized during implementation planning:

1. Should summary/tasks/chapters be generated automatically on completion or only on user request?
2. Should the mini app default landing remain billing-first or shift to history-first once transcript views exist?
3. Should audio type be user-selected, inferred, or both?
4. How much of Q&A should be freeform versus button-led in chat?

Current recommendation:

- keep heavy AI outputs user-triggered first,
- keep mini app billing views but add history as a first-class section,
- allow optional mode selection later,
- combine buttons with freeform chat prompts.

---

## 16. Final Recommendation

The first user-facing product release should not attempt to be a full AI assistant.

It should feel like this:

1. send audio,
2. get transcript fast,
3. get useful AI outputs in chat,
4. open mini app for history and management.

That is the clearest path from the current implementation to a strong product experience.
