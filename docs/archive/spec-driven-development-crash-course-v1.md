# Spec-Driven Development Crash Course v1

## 1. Why This Exists

This document is a practical crash course for learning spec-driven development while using AI.

Core rule:

**AI should implement only after you have designed the contract, behavior, boundaries, tests, and failure cases yourself.**

That means your job is not only to say what feature to build.
Your job is to define:

- what should exist,
- why it should exist,
- where it should live,
- how it interacts with other parts,
- how it fails,
- how it is tested,
- how it evolves safely.

That is engineering judgment.

---

## 2. What Spec-Driven Development Means

Spec-driven development means you write the intended behavior and boundaries before writing the implementation.

A spec is not just a vague product idea.
A useful spec describes:

1. the problem,
2. the scope,
3. the public contract,
4. the expected behavior,
5. the side effects,
6. the failure modes,
7. the tests,
8. the constraints and tradeoffs.

In practice, it means:

- define inputs before code,
- define outputs before code,
- define errors before code,
- define invariants before code,
- define tests before code,
- then implement internals.

---

## 3. What "Designing The Contract" Actually Means

When people say "design the contract", they mean the stable boundary other code depends on.

That can include:

- API request/response schemas,
- function or service interfaces,
- events published to a queue,
- database DTOs,
- command/query objects,
- result types,
- error categories,
- state transitions.

Example:

```python
class SummaryService(Protocol):
    async def create_summary(self, input: CreateSummaryInput) -> CreateSummaryResult: ...


class CreateSummaryInput(BaseModel):
    transcription_id: str
    user_id: str
    style: Literal["short", "detailed"]


class CreateSummaryResult(BaseModel):
    ai_run_id: str
    status: Literal["queued", "completed"]
```

The contract tells you:

- what the caller must provide,
- what the callee promises back,
- what is allowed to change internally,
- what must remain stable.

If you do this first, implementation becomes much easier to reason about.

---

## 4. The Design Checklist For Any Feature

Before implementation, write these sections.

## 4.1 Problem

What user or system problem are we solving?

Example:

- users need a summary after transcription without reading the entire transcript.

## 4.2 Non-goals

What are we explicitly not solving yet?

Example:

- no cross-transcript memory,
- no automatic summary generation for every transcription,
- no multi-language summary styles beyond initial set.

## 4.3 Inputs

What data enters the feature?

Examples:

- `transcription_id`,
- `user_id`,
- output style,
- locale,
- idempotency key.

## 4.4 Outputs

What must be returned, persisted, or emitted?

Examples:

- API response,
- AI run row,
- output row,
- queue message,
- usage event.

## 4.5 Side Effects

What does the feature change outside itself?

Examples:

- database writes,
- queue publish,
- external LLM call,
- mini app data availability,
- billing usage deduction,
- audit logs.

## 4.6 Constraints

What limits must the implementation respect?

Examples:

- transcript must already be completed,
- only owner can request output,
- operation must be idempotent,
- response must fit chat formatting limits,
- expensive AI calls should remain user-triggered.

## 4.7 Failure Modes

What can go wrong?

Examples:

- invalid transcription id,
- unauthorized request,
- duplicate request,
- model timeout,
- malformed structured output,
- database write fails after provider success,
- user cancels while job is queued.

## 4.8 Acceptance Criteria

How do we know it is done?

Examples:

- valid request creates AI run,
- failed model call marks run failed,
- repeated idempotent request does not duplicate result,
- output is visible to chat and mini app,
- tests cover happy path and failure paths.

---

## 5. The Difference Between Interface, Behavior, and Internals

This distinction matters a lot.

## 5.1 Interface

The boundary the outside world calls.

Examples:

- `POST /v1/transcriptions/{id}/summary`
- `SummaryService.create_summary(...)`
- `summary.generate.v1` event

## 5.2 Behavior

What the system should do when the interface is used.

Examples:

- reject non-completed transcripts,
- enqueue summary generation,
- mark AI run `failed` on parse error,
- persist structured summary output,
- return existing result on duplicate idempotent request.

## 5.3 Internals

The implementation details used to produce the behavior.

Examples:

- OpenAI SDK call,
- Pydantic parsing,
- retry logic,
- repository methods,
- prompt templates.

