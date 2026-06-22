# Feature: Summary Output v1

## Problem

Users can get a raw transcript today, but a raw transcript alone is often too heavy to consume quickly.

For long voice notes, lectures, and meetings, users need a faster way to understand the content without rereading or relistening to the full transcript.

Sootak needs a first post-transcription AI feature that:

- delivers immediate value on top of completed transcripts,
- fits the chatbot-first product direction,
- preserves the raw transcription path as a separate concern,
- establishes the pattern for later AI outputs such as tasks, translation, and chapters.

## User Value

Users should be able to request a summary for a completed transcript and get a concise, readable result in chat and later in the mini app.

This reduces time-to-understanding and becomes the first step toward a broader AI output layer.

## Non-goals

This feature does not include:

- cross-transcript summarization,
- automatic summary generation for every completed transcription,
- tasks extraction,
- translation,
- chapter/topic breakdown,
- freeform transcript Q&A,
- summary editing UI,
- multi-user collaboration,
- always-on streaming summary during raw transcription.

## Trigger / Entry Points

- chatbot action after transcription completion,
- future chatbot command such as `summary` for a selected transcription,
- future mini app action on transcript detail screen,
- backend API endpoint for summary creation.

## Inputs

Required inputs:

- `transcription_id`
- authenticated `user_id`
- summary `style`

Initial supported styles:

- `short`
- `detailed`

Optional inputs:

- `idempotency_key`
- `source` metadata such as `chatbot` or `miniapp`

## Outputs

Primary outputs:

- `AiRun` record for summary generation
- persisted summary output tied to a transcription
- API response indicating current status and identifiers
- formatted chatbot response when requested from Bale

Summary payload output should contain at least:

- `transcription_id`
- `ai_run_id`
- `output_type=summary`
- `style`
- `status`
- `text`
- `created_at`
- `completed_at`

## State Changes

Expected summary run states:

- `queued`
- `processing`
- `completed`
- `failed`
- `canceled`

Expected high-level transitions:

1. request accepted -> `queued`
2. worker starts -> `processing`
3. model output validated and persisted -> `completed`
4. model/provider/persistence failure -> `failed`
5. optional user/system cancel before completion -> `canceled`

The parent transcription state must not be mutated by summary generation beyond related read-only access.

## Side Effects

- read completed transcript text
- create `AiRun` row
- publish summary-generation job/event
- call external LLM provider
- parse/validate structured model output
- persist summary output
- optionally record billing/usage event for summary feature
- optionally expose result to Bale chat and mini app reads

## Authorization Rules

- requester must be the owner of the target transcription or an explicitly authorized system actor
- summary creation must require a valid authenticated identity
- Bale chat actions must resolve to the correct backend user ownership
- mini app actions must operate on the authenticated user only

## Validation Rules

- `transcription_id` must exist
- transcription must belong to requester
- transcription must be in `completed` state
- transcript text must exist and be non-empty
- `style` must be one of `short` or `detailed`
- duplicate requests should use idempotency rather than create duplicate logical work

## Idempotency / Retry Rules

- summary creation endpoint must support `Idempotency-Key`
- same user + same transcription + same style + same idempotency key should return the same logical run
- worker processing must be retry-safe
- retries must not create duplicate completed summary outputs for the same logical run
- if persistence already succeeded, retries should detect existing completion and stop safely

## Failure Modes

### Validation failures

- transcription does not exist
- transcription not owned by requester
- transcription not completed
- transcript text empty
- unsupported summary style

### Dependency failures

- LLM provider timeout
- LLM provider rate limit
- provider returns malformed payload
- structured output parse failure

### Persistence failures

- `AiRun` create fails
- output persist fails after provider success
- usage event/billing record fails after summary persist

### Consistency failures

- duplicate request races
- worker retry after partial persistence
- transcript deleted or made unavailable while run is queued

### Product/UX failures

- chatbot request succeeds but result formatting fails
- mini app requests summary before UI/result endpoint exists

## Observability

Logs should include:

- `trace_id`
- `user_id`
- `transcription_id`
- `ai_run_id`
- `style`
- provider result status

Metrics should include:

- summary requests accepted
- summary completion count
- summary failure count
- provider latency
- parse failure count
- duplicate/idempotent request count

