# Partial Results System v1

## Purpose

The partial-results system exists to make long-running speech jobs feel responsive without sacrificing ordering guarantees.

It solves two separate problems:

1. **Aggregation**: combine individual chunk outputs into a stable transcript snapshot.
2. **Delivery**: expose only the newest snapshot to clients, using a revision cursor.

The key design rule is simple:

> Only the longest fully completed prefix of ordered work is allowed into the public partial transcript.

That means chunk 7 can finish before chunk 3, but chunk 7 cannot appear in the visible partial transcript until chunks 0-6 are finalized.

---

## Where the behavior lives

Current transcription implementation:

- Worker turn enforcement: `src/sootak/modules/transcription/application/worker_services.py`
- Aggregate recomputation and revision history: `src/sootak/modules/transcription/infrastructure/repositories.py`
- Partial polling endpoints: `src/sootak/modules/transcription/application/services.py`
- Public response schemas: `src/sootak/app/api/schemas.py`

Reusable helper extracted for ordered text assembly:

- `src/sootak/common/ordered_partials.py`

---

## End-to-end flow

```mermaid
flowchart TD
    A[Chunk job becomes available] --> B[Worker waits for earlier chunks to finalize]
    B --> C{All prior chunks finalized?}
    C -- no --> B
    C -- yes --> D[Run ASR or other chunk processor]
    D --> E[Persist chunk output]
    E --> F[Lock parent job row]
    F --> G[Load all chunks ordered by index]
    G --> H[Build longest completed prefix]
    H --> I{Prefix changed?}
    I -- yes --> J[Increment partial revision]
    J --> K[Insert partial revision record]
    I -- no --> L[No new partial revision]
```

---

## Ordering guarantees

### 1) Worker-level waiting

Before a chunk is processed, the worker checks whether all earlier chunks have already left the `PENDING` / `PROCESSING` states.

This is a **soft ordering barrier**:

- it reduces out-of-order completion,
- it prevents a worker from wasting time on a chunk that is still blocked by earlier work,
- and it gives the system a chance to keep partial text growing in a clean prefix order.

If the earlier chunk set is still incomplete, the worker sleeps briefly and checks again until a timeout is reached.

### 2) Aggregate-level prefix assembly

When a chunk finishes, the repository recomputes the visible partial transcript from scratch.

The recomputation is intentionally conservative:

- chunks are loaded in `chunk_index` order,
- iteration begins at index `0`,
- assembly stops immediately at the first gap or unfinished chunk,
- only the contiguous prefix becomes public partial text.

This means the system never publishes a transcript that jumps over a missing earlier chunk.

### 3) Revision-level delivery

Every time the contiguous prefix changes, the system writes a new revision row.

That revision row stores:

- `revision`: monotonically increasing number,
- `assembled_until_chunk`: last chunk index included in the prefix,
- `delta_text`: what changed since the previous revision,
- `full_text`: the complete partial transcript at that revision.

The API then serves the newest revision after a client-provided cursor.

---

## Why the revision table exists

The revision table makes polling cheap and safe.

Without it, a client would have to compare full partial transcripts every time.
With it, a client can ask:

- “give me anything newer than revision 12”

and the server can answer with either:

- `204 No Content` if nothing changed, or
- `200 OK` with the next revision payload.

This is especially useful for mobile chat adapters, which want small incremental edits rather than a full re-render on every poll.

---

## Why the system waits for the correct order

The visible transcript is designed to be **stable**.

If later chunks were allowed into the transcript before earlier ones were ready, clients would see:

- text reordering,
- sudden corrections,
- awkward jumps in meaning,
- and harder-to-diff updates.

Instead, the system prefers a shorter but trustworthy partial transcript over a longer but unstable one.

That is why the assembled text is a prefix, not a best-effort merge.

---

## Generic helper for reuse

The repository now uses `src/sootak/common/ordered_partials.py` for the text assembly rules.

That helper is deliberately domain-neutral:

- it accepts ordered segments,
- it checks whether each segment is complete,
- it assembles the longest contiguous prefix,
- and it computes append-only deltas when the text grows.

That makes the same logic reusable for future features that emit ordered partial output, such as:

- translation pipelines,
- AI summary pipelines,
- AI task extraction pipelines,
- or any other chunked job that should reveal progress incrementally.

---

## Reuse contract for translation and AI features

If you want translation or AI features to behave like transcription partials, keep the following contract:

### Required inputs

Each ordered unit should have:

- an integer `index`,
- a completion flag (`done`, `ready`, `complete`, etc.),
- text output for that unit,
- and a stable ordering guarantee.

### Required behavior

The feature should:

1. process units independently,
2. wait for earlier units if order matters,
3. assemble only the longest contiguous completed prefix,
4. create a new revision when the prefix changes,
5. expose polling by `since_revision` or an equivalent cursor.

### What not to do

- Do not merge completed units out of order into the public partial transcript.
- Do not advance the public cursor unless the visible text truly changed.
- Do not let a later segment overwrite the meaning of an earlier missing segment.

---

## Suggested reuse pattern

For a future feature, you can model the workflow as:

1. Persist ordered work items.
2. Mark items complete as workers finish.
3. Recompute the public prefix using the shared ordered-partials helper.
4. Persist a revision record if the prefix changed.
5. Serve `GET .../partial?since_revision=N` or a similar read API.

This keeps the business logic consistent across transcription, translation, and AI features.

---

## Practical example

If the system has five ordered units:

- `0: done -> "hello"`
- `1: done -> "world"`
- `2: pending -> "..."`
- `3: done -> "ignored for now"`
- `4: done -> "ignored for now"`

The partial transcript is only:

- `"hello world"`

because unit `2` is not yet complete.

Once unit `2` finishes, the prefix can extend to include units `0..4` if they are all complete in order.

---

## Current implementation summary

Today, the transcription pipeline already implements the reusable pattern:

- a worker gate that waits for prior chunks,
- a deterministic contiguous-prefix assembler,
- revisioned partial snapshots,
- and cursor-based polling.

The extracted helper makes it easier to apply the same idea to future features without re-implementing the prefix logic each time.
