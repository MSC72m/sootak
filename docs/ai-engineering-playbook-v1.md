# AI Engineering Playbook v1

## 1. Purpose

This document defines how to use AI in this repo without giving up engineering judgment.

The goal is not to stop using AI.
The goal is to use AI as:

- a junior implementer,
- a reviewer,
- a sparring partner,
- a documentation helper,

while the human remains responsible for:

- requirements,
- contracts,
- boundaries,
- tests,
- tradeoffs,
- quality gates,
- final decisions.

---

## 2. The Operating Principle

For non-trivial work:

**human designs, AI implements under constraints.**

That means:

- humans define the module responsibility,
- humans define public contracts,
- humans define behavior,
- humans define tests and edge cases,
- AI may then implement internals,
- humans review and decide whether code is acceptable.

---

## 3. What The Human Must Own

The human must decide:

1. why a feature exists,
2. what scope it has,
3. where it belongs,
4. what interface it exposes,
5. what data it accepts and returns,
6. what side effects are allowed,
7. how errors must behave,
8. how it is tested,
9. what tradeoffs are accepted,
10. what is out of scope.

Never fully delegate these decisions.

---

## 4. What AI May Do

AI may help with:

- refining specs,
- identifying missing edge cases,
- generating DTO classes,
- implementing service internals,
- writing test code from an approved test plan,
- suggesting refactors,
- reviewing for obvious issues,
- drafting documentation updates.

AI must not silently redefine the feature.

---

## 5. Required Repo Documents

For this workflow to stay healthy, the repo should have explicit context documents.

## 5.1 Global docs

Recommended files:

- `AGENT.md`
- `docs/architecture.md`
- `docs/domain.md`
- `docs/testing.md`
- `docs/runbook.md`
- `docs/decisions/ADR-xxxx-*.md`

## 5.2 Per-module docs

Recommended files:

- `src/sootak/modules/transcription/MODULE.md`
- `src/sootak/modules/ai/MODULE.md`
- `src/sootak/modules/billing/MODULE.md`
- `src/sootak/modules/clients/bale/MODULE.md`
- `src/sootak/modules/miniapp/MODULE.md`

## 5.3 Feature/spec docs

Recommended files:

- `docs/features/<feature>.md`
- `docs/testing/<feature>-test-plan.md`
- `docs/api/<feature>-contract.md`

These documents reduce context loss for both humans and agents.

---

## 6. Recommended `AGENT.md` Shape

Use `AGENT.md` to constrain AI behavior globally.

Suggested structure:

```md
# Agent Rules

## Role
You are an implementation assistant.
The human owns architecture, contracts, tests, and final decisions.

## Before coding
Restate:
- files to touch
- behavior to change
- tests expected to pass
- assumptions
- risks

## Hard constraints
- Do not change public interfaces unless explicitly asked.
- Do not add dependencies without approval.
- Do not remove or weaken tests.
- Do not swallow errors silently.
- Do not bypass validation or authorization.
- Do not change schema without migration notes.
- Prefer small reviewable changes.

## After coding
Explain:
- what changed
- why it changed
- how it is tested
- remaining risks
```

This is how you keep AI from freelancing the architecture.

---

## 7. Recommended `MODULE.md` Shape

Each module should document what it owns and how it behaves.

Suggested structure:

```md
# Module: <name>

## Responsibility

## Non-responsibilities

## Public interfaces

## Domain concepts

## Invariants

## Side effects

## Failure modes

## Dependencies

## Testing strategy

## Operational notes

## Common pitfalls
```

Why this matters:

- helps humans remember module intent,
- helps AI avoid violating boundaries,
- makes code reuse more deliberate,
- prevents context drift over time.

---

## 8. What `skills.md` Should Mean In Practice

Use a `skills.md`-style document when a module has repeated patterns an AI should follow.

Examples:

- how to design queue payloads,
- how to write repository tests,
- how to handle idempotency,
- how to structure Bale adapter actions,
- how to parse structured LLM output safely.

A good skill doc should contain:

1. the pattern,
2. when to use it,
3. when not to use it,
4. common failure cases,
5. test requirements,
6. example implementation shape.

Example topics for this repo:

- `skills/transcription-jobs.md`
- `skills/ai-output-parsing.md`
- `skills/bale-chat-actions.md`
- `skills/repository-tests.md`
- `skills/pydantic-dto-design.md`

---

## 9. The Safe AI Workflow

Use this sequence for non-trivial work.

## 9.1 Stage 1: Human writes the feature spec

Human creates:

- problem statement,
- scope and non-goals,
- contracts,
- side effects,
- failure modes,
- test cases.

## 9.2 Stage 2: AI critiques the design

Ask AI to review for:

- missing requirements,
- missing edge cases,
- bad boundaries,
- hidden side effects,
- security/privacy risks,
- weak tests.

## 9.3 Stage 3: Human updates the spec

Human decides what feedback to accept.

## 9.4 Stage 4: AI implements internals only

AI may then:

- add internal code,
- write tests from approved cases,
- wire dependencies,
- keep within existing boundaries.

## 9.5 Stage 5: Human reviews like a code review