Key lesson:

You should decide interface and behavior first.
AI can help with internals later.

---

## 6. A Good Feature Spec Template

Use this for each non-trivial feature.

```md
# Feature: <name>

## Problem

## User Value

## Non-goals

## Trigger / Entry Points
- API endpoint
- Chat action
- Mini app action

## Inputs

## Outputs

## State Changes

## Side Effects

## Authorization Rules

## Validation Rules

## Idempotency / Retry Rules

## Failure Modes

## Observability
- logs
- metrics
- traces

## Public Contracts
- DTOs
- API schemas
- event schemas

## Test Cases
- happy path
- invalid input
- auth failure
- dependency timeout
- duplicate request
- structured output parse failure
- persistence failure

## Open Questions

## Acceptance Criteria
```

---

## 7. How To Design Boundaries

When designing a new module or feature, ask:

1. What does this module own?
2. What must this module never own?
3. What inputs should cross into it?
4. What outputs should leave it?
5. Which side effects are allowed here?
6. What data should be hidden from other modules?
7. What rules belong in domain logic versus adapters?

For this repo, examples might be:

- `transcription` owns raw transcription lifecycle,
- `ai` should own post-processing runs and outputs,
- `billing` owns usage and credits,
- `clients/bale` owns platform-specific chat formatting and orchestration,
- `miniapp` owns presentation and user controls.

That separation prevents business logic from leaking everywhere.

---

## 8. How To Design Data Contracts

For data contracts, define:

1. field names,
2. field meaning,
3. required vs optional,
4. validation rules,
5. default behavior,
6. versioning needs,
7. backward-compatibility expectations.

Example DTO design questions:

- should `style` be free text or enum?
- should `translation_language` be required or defaulted?
- should `status` be open-ended or constrained?
- should failure information be explicit or hidden?

Prefer explicit, typed models over vague dictionaries.

That is why `pydantic` is useful here.

---

## 9. How To Design Behavior Before Code

Write the feature as a behavior table.

Example:

| Condition | Expected behavior |
|---|---|
| transcript completed, valid request | AI run created and queued |
| transcript missing | return not found |
| transcript not completed | return conflict |
| duplicate request with same idempotency key | return existing run |
| model output invalid | mark run failed with parse error |
| usage denied | return quota/entitlement error |

This is powerful because it becomes your test plan.

---

## 10. How To Think About Failure Cases

Senior engineering means designing failure behavior intentionally.

For every feature, ask:

1. What happens if input is invalid?
2. What happens if a dependency times out?
3. What happens if we retry?
4. What happens if we succeed externally but fail internally?
5. What happens if this runs twice?
6. What happens if the user no longer has permission?
7. What happens if partial data was already written?

Common categories:

- validation failure,
- authorization failure,
- dependency failure,
- persistence failure,
- idempotency/race issue,
- parsing/contract mismatch,
- state transition violation.

---

## 11. How To Write Tests Before Internals

At minimum, define tests under these buckets:

## 11.1 Happy path

- valid request succeeds.

## 11.2 Invalid input

- missing required field,
- bad enum,
- malformed identifier.

## 11.3 Authorization

- wrong user cannot access resource.

## 11.4 State rules

- cannot summarize incomplete transcript.

## 11.5 Dependency failure

- provider timeout,
- malformed provider payload,
- parse failure.

## 11.6 Idempotency

- same request does not create duplicate outputs.

## 11.7 Persistence failure

- output write fails after model response.

## 11.8 Regression tests

- any previous bug should become a named test.

Good pattern:

1. define test names yourself,
2. define expected outcomes yourself,
3. let AI help write test code only after behavior is locked.

---

## 12. What Spec-Driven Development Looks Like In This Repo

For Sootak, a feature should usually produce several artifacts before implementation:

1. product spec or feature note,
2. API contract,
3. DTO models,
4. repository/service interface design,
5. state transition rules,
6. failure mode list,
7. test plan,
8. module documentation updates.

Example for `summary` feature:

- product behavior doc,
- `POST /v1/transcriptions/{id}/summary` contract,
- `CreateSummaryInput` and `SummaryOutput` pydantic models,
- `AiRunRepository` interface,
- worker task payload schema,
- tests for duplicate requests, invalid transcript state, parse failure, success.