Tracing or correlation should allow:

- request -> AI run -> worker -> provider call -> output persistence

## Public Contracts

### DTOs

Suggested request DTO:

```python
class CreateSummaryRequest(BaseModel):
    style: Literal["short", "detailed"] = "short"
```

Suggested create response DTO:

```python
class CreateSummaryResponse(BaseModel):
    ai_run_id: str
    transcription_id: str
    output_type: Literal["summary"]
    style: Literal["short", "detailed"]
    status: Literal["queued", "processing", "completed", "failed", "canceled"]
    result_url: str
```

Suggested result response DTO:

```python
class SummaryResultResponse(BaseModel):
    ai_run_id: str
    transcription_id: str
    output_type: Literal["summary"]
    style: Literal["short", "detailed"]
    status: Literal["queued", "processing", "completed", "failed", "canceled"]
    text: str | None
    error_code: str | None = None
    error_message: str | None = None
    created_at: datetime
    completed_at: datetime | None
```

### API schemas

Suggested endpoint set for v1:

- `POST /v1/transcriptions/{transcription_id}/summary`
- `GET /v1/transcriptions/{transcription_id}/summary`
- optional later: `GET /v1/ai-runs/{ai_run_id}`

Suggested semantics:

- `POST` creates or reuses a logical summary run
- `GET` returns current summary state/result for a transcription and style

### Event / task schemas

Suggested internal task payload:

```json
{
  "type": "summary.generate.v1",
  "ai_run_id": "air_01J...",
  "transcription_id": "trn_01J...",
  "user_id": "usr_...",
  "style": "short",
  "trace_id": "trc_01J...",
  "idempotency_key": "summary:trn_01J...:short"
}
```

## Boundary Decisions

- raw transcription stays in `transcription`
- summary generation should live in a dedicated future `ai` module or clearly separated post-processing area
- `billing` only meters usage and checks entitlements
- `clients/bale` only triggers and formats summary actions
- `miniapp` only reads and presents summary results

## Behavior Table

| Condition | Expected behavior |
|---|---|
| completed transcript, valid request | create or reuse summary run |
| transcript missing | return not found |
| transcript not completed | return conflict |
| unauthorized user | return auth/forbidden error |
| duplicate request with same idempotency key | return existing run |
| provider timeout | mark run failed with retry-safe failure handling |
| provider output invalid | mark run failed with parse/validation error |
| summary already completed for same run | return completed result, no duplicate write |

## Test Cases

### Happy path

- create short summary for completed transcript
- create detailed summary for completed transcript
- fetch completed summary result

### Validation

- request for missing transcription returns not found
- request for transcript owned by another user is rejected
- request for non-completed transcript returns conflict
- invalid style is rejected
- empty transcript content is rejected or failed safely

### Idempotency

- same `Idempotency-Key` returns same summary run
- worker retry does not create duplicate outputs

### Dependency failure

- provider timeout marks run failed
- provider malformed output marks run failed
- structured output parse failure marks run failed

### Persistence failure

- output persistence failure after provider success does not create silent success
- usage record failure is handled explicitly and observably

### Integration / client behavior

- Bale-triggered summary result is formatted into concise chat-safe output
- summary result is retrievable later for mini app consumption

## Open Questions

1. Should `GET /summary` return the latest summary across styles or require `style` as a query parameter?
2. Should `POST /summary` immediately queue work only, or may it return completed synchronously for small transcripts in the future?
3. Should one transcription support multiple saved summary versions over time, or only one per style initially?
4. Should billing/entitlement be enforced at request time only, or also rechecked at worker execution time?

Current recommendation:

- require `style` explicitly when relevant,
- queue asynchronously by default,
- support one active logical summary output per style initially,
- enforce entitlement at request time and record usage on successful completion.

## Acceptance Criteria

1. User can request a summary only for a completed transcript.
2. System creates a visible summary run with explicit status.
3. Summary result is persisted separately from raw transcript.
4. Duplicate requests do not produce duplicate logical results.
5. Provider and parse failures produce explicit failed run state.
6. Bale chat can trigger and display summary output cleanly.
7. Mini app/back-end reads can retrieve saved summary results later.
8. Tests cover happy path, validation, idempotency, dependency failure, and persistence failure.
