# Sootak DB Schema v1 (Postgres)

This schema is complete for transcription + AI run + user tracking + billing scaffolding.
It stays simple enough for MVP and ready for later monetization.

## 1) Conventions

- IDs are text (`usr_...`, `trn_...`, `chk_...`, `air_...`) or UUID.
- Timestamps are `timestamptz` UTC.
- Status columns use check constraints.
- JSON fields use `jsonb`.

## 2) Tables

## 2.1 `users`

- `id` pk
- `created_at`
- `updated_at`
- `preferred_language` nullable
- `output_style` nullable
- `is_active` bool default true

Indexes:
- `(created_at desc)`

## 2.2 `client_accounts`

- `id` pk
- `user_id` fk -> users(id)
- `provider` text (`web|bale|telegram|rubika`)
- `provider_user_id` text
- `created_at`

Constraints:
- unique `(provider, provider_user_id)`

Indexes:
- `(user_id)`

## 2.3 `transcriptions`

- `id` pk
- `user_id` fk -> users(id)
- `source_channel` text
- `status` text
- `audio_object_key` text
- `progress_percentage` int default 0
- `audio_duration_sec` numeric nullable
- `chunk_total` int default 0
- `chunk_done` int default 0
- `chunk_failed` int default 0
- `assembled_until_chunk` int default -1
- `partial_revision` int default 0
- `partial_text` text default ''
- `raw_complete_text` text nullable
- `error_code` text nullable
- `error_message` text nullable
- `created_at`
- `updated_at`
- `started_at` nullable
- `completed_at` nullable
- `canceled_at` nullable

Constraints:
- check `status in ('uploading','queued','processing','partial_available','completed','failed','canceled')`

Indexes:
- `(user_id, created_at desc)`
- `(status, created_at)`
- `(updated_at desc)`

## 2.4 `transcription_chunks`

- `id` pk
- `transcription_id` fk -> transcriptions(id)
- `chunk_index` int
- `status` text
- `start_sec` numeric
- `end_sec` numeric
- `chunk_object_key` text
- `transcript_raw` text nullable
- `confidence` numeric nullable
- `retry_count` int default 0
- `last_error_code` text nullable
- `last_error_message` text nullable
- `started_at` nullable
- `finished_at` nullable
- `created_at`
- `updated_at`

Constraints:
- unique `(transcription_id, chunk_index)`
- check `status in ('pending','processing','done','failed','canceled')`

Indexes:
- `(transcription_id, chunk_index)`
- `(transcription_id, status)`
- `(status, updated_at)`

## 2.5 `upload_sessions`

- `id` pk
- `transcription_id` nullable fk -> transcriptions(id)
- `user_id` fk -> users(id)
- `source_channel` text
- `object_key` text
- `bucket_name` text
- `content_type` text
- `expected_size_bytes` int
- `multipart_upload_id` text
- `total_parts` int
- `uploaded_parts` int default 0
- `uploaded_bytes` int default 0
- `progress_percentage` int default 0
- `status` text
- `error_message` text nullable
- `created_at`
- `updated_at`

Constraints:
- check `status in ('initiated','uploading','uploaded','failed','aborted','expired')`

Behavior:
- Upload sessions are created independently from transcription rows.
- `transcription_id` is attached when `POST /v1/transcriptions` is called with a completed `upload_id`.

Indexes:
- `(status, created_at)`
- `(transcription_id)`

## 2.6 `outputs`

- `id` pk
- `transcription_id` fk -> transcriptions(id)
- `output_type` text
- `revision` int default 0
- `text` text
- `meta` jsonb default '{}'
- `created_at`
- `updated_at`

Constraints:
- unique `(transcription_id, output_type, revision)`
- check `output_type in ('raw_partial','raw_complete','summary','tasks','translation')`

Indexes:
- `(transcription_id, output_type, revision desc)`

## 2.7 `ai_runs`

- `id` pk
- `transcription_id` fk -> transcriptions(id)
- `user_id` fk -> users(id)
- `feature` text
- `status` text
- `options` jsonb default '{}'
- `output_ref` text nullable
- `error_code` text nullable
- `error_message` text nullable
- `created_at`
- `updated_at`

Constraints:
- check `feature in ('summary','tasks','translation')`
- check `status in ('queued','processing','completed','failed','canceled')`

