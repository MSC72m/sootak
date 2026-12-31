# Sootak AI Product Direction v1

## 1. Executive Summary

Sootak should not position itself as a generic transcription tool.
Transcription is the infrastructure layer that enables the actual product.

The product direction should combine three ideas into one consumer-first system:

1. a messaging-first audio copilot,
2. a long-audio understanding tool,
3. a voice-to-tasks personal assistant.

Unified thesis:

**Sootak is an AI audio inbox for individuals.**

Users send voice notes, lectures, meetings, and personal recordings into a chatbot. Sootak turns that audio into useful outputs quickly: transcript, summary, chapters, tasks, answers, reminders, and follow-up actions. A mini app manages preferences, history, billing, and advanced controls. A fuller web app can come later.

Primary wedge:

- better long-audio UX,
- faster transcription,
- chatbot-first interaction,
- useful post-transcription actions.

---

## 2. Product Direction

## 2.1 Core Product Identity

Sootak should be designed as a personal AI audio companion, not only a meeting notes tool.

It should support:

- voice notes,
- lectures,
- meetings,
- personal brain dumps,
- interview-style recordings,
- other long-form spoken audio.

The product should feel natural inside chat first:

- user sends audio,
- user gets immediate progress,
- user receives partial transcript early,
- user requests or receives AI outputs,
- user continues by asking follow-up questions or turning content into actions.

## 2.2 Product Surfaces

### Chatbot (primary)

Main user experience and primary growth surface.

Best for:

- sending audio,
- receiving transcript and summaries,
- asking follow-up questions,
- creating tasks/reminders from speech,
- fast daily usage.

### Mini App (secondary)

Management and control surface.

Best for:

- history,
- settings and preferences,
- language/output style,
- plan/usage/billing,
- saved outputs,
- task review and editing,
- advanced actions.

### Full Web App (later)

Should come after chatbot and mini app workflows are validated.

Best for:

- deep archive browsing,
- richer search,
- multi-recording comparison,
- larger editing/review workflows.

---

## 3. User and Jobs To Be Done

## 3.1 Target User

Primary target:

- individual users.

These users may be:

- students,
- professionals,
- founders,
- researchers,
- freelancers,
- people who think out loud and use voice as input.

## 3.2 Core Jobs To Be Done

Users want Sootak to help them:

1. understand long audio quickly,
2. avoid relistening to everything,
3. capture what matters,
4. turn spoken information into useful outputs,
5. turn spoken intentions into action.

Common user intents:

- "Summarize this lecture."
- "What were the important points?"
- "What tasks did I mention?"
- "What decisions were made in this meeting?"
- "Translate this audio."
- "Find the part about pricing / homework / deadlines."
- "Turn this brain dump into a clean to-do list."

---

## 4. Market View

## 4.1 What Similar Apps Commonly Do

Most competitors focus on:

- transcription,
- summaries,
- action items,
- searchable transcripts,
- meeting bots,
- team collaboration,
- CRM and workspace integrations.

Representative products:

- Otter.ai,
- Fireflies.ai,
- Fathom,
- tl;dv,
- Grain,
- Notta.

## 4.2 What They Are Strong At

- scheduled meeting capture,
- desktop/team workflows,
- meeting summaries,
- sales and team reporting,
- exports into business tools.

## 4.3 What Is Missing In The Market

The biggest gaps relevant to Sootak are:

1. weak support for non-meeting long audio,
2. weak messaging-native UX,
3. weak consumer-first positioning,
4. too much summarization and not enough execution,
5. poor handling of messy personal voice input,
6. limited lightweight mobile-first experiences.

This creates an opening for Sootak to own:

- long audio for everyday people,
- chat-native AI interaction,
- voice-to-understanding plus voice-to-action.

---

## 5. Unified Product Thesis

The three directions should not be treated as separate products. They should be combined into one stack of value.

## 5.1 Layer 1: Messaging-First Audio Copilot

Purpose:

- make sending and understanding audio frictionless.

Core value:

- transcript,
- summary,
- question answering,
- fast back-and-forth in chat.

## 5.2 Layer 2: Long-Audio Understanding Engine

Purpose:

- make long recordings navigable and useful.

Core value:

- chaptering,
- key moments,
- topic extraction,
- important quote/segment discovery,
- structured understanding of large recordings.

## 5.3 Layer 3: Voice-To-Tasks Assistant

Purpose:

- convert speech into next actions.

Core value:

- tasks,
- reminders,
- priorities,
- follow-up drafts,
- personal productivity outputs.