Only then should the implementation be delegated.

---

## 13. How To Use AI In A Spec-Driven Way

Use AI in this sequence.

## 13.1 First ask AI to critique your spec

Prompt style:

```md
Review this spec only.
Do not write code.

Find:
- unclear requirements
- missing edge cases
- missing tests
- bad boundaries
- hidden side effects
- production risks
```

## 13.2 Then ask AI to help refine tests

Prompt style:

```md
Given this spec, propose missing test cases.
Do not change the public contract.
```

## 13.3 Then ask AI to implement internals only

Prompt style:

```md
Implement only the internals needed to satisfy this contract and these tests.
Do not change public interfaces.
Do not add dependencies.
Explain assumptions before coding.
```

That keeps you in the engineer role.

---

## 14. OpenSpec And Spec Formats

"OpenSpec" can mean different things depending on context, but the practical lesson is simple:

- make the specification explicit,
- make it reviewable,
- make it versioned in the repo,
- separate behavior from implementation.

You do not need a complicated formalism to start.
In this repo, a good starting structure is:

- `docs/features/<feature-name>.md`
- `docs/api/<feature-name>-contract.md`
- `docs/testing/<feature-name>-test-plan.md`
- `src/sootak/modules/<module>/MODULE.md`

If you later want a stricter RFC/spec format, that can be added on top.

---

## 15. Practical Recommendations For The AI Stack

Your current instinct is reasonable:

- OpenAI SDK,
- Pydantic models for structured output,
- a few tool calls,
- explicit boundaries.

That is enough for an initial version.

Why this is a good starting point:

- low abstraction overhead,
- you stay close to the raw contracts,
- Pydantic gives explicit schemas and validation,
- easier to debug than a more magical framework.

When `pydantic-ai` may be worth exploring:

- if you want typed agent workflows,
- if you want structured outputs plus tools in one layer,
- if you want lighter orchestration than building your own abstractions,
- if the team is comfortable with another framework dependency.

Recommendation:

1. start with OpenAI SDK + Pydantic first,
2. design clean interfaces around the model client,
3. evaluate `pydantic-ai` only after the first one or two AI flows are clearly understood.

Do not use framework choice as a substitute for design.

---

## 16. Suggested Learning Path

## 16.1 First concepts to learn

1. contract design,
2. DTO modeling,
3. state machines,
4. idempotency,
5. testing layers,
6. failure mode design,
7. modular boundaries,
8. observability basics.

## 16.2 Good deliberate-practice exercise

For one feature:

1. write the spec,
2. write DTOs,
3. write test cases,
4. ask AI to critique spec,
5. ask AI to implement internals,
6. review implementation,
7. update module docs.

Repeat this loop until it becomes natural.

---

## 17. Resource List

## 17.1 Articles and reports

- DORA 2025 report on AI-assisted development:
  - `https://dora.dev/research/2025/dora-report/`
- AI code review / agentic review paper:
  - `https://arxiv.org/abs/2605.17548`

## 17.2 Testing and design references

- Martin Fowler on test doubles and architecture:
  - `https://martinfowler.com/`
- Cosmic Python for boundaries, repository pattern, and domain modeling:
  - `https://www.cosmicpython.com/`
- Refactoring Guru for patterns and code smells:
  - `https://refactoring.guru/`

## 17.3 Videos / courses to search for

Search topics on YouTube or course platforms:

- `spec driven development`
- `test driven development crash course`
- `contract testing tutorial`
- `hexagonal architecture python`
- `domain driven design basics`
- `idempotency distributed systems`
- `pydantic structured output openai`

## 17.4 AI framework references

- OpenAI API / SDK docs
- Pydantic docs
- Pydantic AI docs

---

## 18. Final Rule Set

For your next features, follow this discipline:

1. no implementation before spec,
2. no AI implementation before contracts,
3. no contracts before problem/scope is clear,
4. no tests written blindly after the fact,
5. no merging code you cannot explain,
6. no module without written ownership and failure notes.

If you do that consistently, AI becomes a practice multiplier instead of a skill replacement.