Indexes:
- `(transcription_id, created_at)`
- `(user_id, created_at)`
- `(status, created_at)`

## 2.8 `transcription_events`

- `id` pk
- `transcription_id` fk -> transcriptions(id)
- `event_type` text
- `event_version` int default 1
- `payload` jsonb
- `trace_id` text
- `created_at`

Indexes:
- `(transcription_id, created_at)`
- `(event_type, created_at)`

## 2.9 `idempotency_records`

- `id` pk
- `scope` text (`external_request|internal_message`)
- `scope_key` text
- `result_ref` text nullable
- `response_payload` jsonb nullable
- `created_at`
- `expires_at`

Constraints:
- unique `(scope, scope_key)`

Indexes:
- `(expires_at)`

## 2.10 `usage_counters`

- `id` pk
- `transcription_id` fk -> transcriptions(id)
- `user_id` fk -> users(id)
- `audio_duration_sec` numeric default 0
- `chunk_count` int default 0
- `asr_request_count` int default 0
- `asr_total_latency_ms` bigint default 0
- `created_at`
- `updated_at`

Indexes:
- `(user_id, created_at)`
- `(transcription_id)`

## 2.11 `plans`

- `id` pk
- `code` text unique
- `name` text
- `is_active` bool default true
- `limits` jsonb default '{}'
- `features` jsonb default '{}'
- `created_at`
- `updated_at`

Indexes:
- `(code)`

## 2.12 `subscriptions`

- `id` pk
- `user_id` fk -> users(id)
- `plan_id` fk -> plans(id)
- `status` text
- `starts_at` timestamptz
- `ends_at` timestamptz nullable
- `created_at`
- `updated_at`

Constraints:
- check `status in ('active','expired','canceled','trialing')`

Indexes:
- `(user_id, status)`
- `(ends_at)`

## 2.13 `wallet_ledger_entries`

- `id` pk
- `user_id` fk -> users(id)
- `entry_type` text (`credit|debit|adjustment`)
- `amount` numeric
- `currency` text default 'IRR'
- `reason_code` text
- `source_ref` text nullable
- `created_at`

Indexes:
- `(user_id, created_at)`
- `(source_ref)`

## 2.14 `payment_intents`

- `id` pk
- `user_id` fk -> users(id)
- `provider` text
- `amount` numeric
- `currency` text default 'IRR'
- `status` text
- `provider_intent_ref` text nullable
- `redirect_url` text nullable
- `metadata` jsonb default '{}'
- `created_at`
- `updated_at`

Constraints:
- check `status in ('pending','authorized','failed','canceled','expired')`

Indexes:
- `(user_id, created_at)`
- `(provider, provider_intent_ref)`

## 2.15 `payment_transactions`

- `id` pk
- `payment_intent_id` fk -> payment_intents(id)
- `provider` text
- `provider_txn_ref` text
- `status` text
- `amount` numeric
- `raw_payload` jsonb default '{}'
- `created_at`

Constraints:
- unique `(provider, provider_txn_ref)`
- check `status in ('pending','success','failed','reversed')`

Indexes:
- `(payment_intent_id, created_at)`
- `(status, created_at)`

## 2.16 `audio_chunk_manifests`

- `id` pk
- `transcription_id` fk -> transcriptions(id)
- `manifest_object_key` text
- `chunk_config` jsonb
- `source_duration_sec` numeric
- `force_cut_ratio` numeric nullable
- `analysis_runtime_ms` bigint nullable
- `created_at`

Constraints:
- unique `(transcription_id)`

Indexes:
- `(created_at)`

## 3) Transaction Rules

- Chunk completion updates `transcription_chunks` and `transcriptions` aggregate counters in one transaction.
- `assembled_until_chunk` is monotonic.
- Final completion sets `transcriptions.status='completed'` and `completed_at` atomically.

## 4) Migration Order

1. `users`
2. `client_accounts`
3. `transcriptions`
4. `transcription_chunks`
5. `outputs`
6. `ai_runs`
7. `transcription_events`
8. `idempotency_records`
9. `usage_counters`
10. `plans`
11. `subscriptions`
12. `wallet_ledger_entries`
13. `payment_intents`
14. `payment_transactions`
15. `audio_chunk_manifests`