## 5.4 Combined Product Narrative

The user journey should be:

1. send audio,
2. get transcript fast,
3. understand key content without replaying everything,
4. ask questions about it,
5. turn what matters into tasks or outputs.

That full chain is the real product.

---

## 6. Product Principles

1. Chat-first, not dashboard-first.
2. Long audio is a first-class use case.
3. Speed matters: show progress and useful partial outputs early.
4. AI should reduce listening and thinking effort.
5. Outputs should be actionable, not just descriptive.
6. Heavy AI should be optional or user-triggered when cost matters.
7. Mini app exists to manage and refine, not replace the chatbot.

---

## 7. Feature Model

## 7.1 Core Input Capabilities

- audio upload,
- forwarded voice notes,
- long recording support,
- common audio format support,
- reliable transcription status/progress,
- partial transcript delivery.

## 7.2 Understanding Features

These should be the first AI layer after raw transcription.

- short summary,
- detailed summary,
- chapter/topic segmentation,
- key points,
- decisions made,
- important dates / names / numbers,
- translation,
- ask questions about one recording,
- quote extraction,
- key moment detection.

## 7.3 Action Features

These convert speech into execution.

- task extraction,
- reminder extraction,
- priority suggestions,
- follow-up message drafting,
- checklist creation,
- personal notes cleanup,
- lecture study notes,
- meeting recap formatting,
- "what should I do next?" guidance.

## 7.4 Archive and Memory Features

These are later-stage but important.

- searchable history,
- filter by audio type,
- saved summaries,
- saved tasks,
- semantic search across recordings,
- compare multiple recordings,
- recurring topic detection.

## 7.5 Personalization Features

- preferred output language,
- preferred summary length,
- default output style,
- audio type selection or auto-detection,
- custom prompt templates,
- domain modes such as lecture, meeting, personal notes.

---

## 8. Recommended AI Outputs

## 8.1 Must-Have Outputs

These should define the first product version beyond transcription.

1. transcript,
2. short summary,
3. detailed summary,
4. tasks/action items,
5. translation,
6. chapter breakdown,
7. ask-this-audio Q&A.

## 8.2 High-Value Outputs

These are likely to improve retention and perceived intelligence.

1. key moments,
2. deadlines and commitments,
3. decisions made,
4. quote snippets,
5. follow-up message drafts,
6. study notes from lectures,
7. cleaned-up notes from personal voice dumps.

## 8.3 Later Outputs

1. cross-audio search,
2. compare two recordings,
3. weekly memory digests,
4. recurring task extraction,
5. audio-based personal knowledge base.

---

## 9. User Experience Flows

## 9.1 Voice Note Flow

1. User sends a voice note.
2. Bot replies with processing status.
3. Bot sends early partial transcript.
4. Bot sends suggested actions:
   - summary,
   - tasks,
   - clean notes,
   - ask questions.
5. User chooses one or asks a freeform question.

## 9.2 Lecture Flow

1. User uploads long lecture audio.
2. Bot shows progress and estimated completion.
3. Final outputs include:
   - transcript,
   - chapter breakdown,
   - concise summary,
   - detailed study notes,
   - quiz or review prompts later.

## 9.3 Meeting Flow

1. User uploads a meeting recording.
2. Bot returns:
   - summary,
   - decisions,
   - action items,
   - follow-up draft.
3. User asks:
   - "What did Ali commit to?"
   - "What were the deadlines?"
   - "Translate the outcome to English."

## 9.4 Personal Brain Dump Flow

1. User records ideas or daily thoughts.
2. Bot converts them into:
   - cleaned notes,
   - grouped tasks,
   - priorities,
   - reminders,
   - next-step suggestions.

---

## 10. Differentiation Strategy

Sootak should differentiate on the following dimensions:

## 10.1 Better Long-Audio UX

This is one of the strongest wedges.

Examples:

- fast partial transcript updates,
- chaptering for long recordings,
- jump-to-topic outputs,
- key moment extraction,
- easier navigation of 30-180 minute recordings,
- useful outputs before full processing completes.

## 10.2 Faster Time To Value

Not only raw ASR speed, but perceived speed.

Examples:

- early progress feedback,
- partial text quickly,
- fast first summary when enough transcript is available,
- action suggestions immediately after completion.

## 10.3 Chat-Native Simplicity

The product should feel usable without teaching people a dashboard.

Examples:

- one message in, useful result out,
- suggested follow-up buttons,
- natural language commands,
- low-friction repeat use.