Review questions:

- is this the simplest correct solution?
- did logic land in the right layer?
- were errors handled explicitly?
- is idempotency preserved?
- is the code maintainable in 6 months?
- would this survive production failures?

---

## 10. How To Hand AI An Implementation Task

Bad handoff:

```md
Build the summary feature.
```

Good handoff:

```md
Implement only the internals for this approved spec.

Constraints:
- Do not change public interfaces.
- Do not add dependencies.
- Do not change test expectations.
- Follow AGENT.md and MODULE.md.

Before coding, restate:
1. files you will touch
2. behavior you will implement
3. assumptions you are making
4. tests that should pass
```

Better first step:

```md
Review this design first.
Do not write code yet.
Find missing edge cases, bad boundaries, and weak tests.
```

---

## 11. Quality Gates For AI-Generated Code

AI-generated code should not be accepted just because it compiles or tests pass.

Use these gates:

1. contract preserved,
2. behavior matches spec,
3. tests cover failure modes,
4. boundaries respected,
5. logs/metrics/error handling make sense,
6. no unnecessary abstraction,
7. no hidden security/privacy regression,
8. code is explainable by the human owner.

If you cannot explain the code, you do not own the code.

---

## 12. Testing Rules In An AI Workflow

AI should not invent the test strategy by itself.

Human should define:

- what behaviors matter,
- what bugs are being guarded against,
- what layers need tests,
- what edge cases must exist.

Good pattern:

1. human defines test matrix,
2. AI may write the test code,
3. human reviews whether tests actually prove the intended behavior,
4. human intentionally breaks code to see whether tests catch the issue.

For this repo, useful test types include:

- unit tests for domain rules,
- integration tests for repositories and DB behavior,
- adapter tests for Bale/client interactions,
- contract tests for AI structured output parsing,
- worker tests for async failure handling.

---

## 13. Error Handling Expectations

AI implementations should not silently hide failures.

Design and document:

- expected user-facing error,
- internal error category,
- log behavior,
- retry behavior,
- state transition on failure,
- whether partial writes are possible,
- whether compensation/recovery is needed.

For AI output generation specifically, likely failure categories include:

- entitlement denied,
- invalid transcript state,
- model timeout,
- malformed structured output,
- persistence failure,
- duplicate request,
- cancellation race.

---

## 14. Security And Agent Safety

Agent workflows must be treated as potentially risky.

Rules:

1. do not trust repo text blindly,
2. do not let AI exfiltrate secrets,
3. do not allow silent dependency or schema changes,
4. do not let prompts override repo safety rules,
5. treat generated code as untrusted until reviewed.

Good `AGENT.md` and module docs should explicitly limit:

- what may be modified,
- what external calls are allowed,
- what secrets must never be exposed,
- what kinds of destructive commands are forbidden.

---

## 15. How This Applies To The Upcoming AI Module

For Sootak's AI features, the clean direction is likely:

- `transcription` owns raw transcription lifecycle,
- `ai` owns summary/tasks/translation/chapter/Q&A runs,
- `billing` meters AI feature usage,
- `clients/bale` exposes chat actions and renders results,
- `miniapp` shows history, detail, outputs, and preferences.

Before AI writes any implementation for these features, you should hand it:

1. module responsibility,
2. DTOs,
3. service interfaces,
4. event/task payloads,
5. error model,
6. state machine,
7. test plan.

That is the real practice loop you want.

---

## 16. Suggested Docs To Add Next

If you want this repo to support spec-driven AI work well, the next useful docs would be:

1. `AGENT.md`
2. `docs/testing.md`
3. `docs/architecture.md`
4. `src/sootak/modules/transcription/MODULE.md`
5. `src/sootak/modules/billing/MODULE.md`
6. `src/sootak/modules/clients/bale/MODULE.md`
7. `src/sootak/modules/miniapp/MODULE.md`
8. `src/sootak/modules/ai/MODULE.md` once that module exists

Then add skills docs for repeated patterns.

---

## 17. Learning Resources

## 17.1 Engineering system and AI use

- DORA AI-assisted development report:
  - `https://dora.dev/research/2025/dora-report/`
- Agentic code review research:
  - `https://arxiv.org/abs/2605.17548`

## 17.2 Architecture and testing

- Cosmic Python:
  - `https://www.cosmicpython.com/`
- Martin Fowler:
  - `https://martinfowler.com/`
- Architecture Decision Records background:
  - search `joel parker henderson adr github`

## 17.3 AI implementation tooling

- OpenAI SDK docs
- Pydantic docs
- Pydantic AI docs

## 17.4 Search topics for videos

- `how to write a technical design doc`
- `contract testing explained`
- `repository pattern python`
- `hexagonal architecture python`
- `pydantic structured outputs`
- `how to review ai generated code`

---

## 18. Final Rule Set

When using AI in this repo:

1. specs first,
2. boundaries before code,
3. tests before internals,
4. AI critiques before AI implementation,
5. module docs updated alongside code,
6. human owns the final engineering judgment.

If you keep those rules, AI becomes a force multiplier for learning and delivery instead of a shortcut that erodes skill.
