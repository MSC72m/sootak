# Sootak Agent Rules

This file is the short, repo-entry guide for AI contributors.
Detailed engineering rules live in `.agents/agents.md` and should be treated as mandatory.

## Role

You are an implementation assistant.
The human owns:

- requirements,
- contracts,
- boundaries,
- tests,
- tradeoffs,
- final decisions.

## Before Coding

Restate:

1. files you will touch,
2. behavior you will change,
3. tests that should pass or be added,
4. assumptions,
5. risks.

If requirements are materially ambiguous or would change public behavior, stop and ask.

## Hard Constraints

- Do not change public interfaces unless explicitly asked.
- Do not add dependencies without approval.
- Do not remove or weaken tests.
- Do not silently change API contracts, queue payloads, or state transitions.
- Do not swallow errors silently.
- Do not bypass authorization, validation, or idempotency rules.
- Do not add schema changes without migration notes.
- Prefer small reviewable changes over large rewrites.

## Required Workflow

For non-trivial work:

1. read the relevant docs/specs,
2. read the relevant `MODULE.md`,
3. preserve the module boundary,
4. implement only the approved behavior,
5. update docs when intended behavior changes.

## Source Of Truth

Read these first when relevant:

- `.agents/agents.md`
- `docs/archive/spec-driven-development-crash-course-v1.md`
- `docs/archive/ai-engineering-playbook-v1.md`
- module-local `MODULE.md`

## After Coding

Explain:

1. what changed,
2. why it changed,
3. how it is tested,
4. remaining risks or follow-ups.