## 10.4 Better Personal Utility

Most competitors are designed for teams and meetings.
Sootak should feel useful for one person every day.

---

## 11. Risks and Product Traps

## 11.1 Risk: Becoming "Just Another Transcriber"

Mitigation:

- make post-transcription outputs central,
- lead with use cases, not only transcript quality.

## 11.2 Risk: Becoming Too Broad

Mitigation:

- unify all use cases under one model: audio inbox -> understand -> act.

## 11.3 Risk: Overbuilding Agent Behavior Too Early

Mitigation:

- start with structured helpful actions,
- delay full autonomous agent workflows.

## 11.4 Risk: High AI Cost and Latency

Mitigation:

- keep heavy outputs optional,
- use cheaper deterministic processing where possible,
- reserve richer AI runs for explicit user requests or premium plans.

---

## 12. MVP Recommendation

The first real AI product release beyond transcription should include:

1. transcript,
2. short summary,
3. detailed summary,
4. tasks extraction,
5. translation,
6. chaptering,
7. ask questions about one transcript,
8. voice-note-to-clean-notes output.

This set covers the three product directions in one package.

Why this MVP is correct:

- it serves voice notes,
- it serves lectures,
- it serves meetings,
- it serves personal productivity,
- it extends current architecture naturally,
- it avoids premature full-agent complexity.

---

## 13. Phased Roadmap

## Phase 1: AI Utility Layer

Goal:

- make every transcript immediately more useful.

Ship:

- summaries,
- tasks,
- translation,
- chaptering,
- Q&A over a single transcript,
- basic preferences in mini app.

## Phase 2: Audio Navigation and Action Layer

Goal:

- reduce relistening and increase execution.

Ship:

- key moments,
- decisions/deadlines extraction,
- cleaned-up personal notes,
- follow-up drafts,
- stronger voice-note workflows,
- searchable history.

## Phase 3: Personal Audio Memory Layer

Goal:

- turn many recordings into a useful personal archive.

Ship:

- semantic search across recordings,
- compare recordings,
- recurring themes/tasks,
- weekly digest,
- stronger personalization.

## Phase 4: Advanced Assistant Layer

Goal:

- move from extraction into guided execution.

Ship:

- reminder integrations,
- task syncing,
- routines based on repeated voice behavior,
- optional proactive assistant behaviors.

---

## 14. Spec: Functional Requirements

## 14.1 Input and Processing

1. Users can submit long audio through chatbot.
2. System supports voice notes, meetings, lectures, and personal recordings.
3. System provides visible processing state and progress.
4. System delivers partial transcript as soon as practical.
5. Final transcript remains the canonical base artifact for later AI runs.

## 14.2 AI Understanding Outputs

1. Users can request short summary.
2. Users can request detailed summary.
3. Users can request tasks/action items extraction.
4. Users can request translation.
5. Users can request chapter/topic breakdown.
6. Users can ask follow-up questions about the transcript.
7. Outputs should be formatted for chat readability first.

## 14.3 Action Outputs

1. Users can convert personal voice notes into cleaned notes.
2. Users can extract tasks/reminders from recordings.
3. Users can generate follow-up drafts from meeting content.
4. Users can identify commitments, deadlines, and decisions.

## 14.4 Mini App Management

1. Users can manage preferences.
2. Users can review transcript history.
3. Users can access prior AI outputs.
4. Users can configure default output styles and language.
5. Users can inspect plan/usage/billing information.

## 14.5 Future Web App

1. Web app should support richer archive and search workflows.
2. Web app should not be required for core chatbot value.

---

## 15. Spec: Non-Functional Requirements

1. Long-audio handling must remain a first-class constraint.
2. Time to first useful output should be optimized, not only final completion time.
3. AI outputs should be separable from raw transcription for cost control.
4. Chat responses must remain concise and readable.
5. User history and settings should persist across sessions.
6. The system should support gradual expansion from chatbot to mini app to web app.

---

## 16. Final Recommendation

Sootak should pursue all three directions, but as one coherent product:

- chatbot-first audio copilot,
- long-audio understanding engine,
- voice-to-task personal assistant.

The right product paper summary is:

**Sootak helps individuals send any spoken audio and quickly turn it into understanding and action.**

It wins by being:

- faster to use,
- better for long audio,
- more natural in chat,
- more useful after transcription than typical competitors.

This gives Sootak a stronger identity than "transcription app" and a more defensible direction than a generic AI assistant.
